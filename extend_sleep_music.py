"""Append a music-only ending to a completed collection."""
import argparse
from fractions import Fraction
from pathlib import Path
import shutil
import tempfile

import imageio_ffmpeg

from pipeline_music import MUSIC_TRACK

from collection_packaging import write_collection_copy
from pipeline_io import RUNS, identifier, read_json, run_command, write, write_json
from video_assembly.collection import FPS
from video_assembly.media import video_info

DEFAULT_HOURS = 8
TARGET_SECONDS = DEFAULT_HOURS * 60 * 60
TIMESCALE = 24000


def extend_video(source, output, source_seconds, target_seconds=TARGET_SECONDS, *,
                 music_offset=0, background=None, background_start=0):
    tail_seconds = target_seconds - source_seconds
    if tail_seconds <= 0:
        raise ValueError("The source video must be shorter than the target")
    info = video_info(source)
    if info["codec"] != "h264" or not info["audio_codec"]:
        raise ValueError("Expected an H.264 collection with audio")
    ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "warning", "-y"]
    log = output.with_suffix(".extension.log")
    partial = output.with_suffix(".partial.mp4")
    fade = min(3, tail_seconds / 4)
    picture_end = round(source_seconds * FPS) / FPS if background else source_seconds
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        work = Path(directory)
        story_video, still, tail_video = (work / name for name in ("story.mp4", "still.png", "hold.mp4"))
        run_command([*ffmpeg, "-i", source, "-map", "0:v:0", "-c:v", "copy",
                     "-video_track_timescale", TIMESCALE, story_video], log)
        if background:
            # Encode one cycle at the phase where narration ends, then repeat the
            # encoded cycle without re-encoding hours of identical motion.
            cycle = work / "cycle.mp4"
            loop_frames = round(video_info(background)["duration"] * FPS)
            frames_elapsed = round(source_seconds * FPS) - round(background_start * FPS)
            phase = (frames_elapsed % loop_frames) / FPS
            run_command([*ffmpeg, "-stream_loop", "-1", "-i", background,
                         "-vf", f"fps={FPS},setsar=1,format=yuv420p", "-ss", str(phase),
                         "-frames:v", loop_frames, "-c:v", "libx264", "-profile:v", "high",
                         "-preset", "veryfast", "-crf", "19", "-bf", "0",
                         "-g", loop_frames, "-video_track_timescale", TIMESCALE, cycle], log)
            run_command([*ffmpeg, "-stream_loop", "-1", "-i", cycle,
                         "-t", target_seconds - picture_end, "-c:v", "copy", "-video_track_timescale", TIMESCALE, tail_video], log)
        else:
            # Existing collections with artwork retain a low-frame-rate still.
            frame_count = max(1, int(tail_seconds / 8))
            tail_rate = Fraction(frame_count * TIMESCALE, round(tail_seconds * TIMESCALE))
            run_command([*ffmpeg, "-sseof", "-1", "-i", source, "-frames:v", "1", "-update", "1", still], log)
            run_command([*ffmpeg, "-loop", "1", "-framerate", str(tail_rate), "-i", still,
                         "-frames:v", frame_count, "-vf", "setsar=1,format=yuv420p",
                         "-c:v", "libx264", "-profile:v", "high", "-preset", "veryfast", "-crf", "19",
                         "-g", "8", "-bf", "0", "-video_track_timescale", TIMESCALE, tail_video], log)
        joined = work / "video.ffconcat"
        write(joined, f"ffconcat version 1.0\nfile 'story.mp4'\nduration {picture_end}\nfile 'hold.mp4'")
        audio = (
            f"[1:a]aresample=48000,aformat=channel_layouts=stereo,apad,"
            f"atrim=duration={source_seconds},asetpts=PTS-STARTPTS[story];"
            f"[2:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"atrim=start={music_offset}:duration={tail_seconds},asetpts=PTS-STARTPTS,volume=-12dB,"
            f"afade=d={fade},afade=t=out:st={tail_seconds - fade}:d={fade}[music];"
            "[story][music]concat=n=2:v=0:a=1[audio]"
        )
        run_command([*ffmpeg, "-f", "concat", "-safe", "0", "-i", joined, "-i", source,
                     "-stream_loop", "-1", "-i", MUSIC_TRACK, "-filter_complex", audio,
                     "-map", "0:v:0", "-map", "[audio]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                     "-t", target_seconds, "-movflags", "+faststart", partial], log)
    result = video_info(partial)
    if abs(result["duration"] - target_seconds) > .05 or not result["audio_codec"]:
        raise ValueError(f"Expected {target_seconds} seconds, found {result['duration']}")
    partial.replace(output)
    return result


def render_extension(folder, run):
    source = RUNS / run["source_run"]
    manifest = read_json(source / "final.json")
    source_seconds = manifest["duration_seconds"]
    target_seconds = run.get("target_seconds", TARGET_SECONDS)
    assembly = read_json(source / "assembly.json")
    source_music = assembly.get("music")
    music_offset = 0
    if source_music and Path(source_music).name == MUSIC_TRACK.name:
        music_offset = max(0, source_seconds - manifest.get("welcome_start_seconds", 2))
    video = extend_video(source / "final.mp4", folder / "final.mp4", source_seconds, target_seconds,
                         music_offset=music_offset, background=assembly.get("background_video"),
                         background_start=manifest["picture_fade_start_seconds"] if assembly.get("background_video") else 0)
    extended = {**manifest, "duration_seconds": video["duration"], "video": video,
                "sleep_music_start_seconds": source_seconds,
                "sleep_music_seconds": round(video["duration"] - source_seconds, 2),
                "source_run": run["source_run"], "music": MUSIC_TRACK.name,
                "chapters": [*manifest["chapters"], {"title": "Sleep music", "start_seconds": source_seconds}]}
    write_json(folder / "final.json", extended)
    for name in ("thumbnail.jpg", "packaging.json"):
        shutil.copyfile(source / name, folder / name)
    if (source / "branded-metadata.json").exists():
        shutil.copyfile(source / "branded-metadata.json", folder / "branded-metadata.json")
    stories = assembly["stories"]
    write_collection_copy(folder, stories, extended, franchise=assembly.get("franchise"))
    return extended


def prepare_extension(folder, source, target_seconds):
    folder.mkdir(exist_ok=False)
    try:
        write_json(folder / "run.json", {"kind": "sleep_extension", "source_run": source.name,
                                          "target_seconds": target_seconds})
        write_json(folder / "status.json", {"state": "queued"})
    except Exception:
        shutil.rmtree(folder)
        raise


def main():
    from video_pipeline import start

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=identifier)
    parser.add_argument("--hours", type=int, default=DEFAULT_HOURS, help="Total runtime in hours (default: %(default)s)")
    parser.add_argument("--background", action="store_true")
    args = parser.parse_args()
    if args.hours < 1:
        parser.error("--hours must be positive")
    target_seconds = args.hours * 60 * 60
    source = RUNS / args.collection
    try:
        if (read_json(source / "run.json")["kind"] != "collection"
                or read_json(source / "status.json")["state"] != "complete"):
            raise ValueError("Expected a completed collection")
        if read_json(source / "final.json")["duration_seconds"] >= target_seconds:
            raise ValueError(f"The collection is already at least {args.hours} hours long")
        folder = RUNS / f"{args.collection}-{args.hours}h"
        prepare_extension(folder, source, target_seconds)
        start(folder, args.background)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
