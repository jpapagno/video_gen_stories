"""Compare local Qwen inference strategies on the same narration passages."""

import argparse
from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import platform
import sqlite3
import time
import wave

from pipeline_io import RUNS
from .narrate import (assemble_audio, chunks, generate_waveforms, load_model,
                      set_decoder_device, write_chunk)
from .predictor import install_predictor
from .speaker import DEFAULT_STORY_PROFILE, clone_prompt, load_profile, model_fingerprint


@dataclass(frozen=True)
class Mode:
    predictor: str = "stock"
    decoder: str = "cuda"
    batch_size: int = 1
    threads: int = 4
    cudnn_priority: bool = False
    disable_tf32: bool = False
    static_cache: bool = False


MODES = {
    "stock-gpu": Mode(),
    "stock-cpu-decoder": Mode(decoder="cpu"),
    "fixed": Mode(predictor="fixed"),
    "graph": Mode(predictor="graph"),
    "batch-two": Mode(batch_size=2),
    "graph-one-thread": Mode(predictor="graph", threads=1),
    "graph-cudnn": Mode(predictor="graph", cudnn_priority=True),
    "stock-no-tf32": Mode(disable_tf32=True),
    "graph-static-cache": Mode(predictor="graph", static_cache=True),
}
CORE = ("stock-gpu", "stock-cpu-decoder", "fixed", "graph")
FIXTURE = Path(__file__).with_name("benchmark_passages.txt")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run_mode(name, mode, folder, model, generate, conditioning, recipe, profile, parts):
    import torch
    from torch.nn.attention import SDPBackend, sdpa_kernel

    folder.mkdir()
    decoder = set_decoder_device(model, mode.decoder)
    torch.set_num_threads(mode.threads)
    torch.cuda.empty_cache()
    talker = model.model.talker
    original_predictor = talker.code_predictor.generate
    original_decode = decoder.decode
    original_prepare = talker.prepare_inputs_for_generation
    original_generate = talker.generate
    previous_tf32 = torch.backends.cudnn.allow_tf32
    codec_hashes, sample_hashes = [], []
    codec_seconds = 0.0

    def decode(codes, *args, **kwargs):
        nonlocal codec_seconds
        codec_hashes.extend(sha(entry["audio_codes"].cpu().contiguous().numpy().tobytes()) for entry in codes)
        torch.cuda.synchronize()
        start = time.perf_counter()
        result = original_decode(codes, *args, **kwargs)
        torch.cuda.synchronize()
        codec_seconds += time.perf_counter() - start
        return result

    def prepare_static(input_ids, attention_mask=None, inputs_embeds=None, **kwargs):
        inputs = original_prepare(input_ids, attention_mask=attention_mask, inputs_embeds=inputs_embeds, **kwargs)
        if attention_mask is not None:
            inputs["attention_mask"] = attention_mask
        return inputs

    def generate_static(*args, **kwargs):
        return original_generate(*args, **kwargs, cache_implementation="static", disable_compile=True)

    attention = (sdpa_kernel([SDPBackend.CUDNN_ATTENTION, SDPBackend.FLASH_ATTENTION,
                              SDPBackend.EFFICIENT_ATTENTION, SDPBackend.MATH], set_priority=True)
                 if mode.cudnn_priority else nullcontext())
    try:
        if mode.predictor != "stock":
            install_predictor(model, mode.predictor)
        if mode.static_cache:
            talker.prepare_inputs_for_generation = prepare_static
            talker.generate = generate_static
        if mode.disable_tf32:
            torch.backends.cudnn.allow_tf32 = False
        decoder.decode = decode
        torch.cuda.reset_peak_memory_stats()
        elapsed = 0.0
        with attention:
            for start in range(0, len(parts), mode.batch_size):
                group = parts[start:start + mode.batch_size]
                clock = time.perf_counter()
                samples = generate_waveforms(generate, conditioning, recipe, group)
                torch.cuda.synchronize()
                elapsed += time.perf_counter() - clock
                for index, waveform in enumerate(samples, start + 1):
                    sample_hashes.append(sha(waveform.tobytes()))
                    write_chunk(folder / f"{index:04d}.wav", waveform)
                print(f"{name}: {start + len(group)}/{len(parts)} passages", flush=True)
        peak_allocated = torch.cuda.max_memory_allocated() / 1024**2
        peak_reserved = torch.cuda.max_memory_reserved() / 1024**2
        audio = folder / "finished.wav"
        clock = time.perf_counter()
        assemble_audio(folder, audio, profile, len(parts))
        finish_seconds = time.perf_counter() - clock
        with wave.open(str(audio), "rb") as track:
            return {"mode": name, "status": "complete", "inference_seconds": elapsed,
                    "waveform_decode_seconds": codec_seconds, "finish_seconds": finish_seconds,
                    "audio_seconds": track.getnframes() / track.getframerate(),
                    "peak_allocated_mib": peak_allocated, "peak_reserved_mib": peak_reserved,
                    "codec_sha256": codec_hashes, "samples_sha256": sample_hashes,
                    "finished_pcm_sha256": sha(track.readframes(track.getnframes()))}
    finally:
        talker.code_predictor.generate = original_predictor
        talker.prepare_inputs_for_generation = original_prepare
        talker.generate = original_generate
        decoder.decode = original_decode
        torch.backends.cudnn.allow_tf32 = previous_tf32


