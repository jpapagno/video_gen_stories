"""Render and cache artwork, previews and the reusable channel banner."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

import imageio_ffmpeg
from PIL import Image

from create_voice import create_voice, wav_seconds
from pipeline_io import ROOT, RUNS, read, read_json, render_prompt, run_command, write, write_json
from story_creator.prepare import prepare_text
from video_packaging.branding import SLEEPING_CAST, artwork_prompt, banner, export_libraries, now, thumbnail
from video_packaging.thumbnail_bank import ThumbnailBank
from voice.narrate import chunks
from voice.speaker import sha256


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def cache_artwork(cache, provider, prompt, log, regenerate):
    cache.mkdir(parents=True, exist_ok=True)
    call = cache / "call.json"
    with closing(sqlite3.connect(cache / "lock.sqlite3", timeout=30)) as db, db:
        db.execute("BEGIN EXCLUSIVE")
        if not regenerate and call.is_file():
            record = read_json(call)
            source = cache / f"{record.get('sha256')}.png"
            if source.is_file() and record["sha256"] == sha256(source):
                return source, record
        with TemporaryDirectory(dir=cache) as temporary:
            work = Path(temporary)
            prompt_path, output = work / "prompt.txt", work / "artwork.png"
            write(prompt_path, prompt)
            command = [part.replace("{prompt}", str(prompt_path)).replace("{output}", str(output))
                       for part in provider["argv"]]
            for attempt in range(provider["attempts"]):
                output.unlink(missing_ok=True)
                try:
                    run_command(command, log, cwd=work, timeout=provider["timeout_seconds"])
                    validate_artwork(output)
                    record = {"provider": "command", "model": provider["model"], "settings": provider,
                              "timestamp": now(), "prompt": prompt, "attempts": attempt + 1,
                              "sha256": sha256(output), "cache_key": cache.name}
                    source = cache / f"{record['sha256']}.png"
                    if not source.exists():
                        output.replace(source)
                    write_json(call, record)
                    return source, record
                except (OSError, ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                    with log.open("a", encoding="utf-8") as stream:
                        stream.write(f"Attempt {attempt + 1}: {error}\n")
                    if attempt + 1 == provider["attempts"]:
                        raise


def acquire_artwork(folder, manifest, *, source=None, source_prompt=None, regenerate=False):
    target = folder / "thumbnail_artwork.png"
    cached = manifest["assets"].get(target.name)
    if not regenerate and source is None and cached and target.is_file() and sha256(target) == cached["sha256"]:
        return target
    provider = manifest["settings"]["artwork_provider"]
    if source is not None:
        prompt = read(source_prompt)
        record = {"provider": "import", "source": str(source), "source_sha256": sha256(source),
                  "prompt": prompt, "timestamp": now()}
    elif manifest["settings"].get("thumbnail_bank") and not regenerate:
        item = ThumbnailBank(RUNS / "thumbnail-bank").get(manifest["run_id"])
        source = Path(item["artwork"])
        prompt = read(Path(item["prompt"]))
        record = {"provider": "thumbnail-bank", "bank_id": item["id"], "seed": item["seed"],
                  "source_sha256": sha256(source), "prompt": prompt, "timestamp": now()}
    elif provider:
        prompt = manifest["prompts"]["thumbnail"]
        cache = RUNS / "artwork-cache" / digest([prompt, provider])
        source, record = cache_artwork(cache, provider, prompt, folder / "artwork.log", regenerate)
    else:
        raise ValueError("Artwork required. Supply --artwork with --artwork-prompt, or configure --artwork-provider.")
    validate_artwork(source)
    temp = folder / "thumbnail_artwork.partial.png"
    try:
        with Image.open(source) as image:
            if image.format == "PNG":
                shutil.copyfile(source, temp)
            else:
                image.save(temp, format="PNG")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    write(folder / "thumbnail_prompt.txt", prompt)
    manifest["artwork_provenance"] = record
    record_assets(folder, manifest, (target.name, "thumbnail_prompt.txt"))
    return target


def validate_artwork(path):
    with Image.open(path) as image:
        if min(image.size) < 512 or image.width <= image.height:
            raise ValueError("Thumbnail artwork must be a landscape image at least 512 pixels high")
        image.verify()


def record_assets(folder, manifest, names):
    for name in names:
        path = folder / name
        sha = sha256(path)
        last = manifest["assets"].get(name)
        if not last or last["sha256"] != sha:
            manifest["assets"][name] = {"path": name, "sha256": sha, "recorded_at": now()}


def finish_thumbnail(folder, manifest, **kwargs):
    source = acquire_artwork(folder, manifest, **kwargs)
    output = folder / "thumbnail_preview.png"
    brand, choice, franchise = (manifest[key] for key in ("brand", "selection", "franchise"))
    overlay = thumbnail(source, output, brand, choice["hook"], franchise["franchise"],
                        inset=manifest["settings"]["inset_artwork"],
                        style=manifest["settings"].get("thumbnail_style", SLEEPING_CAST))
    with Image.open(output) as image:
        expected = tuple(brand["thumbnail"]["size"])
        if image.size != expected or any(image.info.get(key) != value for key, value in overlay.items()):
            raise ValueError("Thumbnail size or overlay payload did not match the configured design")
    manifest["validation"]["thumbnail"] = {
        "dimensions": list(expected), "overlay": overlay, "visual_review": "pending",
    }
    record_assets(folder, manifest, (output.name,))
    return output


SENTENCE_END = re.compile(r"""(?<=[.!?])["”’]?\s+""")


