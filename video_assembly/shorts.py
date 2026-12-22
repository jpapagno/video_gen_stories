"""Cut sentence-bounded vertical Shorts from a finished collection."""

import argparse
import os
from pathlib import Path
from random import Random
import re
from shutil import copyfile
import wave
from zlib import crc32

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from . import shorts_copy, subtitles
from .media import video_info
from create_voice import create_voice, wav_seconds
from pipeline_io import ROOT, RUNS, read, read_json, run_command, write, write_json
from pipeline_music import MUSIC_TRACK
from story_creator.prepare import prepare_text
from video_packaging.branding import AFTER_DARK_LETTERING
from voice.narrate import finish_audio


COUNT = 10
WINDOW = 75
MIN_SECONDS = 24
MAX_SECONDS = 42
SIZE = (1080, 1920)
PORTRAIT_LOOP = ROOT / "assets/scenes/hogwarts/shorts-campfire-loop.mp4"
ABBREVIATION = re.compile(r"(?:\b(?:mr|mrs|ms|dr|prof|st)|\b[a-z])\.$", re.I)


def sentence_end(text):
    text = text.strip().rstrip("\"'”’)]")
    return text.endswith((".", "!", "?")) and not text.endswith("...") and not ABBREVIATION.search(text)


def tokens(text):
    return tuple(re.findall(r"\w+", text.casefold().replace("’", "'").replace("'", "")))


def script_boundaries(script):
    starts, ends = set(), set()
    sentence = []
    for word in script.split():
        sentence.extend(tokens(word))
        if sentence_end(word):
            starts.add(tuple(sentence[:4]))
            ends.add(tuple(sentence[-4:]))
            sentence.clear()
    return starts, ends


def excerpts(words, seconds, script=None):
    boundaries = []
    for index, (word, following) in enumerate(zip(words, words[1:])):
        if sentence_end(word.word) and following.start - word.end >= 0.18:
            boundaries.append((index, word.end, following.start))
    starts, ends = script if script is not None else (None, None)
    for first, _, spoken_start in boundaries:
        start = spoken_start - 0.12
        for last, spoken_end, next_start in boundaries:
            end = spoken_end + min(0.45, (next_start - spoken_end) * 0.8)
            if MIN_SECONDS <= end - start <= MAX_SECONDS and end <= seconds - 1:
                passage = "".join(word.word for word in words[first + 1:last + 1]).strip()
                phrase = tokens(passage)
                if starts is None or (phrase[:4] in starts and phrase[-4:] in ends):
                    yield start, end, passage


def story_windows(timeline, rng):
    starts = timeline.get("chapters", [])[1:]
    windows = []
    for index, (chapter, following) in enumerate(zip(starts, [*starts[1:], None])):
        if chapter["title"] == "Sleep music":
            break
        start = chapter["start_seconds"]
        end = (following["start_seconds"] if following else timeline["duration_seconds"])
        # Leave the story lead-in and inter-story transition out of the sample.
        offsets = list(range(8, int(end - start - 5 - MIN_SECONDS - 3), WINDOW))
        rng.shuffle(offsets)
        if offsets:
            windows.append(iter([
                (index, chapter["title"], start + offset, min(WINDOW, end - start - offset - 5))
                for offset in offsets
            ]))
    while windows:
        rng.shuffle(windows)
        remaining = []
        for window in windows:
            selected = next(window, None)
            if selected is not None:
                yield selected
                remaining.append(window)
        windows = remaining


def collection_seed(folder):
    return crc32(folder.name.encode("utf-8"))


def eligible(folder):
    path = folder / "final.json"
    if not path.is_file():
        return False
    timeline = read_json(path)
    return any(story_windows(timeline, Random(0)))


def episode_asset(folder, timeline, index, name):
    runs = timeline.get("episode_runs", [])
    if index >= len(runs):
        return None
    source = folder.parent / timeline["source_run"] if timeline.get("source_run") else folder
    paths = (source / runs[index] / name, folder.parent / runs[index] / name)
    return next((path for path in paths if path.is_file()), None)


def story_audio(folder, timeline, start, end):
    chapters = timeline["chapters"][1:]
    for index, chapter in enumerate(chapters):
        offset = start - chapter["start_seconds"]
        next_start = chapters[index + 1]["start_seconds"] if index + 1 < len(chapters) else float("inf")
        if 0 <= offset and end <= next_start:
            path = episode_asset(folder, timeline, index, "narration.wav")
            if path is not None and offset + end - start <= wav_seconds(path):
                return path, offset
            break
    return None


