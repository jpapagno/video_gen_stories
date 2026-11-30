"""Fine-tune a local Qwen3-TTS 12 Hz Base model and export a CustomVoice checkpoint."""

import argparse
import json
import math
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

from safetensors.torch import load_file, save_file
import torch
from torch import nn
from torch.nn import functional as F
from torch.utils.data import DataLoader

from qwen_tts import Qwen3TTSModel


ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "media/qwen/Base"
UPSTREAM = ROOT / "media/qwen/finetune-upstream/finetuning"
SPEAKER = "bookkeeper"
SPEAKER_ID = 3000
RANK = 16
SCALE = 2


class LowRankLinear(nn.Module):
    def __init__(self, layer):
        super().__init__()
        self.base = layer
        device = layer.weight.device
        self.down = nn.Parameter(torch.empty(RANK, layer.in_features, device=device))
        self.up = nn.Parameter(torch.zeros(layer.out_features, RANK, device=device))
        nn.init.kaiming_uniform_(self.down, a=math.sqrt(5))

    def forward(self, inputs):
        return self.base(inputs) + SCALE * F.linear(F.linear(inputs, self.down), self.up)


def insert_adapters(talker):
    adapters = {}
    for index, layer in enumerate(talker.model.layers):
        for group, names in (("self_attn", ("q_proj", "k_proj", "v_proj", "o_proj")),
                             ("mlp", ("gate_proj", "up_proj", "down_proj"))):
            parent = getattr(layer, group)
            for name in names:
                adapter = LowRankLinear(getattr(parent, name))
                setattr(parent, name, adapter)
                adapters[f"talker.model.layers.{index}.{group}.{name}"] = adapter
    return adapters


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def residual_codec_loss(logits, labels, vocab_size, **kwargs):
    # Each predictor head already emits the next codebook's logits.
    return F.cross_entropy(logits.float().reshape(-1, vocab_size), labels.reshape(-1))


def batch_loss(talker, batch, speaker, residual_weight=0.3):
    batch = {key: value.to("cuda") for key, value in batch.items() if key != "ref_mels"}
    ids, codes = batch["input_ids"], batch["codec_ids"]
    codec_mask = batch["codec_mask"]
    with torch.autocast("cuda", dtype=torch.bfloat16):
        text = talker.text_projection(talker.get_text_embeddings()(ids[:, :, 0]))
        codec = talker.get_input_embeddings()(ids[:, :, 1]) * batch["codec_embedding_mask"]
        codec[:, 6, :] = speaker
        inputs = text * batch["text_embedding_mask"] + codec
        for index, embedding in enumerate(talker.code_predictor.get_input_embeddings(), 1):
            inputs = inputs + embedding(codes[:, :, index]) * codec_mask.unsqueeze(-1)
        result = talker(inputs_embeds=inputs, attention_mask=batch["attention_mask"],
                        labels=batch["codec_0_labels"], use_cache=False, output_hidden_states=True)
        previous_hidden = result.hidden_states[0][-1][:, :-1]
        _, detail_loss = talker.forward_sub_talker_finetune(
            codes[codec_mask], previous_hidden[codec_mask[:, 1:]],
        )
    return result.loss + residual_weight * detail_loss, result.loss.detach(), detail_loss.detach()


@torch.no_grad()
def validation_metrics(talker, loader, speaker):
    losses = [torch.stack(batch_loss(talker, batch, speaker)) for batch in loader]
    combined, primary, residual = torch.stack(losses).mean(dim=0).tolist()
    return {"validation_loss": combined, "validation_primary_loss": primary,
            "validation_residual_loss": residual}


def save_adapter(path, adapters, speaker):
    state = {"speaker": speaker.detach().cpu().contiguous()}
    for name, adapter in adapters.items():
        state[f"{name}.down"] = adapter.down.detach().cpu()
        state[f"{name}.up"] = adapter.up.detach().cpu()
    temporary = path.with_suffix(".partial.safetensors")
    save_file(state, temporary)
    temporary.replace(path)