def opening_sample(body, words_per_minute):
    """Keep the original opening verbatim, stopping at a sentence boundary."""
    target = 25 * words_per_minute / 60
    spans = [body[:match.start()].strip() for match in SENTENCE_END.finditer(body[:1200])]
    candidates = [part for part in spans if len(part.split()) >= 25]
    if not candidates:
        raise ValueError("Could not find a short sentence-bounded story opening")
    return min(candidates, key=lambda part: abs(len(part.split()) - target))


def confirm_cast(story, franchise):
    for character in franchise["characters"]:
        first = character.split()[0]
        if not re.search(rf"\b{re.escape(first)}\b", story, flags=re.IGNORECASE):
            raise ValueError(f"Story is missing required character {character}")


def ffmpeg(output, args, log):
    temporary = output.with_suffix(".partial" + output.suffix)
    try:
        run_command([imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-y",
                     *args, temporary], log, timeout=180)
        if not temporary.stat().st_size:
            raise ValueError(f"FFmpeg produced an empty file: {output}")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def render_banner(folder, brand):
    source = ROOT / brand["banner"]["artwork"]
    banner(folder / "channel_banner.png", brand, source)
    write(folder / "channel_banner_prompt.txt", render_prompt("branded-banner"))
    write_json(folder / "channel_banner_overlay.json", {"brand": brand, "artwork_sha256": sha256(source)})
    return ("channel_banner.png", "channel_banner_prompt.txt", "channel_banner_overlay.json")


def prepare_preview(folder, manifest):
    episode = Path(manifest["settings"]["story"])
    title, _, body = read(episode).partition("\n")
    confirm_cast(body, manifest["franchise"])
    voice = folder / "voice-profile.json"
    intro = manifest["selection"]["intro"]
    story = opening_sample(body.strip(), manifest["settings"]["words_per_minute"])
    prepared = folder / "intro-preview-prepared.txt"
    write(folder / "intro_preview.txt", f"{intro}\n\n{story}")
    write(prepared, prepare_text(f"{intro}\n\n{story}"))
    write(folder / "title.txt", manifest["selection"]["title"])
    if not (folder / "channel_banner.png").exists():
        render_banner(folder, manifest["brand"])
    export_libraries(folder, manifest["library"])
    manifest["validation"]["story"] = {"title": title, "cast_name_mentions": True,
                                       "story_opening_words": len(story.split()),
                                       "story_sha256": sha256(episode)}
    record_assets(folder, manifest, ("intro_preview.txt", prepared.name, voice.name, "title.txt", episode.name,
                  "channel_banner.png", "channel_banner_prompt.txt", "channel_banner_overlay.json",
                  "all_intros.md", "metadata_library.md"))


def preview_audio(folder, manifest, *, cpu=False):
    prepared = folder / "intro-preview-prepared.txt"
    wav = folder / "intro_preview.wav"
    mp3 = folder / "intro_preview.mp3"
    cached = manifest["assets"].get(mp3.name)
    if cached and mp3.is_file() and cached["sha256"] == sha256(mp3):
        return
    recipe_path = folder / "intro_preview.json"
    seconds = create_voice(prepared, wav, profile_file=folder / "voice-profile.json", paragraph_pause=1.25,
                           timeout=1200, inference_device="cpu" if cpu else "cuda")
    recipe = read_json(recipe_path)
    manifest["model_calls"].append({"stage": "narration", "provider": "local Qwen",
                                    "timestamp": now(), "settings": recipe})
    manifest["validation"]["audio"] = measure_preview_audio(folder, recipe, seconds)
    ffmpeg(mp3, ["-i", wav, "-codec:a", "libmp3lame", "-q:a", "2"], folder / "preview-encode.log")
    record_assets(folder, manifest, (wav.name, mp3.name, recipe_path.name, "voice.log"))


def measure_preview_audio(folder, recipe, seconds):
    """Estimate finished section times from generated chunks and the production tempo."""
    profile = recipe["recipe"]["profile"]
    intro = read(folder / "intro-preview-prepared.txt").split("\n\n", 1)[0]
    intro_count = len(chunks(intro, profile.get("chunk_words", 90)))
    files = sorted(Path(recipe["chunk_cache"]).glob("[0-9][0-9][0-9][0-9].wav"))
    raw = [wav_seconds(path) for path in files]
    tempo = profile.get("finish", {}).get("tempo", 1)
    intro_seconds = (sum(raw[:intro_count]) + .6 * (intro_count - 1)) / tempo
    opening_seconds = seconds - intro_seconds - 1.25 / tempo
    return {"seconds": round(seconds, 2), "sample_rate": 24000,
            "estimated_intro_seconds": round(intro_seconds, 2),
            "estimated_story_opening_seconds": round(opening_seconds, 2)}


def preview_video(folder, manifest):
    output = folder / "fireplace_preview.mp4"
    cached = manifest["assets"].get(output.name)
    if cached and output.is_file() and cached["sha256"] == sha256(output):
        return
    background = manifest["settings"]["background"]
    ffmpeg(output, ["-stream_loop", "-1", "-i", background, "-i", folder / "intro_preview.mp3",
                    "-map", "0:v:0", "-map", "1:a:0", "-vf", "scale=854:480",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-c:a", "aac", "-shortest", "-movflags", "+faststart"], folder / "preview-encode.log")
    record_assets(folder, manifest, (output.name,))
