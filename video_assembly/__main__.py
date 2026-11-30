import argparse
import hashlib
import json
import math
import subprocess
import time
import wave
from pathlib import Path

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parents[1]


def intro_settings(config):
    defaults = json.loads((Path(__file__).parent / "defaults.json").read_text(encoding="utf-8"))
    selected = {**defaults, **config}
    if not selected.get("intro"):
        return {"file": None, "seconds": 0, "lead": 0, "pause": 0, "story_start_seconds": 0}
    path = ROOT / selected["intro"]
    if not path.exists():
        raise FileNotFoundError(f"Generate the standard intro first: {path}; see video_assembly/README.md")
    with wave.open(str(path), "rb") as audio:
        seconds = audio.getnframes() / audio.getframerate()
    lead, pause = float(selected["intro_lead_seconds"]), float(selected["intro_pause_seconds"])
    if seconds <= 0 or min(lead, pause) < 0:
        raise ValueError("Intro must be nonempty and pauses nonnegative")
    return {"file": str(path), "seconds": seconds, "lead": lead, "pause": pause,
            "story_start_seconds": seconds + lead + pause}


def video_info(path):
    reader = imageio_ffmpeg.read_frames(str(path), pix_fmt="rgb24")
    try:
        info = next(reader)
        return {k: info.get(k) for k in ("size", "fps", "duration", "codec", "audio_codec")}
    finally:
        reader.close()


def plan(config):
    video, audio, output = (ROOT / config[k] for k in ("video", "audio", "output"))
    if video.resolve() == output.resolve() or audio.resolve() == output.resolve():
        raise ValueError("Output cannot replace an input")
    with wave.open(str(audio), "rb") as source:
        duration = source.getnframes() / source.getframerate()
    info = video_info(video)
    if duration <= 0 or not info["duration"] or info["duration"] <= 0:
        raise ValueError("Both sources must have a positive duration")
    return video, audio, output, duration, info


