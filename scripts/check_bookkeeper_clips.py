"""Cross-check aligned training clips using local Whisper."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import wave

from faster_whisper import WhisperModel
import numpy as np


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", ""))


def whisper_audio(pcm, rate):
    timeline = np.arange(len(pcm) * 16000 // rate) * (rate / 16000)
    return np.interp(timeline, np.arange(len(pcm)), pcm).astype(np.float32) / 32768


def transcribe_words(model, pcm, rate):
    from scipy.signal import resample_poly

    segments, _ = model.transcribe(
        resample_poly(pcm.astype(np.float32) / 32768, 2, 3)
        if rate == 24000 else whisper_audio(pcm, rate),
        language="en", word_timestamps=True, vad_filter=True,
    )
    return [(word.start, word.word.strip()) for segment in segments for word in (segment.words or [])
            if word.word.strip()]


def check(row, model):
    with wave.open(row["audio"], "rb") as clip:
        pcm = np.frombuffer(clip.readframes(clip.getnframes()), dtype="<i2")
        rate = clip.getframerate()
    segments, _ = model.transcribe(
        whisper_audio(pcm, rate), language="en", beam_size=1, condition_on_previous_text=False,
    )
    recognized = " ".join(segment.text.strip() for segment in segments)
    agreement = SequenceMatcher(None, words(row["text"]), words(recognized), autojunk=False)
    row.update(asr=recognized, agreement=round(agreement.ratio(), 4))
    return row


def load_asr(path):
    return WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=4,
                        num_workers=4, local_files_only=True)


def check_dataset(out, model, validation_ranges=None):
    rows = [json.loads(line) for line in
            (out / "candidates.jsonl").read_text(encoding="utf-8").splitlines()]
    checked = out / "checked.jsonl"
    prior = {}
    if checked.exists():
        contents = checked.read_text(encoding="utf-8")
        finished = contents if contents.endswith("\n") else contents[:contents.rfind("\n") + 1]
        if finished != contents:
            # Ignore an incomplete cache record left by a stopped worker.
            checked.write_text(finished, encoding="utf-8")
        prior = {row["audio"]: row for row in (json.loads(line) for line in finished.splitlines())}
    pending = [row for row in rows if row["audio"] not in prior]
    with checked.open("a", encoding="utf-8") as output, ThreadPoolExecutor(4) as pool:
        for index, row in enumerate(pool.map(lambda item: check(item, model), pending), 1):
            output.write(json.dumps(row) + "\n")
            output.flush()
            prior[row["audio"]] = row
            if index % 20 == 0:
                print(f"Checked {index}/{len(pending)} clips", flush=True)
    train, validation = [], []
    kept = [prior[row["audio"]] for row in rows if prior[row["audio"]]["agreement"] >= 0.80]
    if validation_ranges is None:
        # Hold out source blocks across the recording, with at least two clips when available.
        size = max(2, round(len(kept) * 0.04))
        groups = min(4, size)
        indexes = {index for block in range(groups)
                   for index in range((block + 1) * len(kept) // (groups + 1),
                                      (block + 1) * len(kept) // (groups + 1) + size // groups
                                      + (block < size % groups))}
        for index, row in enumerate(kept):
            (validation if index in indexes else train).append(row)
    else:
        for row in kept:
            held_out = any(row["start"] < end and row["end"] > start for start, end in validation_ranges)
            (validation if held_out else train).append(row)
    if not train or not validation:
        raise ValueError("Need usable clips in both training and validation; check the transcript and recording")
    for name, split in (("train", train), ("validation", validation)):
        temporary = out / f"{name}.partial.jsonl"
        temporary.write_text(
            "".join(json.dumps(row) + "\n" for row in split), encoding="utf-8",
        )
        temporary.replace(out / f"{name}.jsonl")
        seconds = sum(row["end"] - row["start"] for row in split)
        print(f"{name}: {len(split)} clips, {seconds:.1f} seconds", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("model", type=Path)
    args = parser.parse_args()
    ranges = [(minute * 60, minute * 60 + 30) for minute in (12, 30, 48, 66)]
    check_dataset(args.out, load_asr(args.model), ranges)


if __name__ == "__main__":
    main()