def save_report(folder, report):
    baseline = report["results"][0]
    for row in report["results"]:
        if row["status"] == baseline["status"] == "complete":
            row["speedup"] = baseline["inference_seconds"] / row["inference_seconds"]
            for field in ("codec_sha256", "samples_sha256", "finished_pcm_sha256"):
                row[f"{field}_matches_stock"] = row[field] == baseline[field]
    (folder / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    lines = ["# Qwen narration benchmark", "",
             f'{report["gpu"]} · {report["profile"]} · {report["passages"]} passages', "",
             "| Mode | Inference | Speedup | Peak allocated VRAM | Codec tokens match | Finished PCM matches |",
             "| --- | ---: | ---: | ---: | --- | --- |"]
    for row in report["results"]:
        if row["status"] == "complete":
            speedup = f'{row["speedup"]:.2f}×' if "speedup" in row else "—"
            lines.append(f'| {row["mode"]} | {row["inference_seconds"]:.2f} s | {speedup} | '
                         f'{row["peak_allocated_mib"]:.0f} MiB | '
                         f'{row.get("codec_sha256_matches_stock", "—")} | '
                         f'{row.get("finished_pcm_sha256_matches_stock", "—")} |')
        else:
            lines.append(f'| {row["mode"]} ({row["status"]}) | — | — | — | — | — |')
    lines += ["", "Inference includes model generation and waveform decoding with the model already loaded. "
              "Graph capture is included in the first graph passage. The JSON report records setup and finishing "
              "times, software versions, hashes, and any mode failures."]
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default=DEFAULT_STORY_PROFILE)
    parser.add_argument("--text", type=Path, help="Use a local transcript instead of the bundled passages")
    parser.add_argument("--limit", type=int, help="Render only the first N passages")
    parser.add_argument("--suite", choices=("core", "desktop"), default="core")
    parser.add_argument("--mode", choices=MODES, action="append", help="Select modes. Stock GPU always runs first.")
    parser.add_argument("--out", type=Path, default=RUNS / "voice-benchmarks" /
                        datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    profile = load_profile(args.profile)
    source = (args.text or FIXTURE).read_text(encoding="utf-8-sig")
    parts = (chunks(source, profile.get("chunk_words", 90)) if args.text else
             source.strip().split("\n\n"))
    parts = parts[:args.limit]
    if not parts or not all(part.strip() for part in parts):
        parser.error("Benchmark needs nonempty narration passages")
    selected = tuple(dict.fromkeys(("stock-gpu", *(args.mode or (MODES if args.suite == "desktop" else CORE)))))
    recipe = {"model": profile["model"], "seed": 42, "temperature": .7, "top_p": .9,
              "max_new_tokens": 2200, **profile.get("sampling", {})}
    import torch
    from importlib.metadata import version

    if not torch.cuda.is_available():
        parser.error("This benchmark requires a CUDA-capable Qwen environment")
    RUNS.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(RUNS / "voice-queue.sqlite3", timeout=0)) as queue:
        try:
            queue.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if "locked" in str(error):
                parser.error("The production voice worker is using the GPU. Pause it or let narration finish first.")
            raise
        args.out.mkdir(parents=True, exist_ok=False)
        fingerprint = model_fingerprint(profile)
        clock = time.perf_counter()
        model = load_model(recipe, "cuda")
        if profile["engine"] == "custom_voice":
            generate = model.generate_custom_voice
            conditioning = {"speaker": profile["speaker"], "language": "Auto"}
        else:
            generate = model.generate_voice_clone
            conditioning = {"voice_clone_prompt": clone_prompt(model, profile, fingerprint), "language": "English"}
        report = {"gpu": torch.cuda.get_device_name(), "gpu_memory_mib": torch.cuda.get_device_properties(0).total_memory / 1024**2,
                  "platform": platform.platform(), "torch": torch.__version__, "qwen_tts": version("qwen-tts"),
                  "transformers": version("transformers"), "profile": args.profile, "model_fingerprint": fingerprint,
                  "sampling": recipe, "passages": len(parts), "passages_sha256": sha("\n\n".join(parts).encode()),
                  "model_setup_seconds": time.perf_counter() - clock, "results": []}
        for name in selected:
            try:
                row = run_mode(name, MODES[name], args.out / name, model, generate, conditioning,
                               recipe, profile, parts)
            except (RuntimeError, ValueError) as error:
                status = "out of memory" if isinstance(error, torch.cuda.OutOfMemoryError) else "failed"
                row = {"mode": name, "status": status, "error": str(error)}
                print(f"{name}: {status}: {error}", flush=True)
            report["results"].append(row)
            save_report(args.out, report)
            if name == "stock-gpu" and row["status"] != "complete":
                raise SystemExit(f"Stock GPU reference failed. See {args.out / 'report.json'}")
    print(args.out / "report.md", flush=True)


if __name__ == "__main__":
    main()
