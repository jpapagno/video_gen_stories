"""Add room at sentence breaks without stretching the generated speech."""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import wave

import numpy as np
from scipy.signal import resample_poly


WORD = re.compile(r"\b\w+(?:['’]\w+)*\b")
SENTENCE_END = re.compile(r"[.!?]+[”’\"')\]]*\s+")


def tokens(text):
    return WORD.findall(text.lower().replace("’", "'"))


def add_pauses(audio, rate, text, seconds, model):
    boundaries = [len(tokens(text[:match.start()])) - 1 for match in SENTENCE_END.finditer(text)]
    if not boundaries:
        return audio
    mono = resample_poly(audio.astype(np.float32) / 32768, 16000, rate)
    segments, _ = model.transcribe(mono, language="en", beam_size=5, word_timestamps=True, vad_filter=True)
    spoken = [(token, word.start, word.end) for segment in segments for word in segment.words
              for token in tokens(word.word)]
    pairs = SequenceMatcher(None, tokens(text), [word for word, _, _ in spoken], autojunk=False)
    aligned = {a + i: b + i for a, b, size in pairs.get_matching_blocks() for i in range(size)}
    half_window = round(.010 * rate)
    fade_samples = round(.005 * rate)
    window = np.ones(2 * half_window + 1) / (2 * half_window + 1)
    padding = np.zeros(round(seconds * rate), dtype=np.int16)
    fade = np.linspace(1, 0, fade_samples)
    parts = []
    start = 0
    for position in boundaries:
        before, after = aligned.get(position), aligned.get(position + 1)
        if before is None or after != before + 1:
            continue
        a = round(spoken[before][2] * rate)
        b = min(len(audio), round(spoken[after][1] * rate))
        if b - a < round(.035 * rate):
            continue
        power = np.square(audio[a:b].astype(float))
        smoothed = np.convolve(power, window, mode="valid")
        # Skip gaps with audible speech or noise instead of cutting through it.
        offset = int(np.argmin(smoothed))
        if smoothed[offset] > 175 ** 2:
            continue
        cut = a + offset + half_window
        left, right = cut - fade_samples, cut + fade_samples
        if left < start or right > len(audio):
            continue
        parts.extend((audio[start:left], (audio[left:cut] * fade).astype(np.int16), padding,
                      (audio[cut:right] * (1 - fade)).astype(np.int16)))
        start = right
    parts.append(audio[start:])
    return np.concatenate(parts) if start else audio


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    args = parser.parse_args()
    recipe = json.loads((args.cache / "recipe.json").read_text(encoding="utf-8"))
    settings = recipe["profile"]["finish"]["sentence_pauses"]
    chunks = recipe["chunks"]
    model = None
    for index, text in enumerate(chunks, 1):
        target = args.cache / f"{index:04d}-paced.wav"
        if target.exists() or not SENTENCE_END.search(text):
            continue
        if model is None:
            from faster_whisper import WhisperModel

            model = WhisperModel(settings["model"], revision=settings["revision"], local_files_only=True,
                                 device="cpu", compute_type="int8", cpu_threads=4)
        with wave.open(str(args.cache / f"{index:04d}.wav"), "rb") as source:
            params = source.getparams()
            if params.nchannels != 1 or params.sampwidth != 2:
                raise ValueError("Expected mono PCM16 narration")
            audio = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
        audio = add_pauses(audio, params.framerate, text, settings["seconds"], model)
        temporary = target.with_suffix(".partial.wav")
        with wave.open(str(temporary), "wb") as sink:
            sink.setparams(params)
            sink.writeframes(audio.tobytes())
        temporary.replace(target)


if __name__ == "__main__":
    main()
