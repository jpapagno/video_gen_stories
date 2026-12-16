"""Render an ordered collection from one welcome and individual story assets."""
import argparse
import json
import math
from pathlib import Path
from random import Random
import subprocess
import wave

import imageio_ffmpeg

from pipeline_io import write_json
from .media import video_info

FPS = 24
SIZE = "1920:1080"
OPENING_HOLD = 10
PICTURE_FADE = 1
WELCOME_START = 2
WELCOME_FADE = 1
WELCOME_TAIL = 2
GAP = 5
STEREO = "aresample=48000,aformat=channel_layouts=stereo"
VIDEO_ENCODING = ["-c:v", "libx264", "-threads", "6", "-preset", "veryfast", "-crf", "19"]
AUDIO_ENCODING = ["-c:a", "aac", "-b:a", "192k"]


def seconds(path):
    with wave.open(str(path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def encode_checkpoint(path, command, *, log):
    if path.is_file():
        return
    partial = path.with_suffix(f".partial{path.suffix}")
    subprocess.run([*command, str(partial)], stdout=log, stderr=log, check=True, timeout=21600)
    partial.replace(path)


def render_resumable(folder, partial, base, command, core, background, core_filter, scale,
                     picture_fade_at, audio_filters, total, *, log):
    """Encode the welcome and one campfire cycle, then reuse the encoded loop."""
    work = folder / "assembly-checkpoints"
    work.mkdir(exist_ok=True)
    cycle_frames = round(video_info(background)["duration"] * FPS)
    cycle_seconds = cycle_frames / FPS
    if cycle_seconds < PICTURE_FADE:
        raise ValueError("The background loop is shorter than the intro transition")
    picture_frames = round(picture_fade_at * FPS)
    cycle_filter = f"{scale},fps={FPS},trim=end_frame={cycle_frames},settb=1/{FPS},setpts=N"
    head = work / "intro.mp4"
    loop = work / "loop.mp4"
    audio = work / "mix.m4a"
    head_graph = ";".join((core_filter, f"[1:v]{cycle_filter}[background]",
                           f"[core][background]xfade=duration={PICTURE_FADE}:offset={picture_fade_at},"
                           "format=yuv420p[video]"))
    encode_checkpoint(head, [*base, "-i", core, "-i", background, "-filter_complex", head_graph,
                             "-map", "[video]", "-an", *VIDEO_ENCODING, "-frames:v",
                             str(picture_frames + cycle_frames)], log=log)
    encode_checkpoint(loop, [*base, "-i", background, "-vf", cycle_filter, "-an", *VIDEO_ENCODING,
                             "-frames:v", str(cycle_frames)], log=log)
    encode_checkpoint(audio, [*command, "-filter_complex", ";".join(audio_filters), "-map", "[audio]",
                              *AUDIO_ENCODING, "-t", str(total)], log=log)
    repeats = max(0, math.ceil((total - picture_fade_at - cycle_seconds) / cycle_seconds))
    playlist = work / "video.ffconcat"
    playlist.write_text("ffconcat version 1.0\nfile intro.mp4\n" + "file loop.mp4\n" * repeats,
                        encoding="ascii")
    subprocess.run([*base, "-f", "concat", "-safe", "1", "-i", str(playlist), "-i", str(audio),
                    "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-t", str(total),
                    "-movflags", "+faststart", str(partial)], stdout=log, stderr=log,
                   check=True, timeout=21600)


def render(config, folder, *, preview=False, log=None):
    core, welcome, music = (config[key] for key in ("core_intro", "welcome", "music"))
    stories = config["stories"][:1] if preview else config["stories"]
    background = config.get("background_video")
    output = folder / ("preview.mp4" if preview else "final.mp4")
    partial = output.with_suffix(".partial.mp4")
    source_seconds = round(video_info(core)["duration"] * FPS) / FPS
    opening_seconds = max(source_seconds, OPENING_HOLD + PICTURE_FADE)
    picture_fade_at = opening_seconds - PICTURE_FADE
    core_audio_end = WELCOME_START + WELCOME_FADE
    welcome_seconds = seconds(welcome)
    if source_seconds < core_audio_end or welcome_seconds <= WELCOME_FADE:
        raise ValueError("The core intro and welcome must both support the opening fade")
    durations = [seconds(story["audio"]) for story in stories]
    if not durations or min(durations) <= 0:
        raise ValueError("A collection needs nonempty story narration")

    base = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-loglevel", "warning",
            "-y", "-filter_complex_threads", "2"]
    command = [*base, "-i", core, "-i", welcome, "-stream_loop", "-1", "-i", music]
    if background:
        command += ["-stream_loop", "-1", "-i", background]
    for story in stories:
        if not background:
            command += ["-framerate", str(FPS), "-i", story["art"]]
        command += ["-i", story["audio"]]

    welcome_end = WELCOME_START + welcome_seconds
    start = max(opening_seconds, welcome_end + WELCOME_TAIL)
    chapters = [{"title": "Welcome & settling in", "start_seconds": 0}]
    video = []
    scale = f"scale={SIZE}:force_original_aspect_ratio=increase,crop={SIZE},setsar=1,format=yuv420p"
    core_rate = f"fps={FPS}"
    if opening_seconds > source_seconds:
        stretch = opening_seconds / source_seconds
        core_rate = f"setpts={stretch}*(PTS-STARTPTS),framerate=fps={FPS}:interp_start=0:interp_end=255"
    core_filter = (f"[0:v]{scale},{core_rate},tpad=stop_mode=clone:stop_duration={PICTURE_FADE},"
                   f"trim=end_frame={round(opening_seconds * FPS)},settb=1/{FPS},setpts=N[core]")
    video_filters = [core_filter]
    audio_filters = [
        f"[0:a]{STEREO},apad,atrim=duration={core_audio_end},asetpts=PTS-STARTPTS[core_audio]",
        f"[1:a]{STEREO},asetpts=PTS-STARTPTS[welcome]",
        f"[core_audio][welcome]acrossfade=d={WELCOME_FADE}:c2=squ,apad=whole_dur={start}[first_audio]",
    ]
    audio = ["[first_audio]"]
    for index, (story, duration) in enumerate(zip(stories, durations)):
        chapters.append({"title": story["title"], "start_seconds": start})
        gap = GAP if index + 1 < len(stories) else 0
        end = start + duration + gap
        if background:
            audio_input = 4 + index
        else:
            image_at = 0 if index == 0 else start
            frames = round(end * FPS) - round(image_at * FPS)
            if index == 0:
                frames -= round(picture_fade_at * FPS)
            image_input = 3 + index * 2
            audio_input = image_input + 1
            video_filters.append(
                f"[{image_input}:v]{scale},fps={FPS},tpad=stop_mode=clone:stop={frames - 1},"
                f"trim=end_frame={frames},setpts=PTS-STARTPTS[still{index}]"
            )
            video.append(f"[still{index}]")
        audio_filters.append(
            f"[{audio_input}:a]{STEREO},asetpts=PTS-STARTPTS"
            f"{f',apad=pad_dur={gap}' if gap else ''}[story{index}]"
        )
        audio.append(f"[story{index}]")
        start = end

    total = start
    sleep_music = {}
    if not preview and "sleep_music_seed" in config:
        if not background:
            raise ValueError("A randomized sleep music ending needs a looping background")
        minimum, maximum = config["sleep_music_range_minutes"]
        earliest = math.ceil(start / 60) + minimum
        latest = math.floor(start / 60) + maximum
        total = Random(config["sleep_music_seed"]).randint(earliest, latest) * 60
        chapters.append({"title": "Sleep music", "start_seconds": start})
        sleep_music = {"sleep_music_start_seconds": start, "sleep_music_seconds": total - start,
                       "target_duration_seconds": total}
    if background:
        frames = round(total * FPS) - round(picture_fade_at * FPS)
        video_filters.extend([
            f"[3:v]{scale},fps={FPS},trim=end_frame={frames},settb=1/{FPS},setpts=N[background]",
            f"[core][background]xfade=duration={PICTURE_FADE}:offset={picture_fade_at},format=yuv420p[video]",
        ])
    else:
        video_filters.append(f"[core][still0]xfade=duration={PICTURE_FADE}:offset={picture_fade_at},"
                             "format=yuv420p[first_video]")
        video[0] = "[first_video]"
        video_filters.append(f"{''.join(video)}concat=n={len(stories)}:v=1:a=0[video]")

    music_seconds = total - WELCOME_START
    audio_filters.extend([
        f"{''.join(audio)}concat=n={len(audio)}:v=0:a=1[spoken]",
        f"[2:a]{STEREO},atrim=duration={music_seconds},asetpts=PTS-STARTPTS,"
        f"volume=-21dB,afade=d=2,afade=t=out:st={max(0, music_seconds - 2)}:d=2,"
        f"adelay={round(WELCOME_START * 1000)}:all=1[bed]",
        f"[spoken][bed]amix=inputs=2:duration={'longest' if sleep_music else 'first'}:normalize=0,"
        "alimiter=limit=0.99:level=0:latency=1[audio]",
    ])
    render_seconds = min(total, chapters[1]["start_seconds"] + 30) if preview else total
    if config.get("resumable") and background and not preview:
        render_resumable(folder, partial, base, command, core, background, core_filter, scale,
                         picture_fade_at, audio_filters, render_seconds, log=log)
    else:
        command += ["-filter_complex", ";".join([*video_filters, *audio_filters]), "-map", "[video]",
                    "-map", "[audio]", *VIDEO_ENCODING, *AUDIO_ENCODING, "-t", str(render_seconds),
                    "-movflags", "+faststart", str(partial)]
        subprocess.run(command, check=True)
    info = video_info(partial)
    if abs(info["duration"] - render_seconds) > .25 or not info["audio_codec"]:
        raise ValueError("Collection duration or audio verification failed")
    partial.replace(output)

    write_json(output.with_suffix(".json"), {
        "duration_seconds": info["duration"], "gap_seconds": GAP, "welcome_start_seconds": WELCOME_START,
        "welcome_fade_seconds": WELCOME_FADE, "picture_fade_start_seconds": picture_fade_at,
        "picture_fade_end_seconds": opening_seconds,
        "welcome_end_seconds": welcome_end, "welcome_tail_seconds": chapters[1]["start_seconds"] - welcome_end,
        **sleep_music,
        **({"background_video": Path(background).name} if background else {}),
        "video": info, "music": Path(music).name, "chapters": chapters, "episode_runs": [story["run_id"] for story in stories],
    })
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preset", type=Path)
    preset = parser.parse_args().preset
    print(render(json.loads(preset.read_text(encoding="utf-8")), preset.parent))


if __name__ == "__main__":
    main()
