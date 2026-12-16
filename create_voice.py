"""Render a transcript as narration with the local Qwen voice engine."""
import argparse
from contextlib import closing, nullcontext
import os
from pathlib import Path
import sqlite3
import wave

from pipeline_io import ROOT, RUNS, read, run_command, write
from story_creator.prepare import prepare_text
from voice.narrate import add_performance_options
from voice.speaker import DEFAULT_STORY_PROFILE


def wav_seconds(path):
    with wave.open(str(path), "rb") as audio:
        seconds = audio.getnframes() / audio.getframerate()
    if seconds <= 0:
        raise ValueError(f"Empty WAV: {path}")
    return seconds


def create_voice(transcript, output, *, profile_file=None, profile=DEFAULT_STORY_PROFILE,
                 batch_size=None, decoder_device=None, paragraph_pause=None, timeout=None,
                 inference_device="cuda"):
    if not output.exists():
        voice_python = os.getenv("VIDEO_VOICE_PYTHON", ROOT / ".venv-qwen/Scripts/python.exe")
        profile_args = ["--profile-file", profile_file] if profile_file else ["--profile", profile]
        performance_args = []
        if batch_size is not None:
            performance_args.extend(["--batch-size", batch_size])
        if decoder_device is not None:
            performance_args.extend(["--decoder-device", decoder_device])
        if inference_device == "cpu":
            performance_args.extend(["--inference-device", "cpu"])
        pacing_args = [] if paragraph_pause is None else ["--paragraph-pause", paragraph_pause]
        RUNS.mkdir(parents=True, exist_ok=True)
        # Qwen workers share one GPU, so hold the lock for the whole render.
        queue_lock = (nullcontext() if inference_device == "cpu" else
                      closing(sqlite3.connect(RUNS / "voice-queue.sqlite3", timeout=86400)))
        with queue_lock as queue:
            if queue is not None:
                queue.execute("BEGIN EXCLUSIVE")
            if not output.exists():
                run_command([voice_python, "-m", "voice", "narrate", transcript,
                             *profile_args, *performance_args, *pacing_args,
                             "--out", output], output.with_name("voice.log"), timeout=timeout)
    return wav_seconds(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    profiles = parser.add_mutually_exclusive_group()
    profiles.add_argument("--profile-file", type=Path)
    profiles.add_argument("--profile", default=DEFAULT_STORY_PROFILE, help="Saved voice profile")
    add_performance_options(parser)
    args = parser.parse_args()
    output = args.out.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    prepared = output.with_suffix(".prepared.txt")
    write(prepared, prepare_text(read(args.transcript)))
    create_voice(prepared, output, profile_file=args.profile_file.resolve() if args.profile_file else None,
                 profile=args.profile, batch_size=args.batch_size, decoder_device=args.decoder_device)
    print(output)


if __name__ == "__main__":
    main()