def select(model, ffmpeg, video, timeline, count, seed):
    rng = Random(seed)
    clips = []
    folder = video.parent
    scripts = {}
    for index, title, offset, seconds in story_windows(timeline, rng):
        if index not in scripts:
            transcript = episode_asset(folder, timeline, index, "narration.txt")
            scripts[index] = script_boundaries(read(transcript)) if transcript else None
        words = subtitles.recognize(model, ffmpeg, video, offset, seconds, prompt=title)
        choices = list(excerpts(words, seconds, scripts[index]))
        if choices:
            start, end, passage = rng.choice(choices)
            clips.append({"number": len(clips) + 1, "story": title, "passage": passage,
                          "start": round(offset + start, 6), "end": round(offset + end, 6)})
            print(f"Short {len(clips):02}/{count}: {title} ({offset + start:.1f}s)", flush=True)
            if len(clips) == count:
                break
    if len(clips) < count:
        raise ValueError(f"Found only {len(clips)} non-overlapping sentence-bounded excerpts for {count} Shorts")
    return clips


def prepare_intros(source, folder, clips):
    outputs = [folder / f"short-{clip['number']:02}.intro.wav" for clip in clips]
    if all(path.is_file() for path in outputs):
        return outputs
    transcript, batch = folder / "intro-script.txt", folder / "intro-batch.wav"
    write(transcript, "\n\n".join(prepare_text(f"{clip['hook']} {clip['invitation']}") for clip in clips))
    profile_file = source / "category/voice.json"
    if batch.is_file() and not batch.with_suffix(".json").is_file():
        batch.unlink()  # The worker stopped before writing the chunk index.
    create_voice(transcript, batch, profile_file=profile_file if profile_file.is_file() else None,
                 paragraph_pause=0.5, timeout=1800)
    settings = read_json(batch.with_suffix(".json"))
    recipe = settings["recipe"]
    if len(recipe["chunks"]) != len(clips):
        raise ValueError("Shorts voice batch did not return one chunk per intro")
    cache = Path(settings["chunk_cache"])
    for index, output in enumerate(outputs, 1):
        if output.is_file():
            continue
        raw, paced = cache / f"{index:04}.wav", cache / f"{index:04}-paced.wav"
        raw = paced if paced.is_file() else raw
        partial = output.with_suffix(".partial.wav")
        if "finish" in recipe["profile"]:
            with wave.open(str(raw), "rb") as track:
                rate = track.getframerate()
            finish_audio(raw, partial, recipe["profile"]["finish"], rate)
        else:
            copyfile(raw, partial)
        wav_seconds(partial)
        partial.replace(output)
    return outputs


def fit_hook(draw, content, font_path):
    for size in range(100, 59, -5):
        font = ImageFont.truetype(str(font_path), size)
        lines = [""]
        for word in content.split():
            candidate = f"{lines[-1]} {word}".strip()
            if lines[-1] and draw.textlength(candidate, font=font) > 780:
                lines.append(word)
            else:
                lines[-1] = candidate
        if len(lines) <= 3:
            return font, lines
    raise ValueError(f"Shorts hook is too long for the opening frame: {content}")


def lettering(path, content, *, opening=False, brand=None):
    font_folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    sans = ImageFont.truetype(str(font_folder / "segoeuib.ttf"), 38 if opening else 48)
    image = Image.new("RGBA", SIZE)
    draw = ImageDraw.Draw(image)
    x, y = 498, 924 if opening else 1160
    for line in range(y - 330, y + 330):
        alpha = int((1 - abs((line - y) / 330)) * (210 if opening else 178))
        draw.line((0, line, SIZE[0], line), fill=(12, 9, 15, alpha))
    if opening:
        serif, lines = fit_hook(draw, content, font_folder / "georgiab.ttf")
        if brand:
            draw.text((x, y - 250), brand, font=sans, anchor="mm", fill="#f5cd88")
        draw.multiline_text((x, y - 20), "\n".join(lines), font=serif, anchor="mm", align="center",
                            spacing=10, fill="#fff1d8", stroke_width=2, stroke_fill="#281916")
        draw.text((x, y + max(160, 52 * len(lines) + 30)), "PLAY THE FULL STORY TO FALL ASLEEP",
                  font=sans, anchor="mm", fill="#f5cd88", stroke_width=1, stroke_fill="#281916")
    else:
        draw.text((x, y), content, font=sans, anchor="mm", fill="#fff1d8",
                  stroke_width=2, stroke_fill="#281916")
    image.save(path)


