"""Prepare aligned training clips, with the original Bookkeeper dataset as the CLI default."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import wave

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "media/voice-reference"
RECORDING = SOURCE / "youtube-2Zb4xrM2MVM-full.webm"
CAPTIONS = RECORDING.with_suffix(".en-orig.json3")
RATE = 24000


def caption_words(captions=CAPTIONS):
    events = json.loads(captions.read_text(encoding="utf-8-sig"))["events"]
    words = []
    for event in events:
        for part in event.get("segs", []):
            word = part["utf8"].strip()
            if word:
                start = (event["tStartMs"] + part.get("tOffsetMs", 0)) / 1000
                words.append((start, word))
    return words


def boundaries(words, duration):
    """Favor sentence boundaries and pauses while bounding example length."""
    start = 0
    while start < len(words):
        start_time = words[start][0]
        choices = []
        end = start + 1
        while end <= len(words):
            next_time = words[end][0] if end < len(words) else duration
            last_time, last_word = words[end - 1]
            span = last_time - start_time
            if span > 13:
                break
            gap = next_time - last_time
            if span >= 6 or end == len(words):
                sentence = bool(re.search(r"""[.!?]["'’”]?$""", last_word))
                score = min(gap, 1.1) + 0.55 * sentence - 0.07 * abs(span - 9)
                choices.append((score, end))
            end += 1
        _, finish = max(choices) if choices else (0, max(start + 1, end - 1))
        yield start, finish
        start = finish


def quiet_cut(energy, stamp, previous_stamp):
    earliest = max(0, int(max(stamp - 0.29, previous_stamp + 0.08) * 100))
    latest = min(len(energy), int((stamp + 0.07) * 100))
    if latest <= earliest:
        return round(stamp * RATE)
    return (earliest + int(np.argmin(energy[earliest:latest]))) * (RATE // 100)


def prepare(out, recording=RECORDING, captions=CAPTIONS, reference=None, *, ffmpeg=None, asr=None):
    out.mkdir(parents=True, exist_ok=True)
    clips = out / "clips"
    clips.mkdir(exist_ok=True)
    ffmpeg = ffmpeg or SOURCE / "tools/ffmpeg.exe"
    reference = reference or ROOT / "assets/voices/bookkeeper-v1/reference.wav"
    decoded = subprocess.run(
        [str(ffmpeg), "-nostdin", "-v", "error", "-i", str(recording), "-map", "0:a:0", "-ac", "1",
         "-ar", str(RATE), "-f", "s16le", "-"], check=True, stdout=subprocess.PIPE,
    )
    audio = np.frombuffer(decoded.stdout, dtype="<i2")
    duration = len(audio) / RATE
    hop = RATE // 100
    if len(audio) < RATE * 2:
        raise ValueError("The source recording is too short to segment")
    frames = audio[:len(audio) // hop * hop].reshape(-1, hop).astype(np.float32)
    energy = np.mean(frames ** 2, axis=1)
    energy = np.convolve(energy, [0.25, 0.5, 0.25], mode="same")
    if captions is None:
        from scripts.check_bookkeeper_clips import transcribe_words
        words = transcribe_words(asr, audio, RATE)
    else:
        words = caption_words(captions)
    if not words or any(not 0 <= start < duration for start, _ in words):
        raise ValueError("Word timestamps must fall inside the source audio")
    if any(left[0] > right[0] for left, right in zip(words, words[1:])):
        raise ValueError("Word timestamps go backward")
    rows = []
    for index, (first, end) in enumerate(boundaries(words, duration)):
        start = quiet_cut(energy, words[first][0], words[first - 1][0] if first else 0)
        stop = min(len(audio), round((words[end - 1][0] + 0.85) * RATE))
        if end < len(words):
            next_cut = quiet_cut(energy, words[end][0], words[end - 1][0])
            stop = next_cut if next_cut - start <= 16 * RATE else stop
        text = " ".join(word for _, word in words[first:end])
        if not 2 <= (stop - start) / RATE <= 16 or end - first < 5 or "[" in text:
            continue
        path = clips / f"{index:04d}.wav"
        with wave.open(str(path), "wb") as clip:
            clip.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            clip.writeframes(audio[start:stop].tobytes())
        rows.append({"audio": str(path), "text": text, "ref_audio": str(reference),
                     "start": start / RATE, "end": stop / RATE})
    if not rows:
        raise ValueError("Preparation produced no usable speech clips")
    temporary = out / "candidates.partial.jsonl"
    temporary.write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8",
    )
    temporary.replace(out / "candidates.jsonl")
    print(f"Prepared {len(rows)} clips, {sum(row['end'] - row['start'] for row in rows):.1f} "
          f"seconds from {duration:.1f} seconds of source audio.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    prepare(parser.parse_args().out.resolve())