def export(model_dir, adapter_path, speaker_name=SPEAKER, *, provenance=None):
    model_dir.mkdir(exist_ok=True)
    for path in BASE.iterdir():
        if path.is_file() and path.name not in ("model.safetensors", "config.json", "download-manifest.json"):
            shutil.copy2(path, model_dir / path.name)
    shutil.copytree(BASE / "speech_tokenizer", model_dir / "speech_tokenizer",
                    dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.parts"))
    config = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
    config["tts_model_type"] = "custom_voice"
    config["talker_config"].update(spk_id={speaker_name: SPEAKER_ID}, spk_is_dialect={speaker_name: False})
    (model_dir / "config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    state = load_file(BASE / "model.safetensors")
    state = {name: weight for name, weight in state.items() if not name.startswith("speaker_encoder.")}
    adapter = load_file(adapter_path)
    state["talker.model.codec_embedding.weight"][SPEAKER_ID] = adapter["speaker"][0]
    for name, down in adapter.items():
        if name.endswith(".down"):
            prefix = name.removesuffix(".down")
            weight = state[f"{prefix}.weight"]
            weight.copy_(weight.float() + SCALE * (adapter[f"{prefix}.up"] @ down))
    temporary = model_dir / "model.partial.safetensors"
    save_file(state, temporary, metadata={"format": "pt"})
    temporary.replace(model_dir / "model.safetensors")
    if provenance is None:
        write_provenance(model_dir, adapter_path, speaker_name)
    else:
        (model_dir / "finetune-manifest.json").write_text(
            json.dumps(provenance, indent=2) + "\n", encoding="utf-8",
        )


def write_provenance(model_dir, adapter_path, speaker_name=SPEAKER):
    upstream_revision = subprocess.check_output(
        ["git", "-C", str(UPSTREAM.parent), "rev-parse", "HEAD"], text=True,
    ).strip()
    provenance = {
        "base_model": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        "base_download": json.loads((BASE / "download-manifest.json").read_text(encoding="utf-8")),
        "upstream_training_revision": upstream_revision,
        "adapter_checkpoint": adapter_path.name,
        "adapter_rank": RANK,
        "adapter_scale": SCALE,
        "speaker": speaker_name,
    }
    (model_dir / "finetune-manifest.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8",
    )


def train(out, data, epochs, batch_size, learning_rate, residual_weight, pilot, resume):
    sys.path.insert(0, str(UPSTREAM))
    from dataset import TTSDataset

    torch.manual_seed(117)
    torch.set_num_threads(4)
    train_rows = read_rows(data / "train.jsonl")
    validation_rows = read_rows(data / "validation.jsonl")
    reference = train_rows[0]["ref_audio"]
    codes = {row["audio"]: row["audio_codes"] for row in read_rows(data / "codes.jsonl")}
    if pilot:
        train_rows = train_rows[:4]
        validation_rows = validation_rows[:2]
    engine = Qwen3TTSModel.from_pretrained(
        str(BASE), dtype=torch.bfloat16, attn_implementation="sdpa", local_files_only=True,
    )
    model = engine.model
    model.requires_grad_(False)
    talker = model.talker.to("cuda")
    talker.code_predictor.loss_function = residual_codec_loss
    datasets = [TTSDataset([dict(row, audio_codes=codes[row["audio"]]) for row in rows],
                           engine.processor, model.config)
                for rows in (train_rows, validation_rows)]
    # Each example uses the same reference. Compute its embedding only once.
    ref_audio, rate = datasets[0]._load_audio_to_np(reference)
    mel = datasets[0].extract_mels(ref_audio, rate)
    with torch.no_grad():
        speaker = model.speaker_encoder.to("cuda").eval()(mel.to("cuda", dtype=talker.dtype))
    model.speaker_encoder.cpu()
    for dataset in datasets:
        dataset.extract_mels = lambda audio, sr: mel
        dataset._load_audio_to_np = lambda path: (ref_audio, 24000)
    adapters = insert_adapters(talker)
    if resume:
        state = load_file(resume)
        with torch.no_grad():
            for name, adapter in adapters.items():
                adapter.down.copy_(state[f"{name}.down"])
                adapter.up.copy_(state[f"{name}.up"])
    loaders = [DataLoader(dataset, batch_size=batch_size, shuffle=index == 0,
                          collate_fn=dataset.collate_fn)
               for index, dataset in enumerate(datasets)]
    parameters = [param for param in talker.parameters() if param.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=learning_rate, fused=True)
    print(f"Training {sum(p.numel() for p in parameters):,} adapter parameters "
          f"on {len(train_rows)} clips with {len(validation_rows)} validation clips.", flush=True)
    initial = validation_metrics(talker, loaders[1], speaker)
    print(f"Initial validation loss {initial['validation_loss']:.4f}", flush=True)
    metrics = [{"epoch": 0, **initial}]
    best = math.inf
    for epoch in range(1, epochs + 1):
        talker.train()
        total = total_primary = total_residual = 0.0
        for index, batch in enumerate(loaders[0], 1):
            accumulated = min(4, len(loaders[0]) - (index - 1) // 4 * 4)
            loss, primary, residual = batch_loss(talker, batch, speaker, residual_weight)
            value, primary_value, residual_value = torch.stack((loss.detach(), primary, residual)).tolist()
            if not math.isfinite(value):
                raise RuntimeError(f"Non-finite loss at epoch {epoch}, batch {index}")
            (loss / accumulated).backward()
            total += value
            total_primary += primary_value
            total_residual += residual_value
            if index % 4 == 0 or index == len(loaders[0]):
                nn.utils.clip_grad_norm_(parameters, 1.0, error_if_nonfinite=True)
                optimizer.step()
                optimizer.zero_grad(set_to_none=True)
            if index == 1 or index % 20 == 0:
                print(f"Epoch {epoch}, batch {index}/{len(loaders[0])}, "
                      f"mean loss {total / index:.4f}", flush=True)
        talker.eval()
        validation = validation_metrics(talker, loaders[1], speaker)
        validation_loss = validation["validation_loss"]
        if not math.isfinite(validation_loss):
            raise RuntimeError(f"Non-finite validation loss at epoch {epoch}")
        steps = len(loaders[0])
        metrics.append({"epoch": epoch, "train_loss": total / steps,
                        "train_primary_loss": total_primary / steps,
                        "train_residual_loss": total_residual / steps,
                        "train_residual_weight": residual_weight, **validation})
        print(f"Epoch {epoch}, validation loss {validation_loss:.4f}", flush=True)
        if not pilot:
            checkpoint = out / f"adapter-epoch-{epoch}.safetensors"
            save_adapter(checkpoint, adapters, speaker)
            if validation_loss < best:
                best = validation_loss
                best_adapter = checkpoint
            temporary = out / "training.partial.json"
            temporary.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
            temporary.replace(out / "training.json")
    return None if pilot else best_adapter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--data", type=Path, help="Existing directory with split manifests and encoded audio")
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--learning-rate", type=float, default=2e-5)
    parser.add_argument("--residual-weight", type=float, default=0.3,
                        help="Residual weight in the training objective. Validation uses 0.3 for comparison.")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--export-adapter", type=Path, help="Export an existing adapter without training")
    parser.add_argument("--speaker-name", default=SPEAKER, help="Speaker label in the exported CustomVoice model")
    args = parser.parse_args()
    if not math.isfinite(args.residual_weight) or args.residual_weight < 0:
        parser.error("--residual-weight must be finite and nonnegative")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.export_adapter:
        torch.set_num_threads(4)
        export(args.out / "model", args.export_adapter, args.speaker_name)
        return
    queue = ROOT / "outputs/pipeline/voice-queue.sqlite3"
    queue.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(queue, timeout=86400) as conn:
        conn.execute("BEGIN EXCLUSIVE")
        best = train(args.out, args.data or args.out, args.epochs, args.batch_size,
                     args.learning_rate, args.residual_weight, args.pilot, args.resume)
        if best:
            print(f"Exporting {best.name}", flush=True)
            export(args.out / "model", best, args.speaker_name)


if __name__ == "__main__":
    main()