def wordmark(folder):
    path = folder / "hogwarts-after-dark-wordmark.png"
    if not path.is_file():
        # The original transparent artwork places the thumbnail subtitle below row 327.
        with Image.open(AFTER_DARK_LETTERING) as source:
            artwork = source.crop((0, 0, source.width, 327))
        artwork = artwork.crop(artwork.getbbox())
        artwork.thumbnail((340, 180), Image.Resampling.LANCZOS)
        artwork.save(path)
    return path


def write_captions(model, ffmpeg, output, narration, clip, video, speech, join, excerpt):
    stem = output.with_suffix("")
    ass, srt = stem.with_suffix(".ass"), stem.with_suffix(".srt")
    if ass.is_file() and srt.is_file():
        return ass
    if srt.is_file():
        cues = list(subtitles.read_srt(srt))
    else:
        hook_script = f"{clip['hook']} {clip['invitation']}"
        opening = subtitles.transcribe_excerpt(model, ffmpeg, narration, 0, wav_seconds(narration), hook_script)
        if speech:
            story, offset = speech
            script = subtitles.reference_script(story)
        else:
            story, offset, script = video, clip["start"], clip["passage"]
        spoken = subtitles.transcribe_excerpt(model, ffmpeg, story, offset, excerpt, script)
        if not opening or not spoken:
            raise ValueError(f"Caption timing is missing for the intro or story in {output.name}")
        raw = [(start, min(end, join), text) for start, end, text in opening if start < join]
        raw.extend((start + join, end + join, text) for start, end, text in spoken)
        cues = list(subtitles.format_cues(raw, join + excerpt, width=32))
        subtitles.write_srt(srt, cues)
    subtitles.write_styled_captions(ass, cues, portrait=True)
    return ass


def render(model, ffmpeg, video, folder, clip, brand, narration, portrait, speech):
    output = folder / f"short-{clip['number']:02}.mp4"
    cover = output.with_suffix(".jpg")
    if all(output.with_suffix(suffix).is_file() for suffix in (".mp4", ".jpg", ".srt", ".ass")):
        return
    opening, closing = output.with_suffix(".opening.png"), folder / "closing.png"
    lettering(opening, clip["hook"], opening=True, brand=None if portrait else brand)
    lettering(closing, "FULL STORY ON OUR CHANNEL")
    intro = wav_seconds(narration) + 0.25
    overlap = 0 if speech else 0.10
    join = intro - overlap
    excerpt = clip["end"] - clip["start"]
    duration = join + excerpt
    captions = write_captions(model, ffmpeg, output, narration, clip, video, speech, join, excerpt)
    if portrait:
        scene_input = ["-stream_loop", -1, "-i", PORTRAIT_LOOP, "-i", wordmark(folder)]
        scene = "[5:v][6:v]overlay=x=72:y=100,setsar=1[vertical];"
    else:
        scene_input = []
        scene = ("[0:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
                 f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x101929,setsar=1,fps=24,"
                 f"tpad=start_mode=clone:start_duration={join:.6f}[vertical];")
    speech_input = []
    speech_stream = "0:a"
    if speech:
        speech_path, offset = speech
        speech_input = ["-ss", f"{offset:.6f}", "-i", speech_path]
        speech_stream = "7:a" if portrait else "5:a"
    stereo = "aresample=48000,aformat=channel_layouts=stereo"
    filters = (
        scene +
        f"[1:v]format=rgba,fade=t=out:st={join - 0.65:.6f}:d=0.65:alpha=1[hook_text];"
        "[vertical][hook_text]overlay[intro_picture];"
        f"[intro_picture][2:v]overlay=enable='gte(t,{duration - 3:.6f})',ass={captions.name}[short];"
        f"[3:a]{stereo},volume=-2dB,apad,atrim=duration={intro:.6f}[hook];"
        f"[{speech_stream}]{stereo},atrim=duration={excerpt:.6f},"
        f"afade=d=0.025,afade=t=out:st={excerpt - 0.12:.6f}:d=0.12[excerpt];"
    )
    if speech:
        # Story and hook voices share one uninterrupted bed from opening to close.
        filters += (
            "[hook][excerpt]concat=n=2:v=0:a=1[voices];"
            f"[4:a]{stereo},atrim=duration={duration:.6f},volume=-21dB,afade=d=0.12,"
            f"afade=t=out:st={duration - 0.5:.6f}:d=0.5[bed];"
            "[voices][bed]amix=inputs=2:duration=first:normalize=0[audio]"
        )
    else:
        # Older exports may only have a finished mix. Blend into its sentence lead-in.
        filters += (
            f"[4:a]{stereo},atrim=duration={intro:.6f},volume=-21dB,afade=d=0.12[bed];"
            "[hook][bed]amix=inputs=2:duration=first:normalize=0[opening];"
            f"[opening][excerpt]acrossfade=d={overlap:.2f}[audio]"
        )
    partial = output.with_suffix(".partial.mp4")
    log = folder / "render.log"
    if not output.is_file():
        run_command([ffmpeg, "-v", "error", "-y", "-filter_complex_threads", 2,
                     "-ss", clip["start"], "-i", video, "-loop", 1, "-framerate", 24, "-i", opening,
                     "-i", closing, "-i", narration, "-ss", 20, "-i", MUSIC_TRACK, *scene_input, *speech_input,
                     "-t", f"{duration:.6f}", "-filter_complex", filters, "-map", "[short]", "-map", "[audio]",
                     "-c:v", "libx264", "-threads", 5, "-preset", "veryfast", "-crf", 20,
                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                     "-movflags", "+faststart", partial], log, cwd=folder, timeout=180)
        info = video_info(partial)
        if info["size"] != SIZE or not info["audio_codec"] or abs(info["duration"] - duration) > 0.15:
            raise ValueError(f"Rendered Short did not validate: {partial}")
        partial.replace(output)
    partial_cover = cover.with_suffix(".partial.jpg")
    run_command([ffmpeg, "-v", "error", "-y", "-ss", 0.6, "-i", output,
                 "-frames:v", 1, "-q:v", 3, partial_cover], log, timeout=30)
    partial_cover.replace(cover)


