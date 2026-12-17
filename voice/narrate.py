"""Render prepared text with a saved speaker across resumable chunks."""
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path

from .speaker import DEFAULT_STORY_PROFILE, load_profile, load_profile_file, model_fingerprint, clone_prompt


os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
ROOT = Path(__file__).resolve().parents[1]
CPU_PYTHON = ROOT / ".venv/Scripts/python.exe"
DEFAULT_BATCH_SIZE = 2
DEFAULT_DECODER_DEVICE = "cuda"


def chunks(text, limit=90):
    text = text.strip()
    sentences = re.split(r"(?<=[.!?])\s+", text)
    result, current = [], []
    for sentence in sentences:
        words = sentence.split()
        # Bound unusually long sentences as well as ordinary paragraphs.
        for start in range(0, len(words), limit):
            piece = words[start:start + limit]
            if current and len(current) + len(piece) > limit:
                result.append(" ".join(current))
                current = []
            current.extend(piece)
    if current:
        result.append(" ".join(current))
    return result


def finish_audio(source, destination, settings, rate):
    # Use the same bundled FFmpeg as animation and assembly in the local CPU environment.
    ffmpeg = subprocess.check_output([str(CPU_PYTHON), "-c",
        "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())"], text=True).strip()
    eq = settings["equalizer"]
    filters = []
    if "tempo" in settings:
        filters.append(f'atempo={settings["tempo"]}')
    filters.append(f'equalizer=f={eq["frequency_hz"]}:t=q:w={eq["q"]}:g={eq["gain_db"]}')
    if "high_shelf" in settings:
        shelf = settings["high_shelf"]
        filters.append(f'highshelf=f={shelf["frequency_hz"]}:t=q:w={shelf["q"]}:g={shelf["gain_db"]}')
    audio_format = ["-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le"]
    command = [ffmpeg, "-nostdin", "-v", "error", "-y"]
    level = settings.get("speech_level")
    if level:
        # Match the audition's floating-point EQ pass before PCM quantization.
        filters.append("volume=0dB")
    equalized = destination.with_suffix(".eq.wav") if level else destination
    try:
        subprocess.run([*command, "-i", str(source), "-af", ",".join(filters),
                        *audio_format, str(equalized)], check=True)
        if level:
            rms_dbfs = float(subprocess.check_output(
                [str(CPU_PYTHON), "-m", "voice.speech_level", str(equalized)], cwd=ROOT, text=True))
            gain = min(0, level["target_dbfs"] - rms_dbfs)
            peak = 10 ** (level["peak_dbfs"] / 20)
            limiter = f"volume={gain}dB,alimiter=limit={peak:.8f}:attack=4:release=25:level=false:latency=true"
            subprocess.run([*command, "-i", str(equalized), "-af", limiter,
                            *audio_format, str(destination)], check=True)
    finally:
        if level:
            equalized.unlink(missing_ok=True)


def add_performance_options(parser):
    parser.add_argument("--batch-size", type=int, choices=(1, 2),
                        help="Synthesize up to two consecutive chunks together (default: 2)")
    parser.add_argument("--decoder-device", choices=("cuda", "cpu"),
                        help="Device for decoding speech tokens into audio (default: cuda)")


def chunk_cache_path(output, recipe):
    key = hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()[:12]
    return output.parent / (output.stem + "-chunks-" + key)


