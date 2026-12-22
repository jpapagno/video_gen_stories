"""Experiment with locally generated captions on a finished production run."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video_assembly.subtitles import (CAPTION_CRF, format_cues, load_model, read_srt, transcribe_track,
                                     write_srt, write_styled_captions)


def narration_tracks(folder, timeline):
    yield folder / "welcome.wav", timeline["welcome_start_seconds"]
    episodes = timeline["episode_runs"]
    for episode, chapter in zip(episodes, timeline["chapters"][1:1 + len(episodes)], strict=True):
        yield folder / episode / "narration.wav", chapter["start_seconds"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Finished one-command production folder")
    parser.add_argument("output", type=Path)
    parser.add_argument("--start", type=float, default=0, help="Start in video seconds")
    parser.add_argument("--seconds", type=float, help="Clip length; defaults to the rest of the video")
    parser.add_argument("--from-srt", type=Path, help="Reuse cues from a previous export of the same interval")
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--burn-in", action="store_true", help="Encode MP4 with visible captions")
    media.add_argument("--mkv", action="store_true", help="Copy the video and audio into an MKV with styled captions")
    args = parser.parse_args()

    folder = args.run.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    timeline = json.loads((folder / "final.json").read_text(encoding="utf-8"))
    source = folder / "final.mp4"
    duration = timeline["duration_seconds"] - args.start
    if args.seconds is not None:
        duration = min(duration, args.seconds)
    if args.start < 0 or duration <= 0 or not source.is_file():
        parser.error("Select a positive interval in a finished production run")
    if args.mkv and (args.start != 0 or args.seconds is not None):
        parser.error("Use --mkv for a full run or --burn-in for a clip")

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    if args.from_srt:
        cues = list(read_srt(args.from_srt))
        if any(not 0 <= start < end <= duration + 0.001 for start, end, _ in cues):
            parser.error("The SRT timings must fit within the selected interval")
    else:
        workers = 1 if args.seconds is not None else 3
        model = load_model(workers)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = [pool.submit(transcribe_track, model, ffmpeg, path, offset, args.start, duration)
                     for path, offset in narration_tracks(folder, timeline) if offset < args.start + duration]
            raw_cues = sorted(cue for task in tasks for cue in task.result())
        cues = list(format_cues(raw_cues, duration))
    write_srt(output / "captions.srt", cues)
    intro_until = timeline.get("picture_fade_end_seconds", 0) - args.start
    write_styled_captions(output / "captions.ass", cues, intro_until=intro_until)
    print(f"Wrote {len(cues)} cues to {output}", flush=True)

    command = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-y"]
    if args.burn_in:
        subprocess.run(command + [
            "-ss", str(args.start), "-i", str(source), "-t", str(duration),
            "-map", "0:v:0", "-map", "0:a:0", "-vf", "ass=captions.ass",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", CAPTION_CRF, "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "caption-preview.mp4",
        ], cwd=output, check=True)
    elif args.mkv:
        subprocess.run(command + [
            "-i", str(source), "-i", "captions.ass", "-map", "0:v:0", "-map", "0:a:0", "-map", "1:s:0",
            "-c", "copy", "-metadata:s:s:0", "language=eng", "-disposition:s:0", "default",
            "captioned-video.mkv",
        ], cwd=output, check=True)


if __name__ == "__main__":
    main()