def main():
    parser = argparse.ArgumentParser(description="Loop an animated scene under finished WAV narration")
    parser.add_argument("preset", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    config = json.loads(args.preset.read_text(encoding="utf-8"))
    video, audio, output, duration, source_info = plan(config)
    intro = intro_settings(config)
    core_intro = ROOT / config["core_intro"] if config.get("core_intro") else None
    core_info = video_info(core_intro) if core_intro else None
    if core_intro and core_intro.resolve() == output.resolve():
        raise ValueError("Output cannot replace the core intro")
    core_seconds = core_info["duration"] if core_info else 0
    if core_info and not (core_seconds > 0 and core_info["audio_codec"]):
        raise ValueError("Core intro must contain video and audio with a positive duration")
    body_duration = duration
    spoken_seconds = duration + intro["story_start_seconds"]
    duration = spoken_seconds + core_seconds
    music = ROOT / config["music"] if config.get("music") else None
    music_gain = float(config.get("music_gain_db", -21))
    if music and (not music.is_file() or music.resolve() == output.resolve()):
        raise ValueError(f"Expected a separate background music file: {music}")
    if music and (not math.isfinite(music_gain) or music_gain > 0):
        raise ValueError("Background music gain must be finite and at most 0 dB")
    from .chapters import load_audio_chapters, export_chapters
    chapter_data = load_audio_chapters(audio, ROOT / config["audio_chapters"] if config.get("audio_chapters") else None)
    print(json.dumps({"output": str(output), "narration_minutes": round(duration / 60, 2),
                      "video_loop_seconds": source_info["duration"], "video_stream_copy": not core_intro,
                      "core_intro_seconds": core_seconds,
                      "intro": intro, "music": str(music) if music else None}, indent=2), flush=True)
    if args.plan_only:
        return
    if output.exists():
        raise FileExistsError(f"Preserving existing {output}; choose a new output")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".partial.mp4")
    start = time.monotonic()
    # Explicit maps discard any accidental audio in the animation. Do not loop
    # narration, burn captions or pad the episode's runtime.
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "warning", "-y",
               "-stream_loop", "-1", "-i", str(video), "-i", str(audio)]
    filters = []
    audio_map = "1:a:0"
    if intro["file"]:
        command += ["-i", intro["file"]]
        filters += [
                    f"[2:a]afade=t=in:d=0.03,afade=t=out:st={max(0, intro['seconds']-.03)}:d=0.03,"
                    f"adelay={round(intro['lead']*1000)}:all=1,apad=pad_dur={intro['pause']}[intro];"
                    "[intro][1:a]concat=n=2:v=0:a=1[spoken]"]
        audio_map = "[spoken]"
    next_input = 3 if intro["file"] else 2
    if music:
        command += ["-stream_loop", "-1", "-i", str(music)]
        fade = min(2, spoken_seconds / 4)
        spoken = audio_map if intro["file"] else f"[{audio_map}]"
        filters += [
            f"[{next_input}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"atrim=duration={spoken_seconds},asetpts=PTS-STARTPTS,volume={music_gain}dB,"
            f"afade=t=in:d={fade},afade=t=out:st={spoken_seconds - fade}:d={fade}[bed]",
            f"{spoken}aresample=48000,aformat=channel_layouts=stereo[speech]",
            "[speech][bed]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.99:level=0:latency=1[mixed]",
        ]
        audio_map = "[mixed]"
        next_input += 1
    video_map = "0:v:0"
    video_codec = ["-c:v", "copy"]
    if core_intro:
        core_index = next_input
        command += ["-i", str(core_intro)]
        width, height = source_info["size"]
        fps = source_info["fps"]
        spoken = audio_map if intro["file"] or music else f"[{audio_map}]"
        filters += [
            f"[{core_index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease:"
            f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
            f"fps={fps},setsar=1,format=yuv420p,tpad=stop_mode=clone:stop_duration={core_seconds},"
            f"trim=duration={core_seconds},setpts=PTS-STARTPTS[opening_video]",
            f"[0:v]fps={fps},setsar=1,format=yuv420p,trim=duration={duration - core_seconds},"
            "setpts=PTS-STARTPTS[scene]",
            f"[{core_index}:a]aresample=48000,aformat=channel_layouts=stereo,"
            f"apad,atrim=duration={core_seconds},asetpts=PTS-STARTPTS[opening_audio]",
            f"{spoken}aresample=48000,aformat=channel_layouts=stereo[episode_audio]",
            "[opening_video][scene]concat=n=2:v=1:a=0[video]",
            "[opening_audio][episode_audio]concat=n=2:v=0:a=1[audio]",
        ]
        video_map, audio_map = "[video]", "[audio]"
        video_codec = ["-c:v", "libx264", "-preset", "fast", "-crf", "18"]
    if filters:
        command += ["-filter_complex", ";".join(filters)]
    command += ["-map", video_map, "-map", audio_map, *video_codec,
               "-c:a", "aac", "-b:a", "192k", "-t", str(duration),
               "-movflags", "+faststart", str(temporary)]
    with output.with_suffix(".assembly.log").open("w", encoding="utf-8") as log:
        subprocess.run(command, stderr=log, check=True)
    info = video_info(temporary)
    if abs(info["duration"] - duration) > .25 or not info["audio_codec"]:
        raise ValueError("Output duration/audio verification failed; partial file retained")
    temporary.replace(output)
    manifest = {"status": "complete", "preset": config, "output": str(output),
                "duration_seconds": info["duration"], "narration_duration_seconds": duration,
                "body_narration_seconds": body_duration, "intro": intro,
                "video": info, "elapsed_seconds": round(time.monotonic() - start, 2),
                "sources": {"audio_sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                            "video_sha256": hashlib.sha256(video.read_bytes()).hexdigest()},
                "features": {"spoken_narration": True, "looped_scene": True,
                             "music": bool(music), "rain_sound_effects": False, "burned_captions": False,
                             "settling_intro": bool(intro["file"])}}
    if intro["file"]:
        manifest["sources"]["intro_sha256"] = hashlib.sha256(Path(intro["file"]).read_bytes()).hexdigest()
    if music:
        from .chapters import file_hash
        manifest["sources"]["music_sha256"] = file_hash(music)
        manifest["music"] = {"file": str(music), "gain_db": music_gain}
    description = ROOT / config["description"] if config.get("description") else output.parent / "description.txt"
    if core_intro:
        manifest["core_intro"] = {"file": str(core_intro), "seconds": core_seconds}
        manifest["sources"]["core_intro_sha256"] = hashlib.sha256(core_intro.read_bytes()).hexdigest()
    chapter_intro = {**intro, "story_start_seconds": core_seconds + intro["story_start_seconds"]}
    chapters = export_chapters(output, chapter_data, chapter_intro, description)
    if chapters:
        manifest["chapters"] = chapters
        manifest["description"] = str(description)
    output.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Saved {output}", flush=True)


if __name__ == "__main__":
    main()