def recover_capped_chunk(text, synthesize, sample_cap, *, depth=0):
    """Split a capped result at nearby punctuation without changing the words."""
    words = text.split()
    if depth >= 4 or len(words) < 2:
        raise RuntimeError("Qwen still hit its token cap after splitting the narration chunk")
    middle = len(words) // 2
    candidates = [index for index in range(max(1, middle // 2), min(len(words), middle + middle // 2 + 1))
                  if words[index - 1].rstrip("\"'”’").endswith((".", "!", "?", ";", ","))]
    cut = min(candidates, key=lambda index: abs(index - middle), default=middle)
    recovered = []
    for part in (" ".join(words[:cut]), " ".join(words[cut:])):
        samples = synthesize(part)
        if samples.size >= sample_cap:
            recovered.extend(recover_capped_chunk(part, synthesize, sample_cap, depth=depth + 1))
        else:
            recovered.append(samples)
    return recovered


def load_model(recipe, inference_device):
    import torch
    from qwen_tts import Qwen3TTSModel

    if inference_device == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable in this Python environment; use .venv-qwen")
    torch.set_num_threads(4)
    model_device = "cuda:0" if inference_device == "cuda" else "cpu"
    return Qwen3TTSModel.from_pretrained(str(ROOT / recipe["model"]), device_map=model_device,
        dtype=torch.float16 if inference_device == "cuda" else torch.float32,
        attn_implementation="sdpa", local_files_only=True)


def set_decoder_device(model, decoder_device):
    import torch

    decoder = model.model.speech_tokenizer
    device = torch.device("cuda:0" if decoder_device == "cuda" else "cpu")
    decoder.model.to(device=device, dtype=torch.float32)
    decoder.device = device
    return decoder


def generate_waveforms(generate, conditioning, recipe, texts):
    import numpy as np
    import torch

    torch.manual_seed(recipe["seed"])
    with torch.inference_mode():
        wavs, rate = generate(
            text=texts[0] if len(texts) == 1 else texts, **conditioning, non_streaming_mode=True,
            max_new_tokens=recipe["max_new_tokens"], do_sample=True,
            top_p=recipe["top_p"], temperature=recipe["temperature"])
    if len(wavs) != len(texts) or rate != 24000:
        raise RuntimeError("Qwen returned an unexpected number of chunks or audio sample rate")
    result = [np.asarray(wav, dtype=np.float32) for wav in wavs]
    if any(samples.ndim != 1 or not samples.size or not np.isfinite(samples).all() for samples in result):
        raise ValueError("Qwen returned invalid audio samples")
    return result


def write_chunk(path, samples):
    import numpy as np
    import soundfile as sf

    peak = float(np.max(np.abs(samples)))
    if peak > .95:
        samples = samples * (.95 / peak)
    temp = path.with_suffix(".partial.wav")
    sf.write(temp, samples, 24000, subtype="PCM_16")
    temp.replace(path)


def matches_reference(reference, candidate):
    # Compare sample bytes, including signs of zero, before reusing a graph with the same recipe.
    return all(left.tobytes() == right.tobytes() for left, right in zip(reference, candidate, strict=True))


def render_chunks(cache, recipe, batch_size, decoder_device, inference_device="cuda"):
    from .predictor import install_predictor, supported

    parts = recipe["chunks"]
    paths = [cache / f"{number:04d}.wav" for number in range(1, len(parts) + 1)]
    if all(path.is_file() for path in paths):
        return
    import numpy as np
    import torch

    try:
        model = load_model(recipe, inference_device)
        decoder = set_decoder_device(model, decoder_device)
        if inference_device == "cuda":
            torch.cuda.empty_cache()
        profile = recipe["profile"]
        custom_voice = profile["engine"] == "custom_voice"
        if custom_voice:
            generate = model.generate_custom_voice
            conditioning = {"speaker": profile["speaker"], "language": "Auto"}
            samples_per_token = decoder.model.get_decode_upsample_rate()
        else:
            generate = model.generate_voice_clone
            conditioning = {"voice_clone_prompt": clone_prompt(model, profile, recipe["model_fingerprint"]),
                            "language": "English"}
        bookkeeper = load_profile("fine_tuned_bookkeeper_v1") if custom_voice else {}
        verify_graph = (custom_voice and profile == bookkeeper and batch_size == 1
                        and inference_device == decoder_device == "cuda" and supported())
        original_predictor = None
        predictor = model.model.talker.code_predictor if verify_graph else None

        def synthesize(texts):
            nonlocal verify_graph, original_predictor
            if verify_graph:
                verify_graph = False
                reference = generate_waveforms(generate, conditioning, recipe, texts)
                original_predictor = predictor.generate
                try:
                    install_predictor(model, "graph")
                    candidate = generate_waveforms(generate, conditioning, recipe, texts)
                    if not matches_reference(reference, candidate):
                        raise ValueError("first-chunk samples differed from stock")
                except (RuntimeError, ValueError) as error:
                    predictor.generate = original_predictor
                    original_predictor = None
                    print(f"Using stock Qwen predictor: {error}", flush=True)
                else:
                    print("CUDA-graph predictor matched the stock first chunk exactly", flush=True)
                return reference
            try:
                return generate_waveforms(generate, conditioning, recipe, texts)
            except (RuntimeError, ValueError) as error:
                if original_predictor is None:
                    raise
                predictor.generate = original_predictor
                original_predictor = None
                print(f"Retrying this chunk with the stock Qwen predictor: {error}", flush=True)
                return generate_waveforms(generate, conditioning, recipe, texts)

        sample_cap = (recipe["max_new_tokens"] - 1) * samples_per_token if custom_voice else 180 * 24000
        for start in range(0, len(parts), batch_size):
            texts = parts[start:start + batch_size]
            group = paths[start:start + batch_size]
            if all(path.is_file() for path in group):
                continue
            # Replay an incomplete group in its original order so sampling stays reproducible.
            print(f"Rendering {start + 1}/{len(parts)} (batch size {len(group)})", flush=True)
            wavs = synthesize(texts)
            for number, (path, text, samples) in enumerate(zip(group, texts, wavs), start + 1):
                if path.is_file():
                    continue
                if samples.size >= sample_cap:
                    print(f"Chunk {number} hit the token cap. Retrying in shorter segments.", flush=True)
                    try:
                        segments = recover_capped_chunk(text, lambda part: synthesize([part])[0], sample_cap)
                    except RuntimeError as error:
                        raise RuntimeError(f"Chunk {number} could not be recovered: {error}") from error
                    samples = np.concatenate(segments)
                write_chunk(path, samples)
    except torch.cuda.OutOfMemoryError as error:
        raise RuntimeError(
            "GPU memory exhausted. Free GPU memory and retry to resume, or use "
            "--batch-size 1 --decoder-device cpu for a separate low-memory render."
        ) from error


def assemble_audio(cache, output, profile, count, paragraph_ends=(), paragraph_pause=None):
    import numpy as np
    import soundfile as sf

    sentence_pauses = "sentence_pauses" in profile.get("finish", {})
    if sentence_pauses:
        subprocess.run([str(CPU_PYTHON), "-m", "voice.pauses", str(cache.resolve())], cwd=ROOT, check=True)
    temp = output.with_suffix(".partial.wav")
    rate = sf.info(cache / "0001.wav").samplerate
    with sf.SoundFile(temp, "w", samplerate=rate, channels=1, subtype="PCM_16", format="WAV") as sink:
        for number in range(1, count + 1):
            source = cache / f"{number:04d}.wav"
            paced = cache / f"{number:04d}-paced.wav"
            if sentence_pauses and paced.exists():
                source = paced
            samples, chunk_rate = sf.read(source, dtype="float32")
            if chunk_rate != rate or samples.ndim != 1:
                raise ValueError("Inconsistent chunk audio")
            sink.write(samples)
            if number < count:
                pause = paragraph_pause if number in paragraph_ends else .6
                sink.write(np.zeros(round(pause * rate), dtype=np.float32))
    if "finish" in profile:
        finished = output.with_suffix(".finished.partial.wav")
        try:
            finish_audio(temp, finished, profile["finish"], rate)
            if sf.info(finished).frames == 0:
                raise ValueError("Voice finishing produced empty audio")
            finished.replace(output)
        finally:
            temp.unlink(missing_ok=True)
            finished.unlink(missing_ok=True)
    else:
        temp.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--profile", default=DEFAULT_STORY_PROFILE,
                          help="Saved voice profile (default: %(default)s)")
    profiles.add_argument("--profile-file", type=Path, help="Saved voice profile JSON")
    parser.add_argument("--chunk-words", type=int, help="Maximum words per resumable chunk")
    parser.add_argument("--paragraph-pause", type=float, help="Seconds of silence at blank-line breaks")
    parser.add_argument("--inference-device", choices=("cuda", "cpu"), default="cuda")
    add_performance_options(parser)
    parser.add_argument("--preview-chunks", type=int, help="Render only the first N chunks")
    parser.add_argument("--plan-only", action="store_true", help="Check text/chunking without loading the model")
    args = parser.parse_args()
    profile = load_profile_file(args.profile_file) if args.profile_file else load_profile(args.profile)
    profile_name = str(args.profile_file) if args.profile_file else args.profile
    chunk_words = args.chunk_words if args.chunk_words is not None else profile.get("chunk_words", 90)
    if not 10 <= chunk_words <= 180:
        parser.error("--chunk-words must be between 10 and 180")
    text = args.input.read_text(encoding="utf-8")
    paragraph_ends = set()
    if args.paragraph_pause is None:
        parts = chunks(text, limit=chunk_words)
    else:
        if not math.isfinite(args.paragraph_pause) or args.paragraph_pause < 0:
            parser.error("--paragraph-pause must be a finite, nonnegative number")
        parts = []
        for paragraph in re.split(r"\n(?:[ \t]*\n)+", text.strip()):
            parts.extend(chunks(paragraph, limit=chunk_words))
            paragraph_ends.add(len(parts))
    if args.preview_chunks is not None:
        if args.preview_chunks < 1:
            parser.error("--preview-chunks must be positive")
        parts = parts[:args.preview_chunks]
    if not parts:
        parser.error("Input contains no narration text")
    print(f"{len(parts)} chunks; {sum(len(p.split()) for p in parts)} words", flush=True)
    engine_label = "fine-tuned speaker" if profile["engine"] == "custom_voice" else "fixed-reference cloning"
    print(f"Voice profile: {profile_name} ({profile['display_name']}); {engine_label}", flush=True)
    if args.plan_only:
        return
    import soundfile as sf

    fingerprint = model_fingerprint(profile)
    recipe = {"workflow": "fixed-speaker-v1", "chunks": parts, "profile": profile,
              "selected_profile": profile_name, "model": profile["model"], "model_fingerprint": fingerprint,
              "max_new_tokens": 2200, "temperature": .7, "top_p": .9, "seed": 42,
              "non_streaming_mode": True,
              "note": "One pinned speaker prompt reused for every chunk; expression may still vary."}
    if profile["engine"] == "custom_voice":
        recipe.update(workflow="custom-voice-v1", note="Speaker conditioning is stored in the checkpoint.")
    for setting in ("seed", "temperature", "top_p", "max_new_tokens"):
        if setting in profile.get("sampling", {}):
            recipe[setting] = profile["sampling"][setting]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        raise FileExistsError(f"Output already exists: {args.out}; choose another --out")
    batch_size = args.batch_size or profile.get("batch_size", DEFAULT_BATCH_SIZE)
    decoder_device = args.decoder_device or (DEFAULT_DECODER_DEVICE if args.inference_device == "cuda" else "cpu")
    if args.inference_device == "cpu":
        if decoder_device != "cpu":
            parser.error("CPU inference requires the CPU audio decoder")
        recipe["inference_device"] = "cpu"
    # Keep the original cache key for callers replaying the serial CPU-decoder recipe.
    cache = chunk_cache_path(args.out, recipe)
    if (batch_size, decoder_device) != (1, "cpu"):
        workflow = "custom-voice-v1" if profile["engine"] == "custom_voice" else "fixed-speaker-v2"
        optimized = dict(recipe, workflow=workflow, batch_size=batch_size, decoder_device=decoder_device)
        optimized_cache = chunk_cache_path(args.out, optimized)
        if (args.batch_size is None and args.decoder_device is None and not optimized_cache.exists()
                and any(cache.glob("[0-9][0-9][0-9][0-9].wav"))):
            batch_size, decoder_device = 1, "cpu"
            print("Resuming the existing serial CPU-decoder cache", flush=True)
        else:
            recipe, cache = optimized, optimized_cache
    print(f"Batch size: {batch_size}; audio decoder: {decoder_device.upper()}", flush=True)
    cache.mkdir(exist_ok=True)
    (cache / "recipe.json").write_text(json.dumps(recipe, indent=2), encoding="utf-8")
    (cache / "spoken-text.txt").write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    render_chunks(cache, recipe, batch_size, decoder_device, args.inference_device)
    assemble_audio(cache, args.out, profile, len(parts), paragraph_ends, args.paragraph_pause)
    args.out.with_suffix(".json").write_text(json.dumps({"status": "complete", "recipe": recipe,
        "audio_seconds": sf.info(args.out).duration, "chunk_cache": str(cache)}, indent=2), encoding="utf-8")
    print(f"Saved {args.out.resolve()} ({sf.info(args.out).duration / 60:.1f} minutes)", flush=True)


if __name__ == "__main__":
    main()
