"""Render a Qwen CustomVoice checkpoint against the saved Bookkeeper V2 audition."""

import argparse
import gc
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import numpy as np
from safetensors import safe_open
import soundfile as sf
import torch

from qwen_tts import Qwen3TTSModel
from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

from finetune_bookkeeper import BASE, ROOT, SPEAKER, SPEAKER_ID

sys.path.insert(0, str(ROOT))
from voice.narrate import CPU_PYTHON, chunks, finish_audio


def render(out, recipe, name, model, control=False):
    source = BASE if control else model
    tts = Qwen3TTSModel.from_pretrained(
        str(source), device_map="cuda:0", dtype=torch.float16,
        attn_implementation="sdpa", local_files_only=True,
    )
    tts.model.speech_tokenizer.model.to(dtype=torch.float32)
    samples_per_token = tts.model.speech_tokenizer.model.get_decode_upsample_rate()
    args = dict(language="Auto", non_streaming_mode=True,
                max_new_tokens=recipe["max_new_tokens"], do_sample=True,
                temperature=recipe["temperature"], top_p=recipe["top_p"])
    if control:
        with safe_open(model / "model.safetensors", framework="pt", device="cpu") as weights:
            speaker = weights.get_slice("talker.model.codec_embedding.weight")[SPEAKER_ID, :]
        prompt = VoiceClonePromptItem(ref_code=None, ref_spk_embedding=speaker,
                                     x_vector_only_mode=True, icl_mode=False, ref_text=None)
    waveforms = []
    capped_chunks = []
    for text in recipe["chunks"]:
        torch.manual_seed(recipe["seed"])
        if control:
            samples, rate = tts.generate_voice_clone(text=text, voice_clone_prompt=[prompt], **args)
        else:
            samples, rate = tts.generate_custom_voice(text=text, speaker=SPEAKER, **args)
        audio = np.asarray(samples[0], dtype=np.float32)
        if rate != 24000 or not audio.size or not np.isfinite(audio).all():
            raise ValueError("Qwen returned invalid audition audio")
        if audio.size >= (recipe["max_new_tokens"] - 1) * samples_per_token:
            capped_chunks.append(len(waveforms) // 2 + 1)
        waveforms.extend([audio, np.zeros(round(rate * 0.6), dtype=np.float32)])
    raw = out / f"{name}-raw.wav"
    sf.write(raw, np.concatenate(waveforms[:-1]), rate, subtype="PCM_16")
    finish_audio(raw, out / f"{name}.wav", recipe["profile"]["finish"], rate)
    (out / f"{name}-generation.json").write_text(json.dumps({
        "chunks": len(recipe["chunks"]),
        "max_new_tokens": recipe["max_new_tokens"],
        "seed": recipe["seed"],
        "capped_chunks": capped_chunks,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {name}.wav ({sf.info(raw).duration:.2f} seconds)", flush=True)


def comparison(out, candidate):
    parts = []
    for name in ("bookkeeper-v2", candidate):
        path = out / f"{name}.wav"
        samples, rate = sf.read(path, dtype="float32")
        rms = float(subprocess.check_output(
            [str(CPU_PYTHON), "-m", "voice.speech_level", str(path)], cwd=ROOT, text=True,
        ))
        gain = 10 ** ((-27 - rms) / 20)
        peak = float(np.max(np.abs(samples)))
        parts.extend([samples * min(gain, 0.95 / peak), np.zeros(rate * 2, dtype=np.float32)])
    name = "comparison.wav" if candidate == "fine-tuned" else f"comparison-{candidate}.wav"
    sf.write(out / name, np.concatenate(parts[:-1]), rate, subtype="PCM_16")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--model", type=Path, help="CustomVoice checkpoint directory (defaults to out/model)")
    parser.add_argument("--control", action="store_true")
    parser.add_argument("--chunk-words", type=int)
    parser.add_argument("--max-new-tokens", type=int)
    parser.add_argument("--seed", type=int, help="Override the production recipe seed for a controlled audition")
    args = parser.parse_args()
    model = args.model or args.out / "model"
    recipe = json.loads((args.out / "bookkeeper-v2.json").read_text(encoding="utf-8"))["recipe"]
    suffix = ""
    if args.chunk_words:
        recipe["chunks"] = chunks(" ".join(recipe["chunks"]), limit=args.chunk_words)
        suffix = f"-{args.chunk_words}-word-chunks"
    if args.max_new_tokens:
        recipe["max_new_tokens"] = args.max_new_tokens
    if args.seed is not None:
        recipe["seed"] = args.seed
    candidate = "fine-tuned" + suffix
    with sqlite3.connect(ROOT / "outputs/pipeline/voice-queue.sqlite3", timeout=86400) as conn:
        conn.execute("BEGIN EXCLUSIVE")
        render(args.out, recipe, candidate, model)
        if args.control:
            gc.collect()
            torch.cuda.empty_cache()
            render(args.out, recipe, "base-embedding-only" + suffix, model, control=True)
    comparison(args.out, candidate)


if __name__ == "__main__":
    main()