def generate(folder, output, *, count=COUNT, seed=0):
    folder, output = folder.resolve(), output.resolve()
    video = folder / "final.mp4"
    stat = video.stat()
    request = {"version": 7, "source": str(video), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
               "count": count, "seed": seed}
    output.mkdir(parents=True, exist_ok=True)
    manifest = output / "manifest.json"
    timeline = read_json(folder / "final.json")
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    model = None
    if manifest.is_file():
        plan = read_json(manifest)
        if plan["request"] != request:
            raise ValueError(f"Existing Shorts plan differs from this request. Choose another output folder: {output}")
    else:
        hogwarts = timeline.get("background_video") == "campfire-loop.mp4"
        model = subtitles.load_model(1)
        clips = select(model, ffmpeg, video, timeline, count, seed)
        shorts_copy.assign(clips, seed)
        plan = {"request": request, "clips": clips, "portrait": hogwarts,
                "brand": "HOGWARTS AFTER DARK" if hogwarts else "SLEEPY STORY KEEPER"}
        write_json(manifest, plan)
    if plan["portrait"] and not PORTRAIT_LOOP.is_file():
        raise FileNotFoundError(f"Missing Shorts background: {PORTRAIT_LOOP}")
    intros = prepare_intros(folder, output, plan["clips"])
    for clip, narration in zip(plan["clips"], intros, strict=True):
        stem = output / f"short-{clip['number']:02}"
        if model is None and not stem.with_suffix(".srt").is_file():
            model = subtitles.load_model(1)
        speech = story_audio(folder, timeline, clip["start"], clip["end"])
        render(model, ffmpeg, video, output, clip, plan["brand"], narration, plan["portrait"], speech)
    return plan["clips"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("collection", type=Path, help="Collection name or path")
    parser.add_argument("--output", type=Path, help="Defaults to shorts-preview-with-captions inside the collection")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    folder = (args.collection if args.collection.is_dir() else RUNS / args.collection).resolve()
    output = (args.output or folder / "shorts-preview-with-captions").resolve()
    generate(folder, output, count=args.count, seed=args.seed)
    print(output)


if __name__ == "__main__":
    main()
