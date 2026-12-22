"""Generate and publish a complete Sleepy Story Keeper video from a terminal."""
import argparse
from array import array
from contextlib import closing, contextmanager, ExitStack, nullcontext
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
from threading import Event, Thread
import time
from types import SimpleNamespace
from uuid import uuid4
import wave

import imageio_ffmpeg
from PIL import Image, ImageStat

from collection_packaging import welcome_script, write_collection_copy
from create_voice import create_voice
from pipeline_io import ROOT, RUNS, read, read_json, run_command, write, write_json
from pipeline_music import MUSIC_TRACK
import production_handoff as handoff
from production_model import inference, model_files
from production_story import story
from production_titles import choose_title
from story_creator.prepare import prepare_text
from video_assembly import shorts, subtitles
from video_assembly.collection import GAP, OPENING_HOLD, PICTURE_FADE, WELCOME_START, WELCOME_TAIL, render
from video_assembly.media import video_info
from video_packaging import branding, krea, production_thumbnail
from video_pipeline import save_thumbnail, snapshot
from voice.speaker import DEFAULT_STORY_PROFILE, load_profile, sha256
from voice.status import inspect as inspect_narration
import upload_youtube as youtube


CONFIG = ROOT / "config/production.json"
PREFIX = "production-"
CORE = ROOT / "assets/core-intro.mp4"
BRAND = branding.CONFIG / "brand.json"
SUBSCRIBE = "If you enjoy these quiet evenings, subscribe for more sleep stories."
TAGS = ["sleep stories", "bedtime stories for adults", "Hogwarts After Dark", "soft voice", "sleepy story keeper"]
HANDOFF_POLL_SECONDS = 45


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def elapsed_text(seconds):
    minutes, seconds = divmod(round(seconds), 60)
    return f"{minutes}m {seconds:02d}s"


def status(folder, report, stage, state, **details):
    report["stages"].setdefault(stage, {}).update(state=state, updated_at=utc_now(), **details)
    write_json(folder / "manifest.json", report)
    elapsed = details.get("elapsed_seconds")
    timing = f" in {elapsed_text(elapsed)}" if elapsed is not None else ""
    print(f"{folder.name} {stage}: {state}{timing}", flush=True)


@contextmanager
def stage(folder, report, name):
    started = time.monotonic()
    status(folder, report, name, "running", error=None, elapsed_seconds=None)
    try:
        yield
    except KeyboardInterrupt:
        status(folder, report, name, "paused", elapsed_seconds=round(time.monotonic() - started, 2))
        raise
    except Exception as error:
        status(folder, report, name, "failed", error=str(error) or type(error).__name__,
               elapsed_seconds=round(time.monotonic() - started, 2))
        raise
    else:
        status(folder, report, name, "completed", elapsed_seconds=round(time.monotonic() - started, 2))


def media_dependencies(config):
    voice_python = Path(os.getenv("VIDEO_VOICE_PYTHON", ROOT / ".venv-qwen/Scripts/python.exe"))
    category = ROOT / config["category"]
    category_settings = read_json(category)
    profile_name = category_settings.get("voice", DEFAULT_STORY_PROFILE)
    profile_file = category.parent / profile_name
    profile = read_json(profile_file) if profile_file.is_file() else load_profile(profile_name)
    voice_model = ROOT / profile["model"]
    references = []
    if profile["engine"] == "voice_clone":
        references.append(ROOT / profile["reference_audio"])
    for path in (CORE, MUSIC_TRACK, ROOT / config["background"],
                 voice_python, voice_model / "config.json", voice_model / "model.safetensors",
                 *references,
                 Path(imageio_ffmpeg.get_ffmpeg_exe())):
        if not path.is_file():
            raise FileNotFoundError(f"Required local dependency is missing: {path}")
    subtitles.check_dependencies(imageio_ffmpeg.get_ffmpeg_exe())
    required_disk = max(2, 24 * config["duration_minutes"] / 240) * 2**30
    if shutil.disk_usage(RUNS).free < required_disk:
        raise RuntimeError(f"Need {math.ceil(required_disk / 2**30)} GiB free for production artifacts")


def preflight(config):
    executable, weights = model_files(config)
    media_dependencies(config)
    for path in (BRAND, branding.AFTER_DARK_LETTERING, production_thumbnail.SCENES):
        if not path.is_file():
            raise FileNotFoundError(f"Required local dependency is missing: {path}")
    krea.installation()
    gpu = subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.free",
                                   "--format=csv,noheader,nounits"], text=True, timeout=15).strip()
    required_mib = math.ceil(weights.stat().st_size / 2**20) + 1024
    if max(int(row.rsplit(",", 1)[1]) for row in gpu.splitlines()) < required_mib:
        raise RuntimeError(f"Available VRAM is below the {required_mib} MiB preflight requirement: {gpu}")
    return {"gpu": gpu, "runtime": executable.name, "weights": weights.name,
            "generation": "Local Vulkan llama.cpp, Qwen TTS, Krea 2 Turbo through offline ComfyUI, faster-whisper subtitles",
            "external_services": ["YouTube Data API and Google OAuth"], "codex_calls": 0,
            "cloud_llm_requests": 0}


def oauth(*, interactive=False):
    return youtube.connect(ROOT / ".youtube/client.json",
                           Path(os.getenv("VIDEO_YOUTUBE_TOKEN", ROOT / ".youtube/token.json")),
                           interactive=interactive, channel_id=youtube.CHANNEL)


def check_channel():
    with oauth() as session:
        youtube.check_channel(session, youtube.CHANNEL)


def check_youtube_publication(receipt=None):
    saved = read_json(receipt) if receipt is not None and receipt.is_file() else {}
    with oauth(interactive=True) as session:
        youtube.check_channel(session, youtube.CHANNEL)
        if saved.get("video_id"):
            return "Expected channel verified; will verify the saved video"
        if saved.get("session"):
            return "Expected channel verified; will resume the saved upload session"
    return "Expected channel verified"


@contextmanager
def narration_progress(audio, log, started):
    finished = Event()

    def watch():
        last_count = None
        while not finished.wait(30):
            try:
                progress = inspect_narration(audio, active=True)
            except (OSError, ValueError):
                continue
            count = progress["completed_chunks"]
            total = progress["total_chunks"]
            if total and count != last_count:
                log(f"Narration {count}/{total} chunks saved, {elapsed_text(time.monotonic() - started)} elapsed")
                last_count = count

    watcher = Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        finished.set()
        watcher.join()


def collect_stories(folder, report, config):
    target = config["duration_minutes"] * 60
    target_count = max(1, round(config["story_count"] * target / (4 * 3600)))
    minimum_count = config.get("minimum_story_count", 1)
    smoke = config["smoke"]
    stories = report["stories"]
    progress_path = folder / "stories-and-narration.log"

    def log(message):
        line = f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}"
        with progress_path.open("a", encoding="utf-8") as stream:
            print(line, file=stream)
        print(line, flush=True)

    log(f"Stories and narration started. {len(stories)} complete, {1 if smoke else target_count} planned")
    for item in stories:
        location = folder / item["run_id"]
        for name, checksum in item["files"].items():
            if sha256(location / name) != checksum:
                raise ValueError(f"Completed story artifact changed: {location / name}")
        log(f"{location.name} reused: {item['title']} ({elapsed_text(item['seconds'])} of audio)")
    opening = OPENING_HOLD + PICTURE_FADE
    if stories:
        with stage(folder, report, "welcome"):
            opening = render_welcome(folder, config, stories[0], story_count=1 if smoke else target_count)
    for index in range(len(stories) + 1, target_count + 7):
        elapsed = sum(item["seconds"] for item in stories) + opening + max(0, len(stories) - 1) * GAP
        if (smoke and stories
                or len(stories) >= minimum_count and elapsed >= target * (1 - config["duration_tolerance"])):
            break
        location = folder / f"story-{index:02}"
        location.mkdir(exist_ok=True)
        draft_path = location / "draft.json"
        def story_log(message):
            log(f"{location.name} {message}")

        draft_started = time.monotonic()
        if not draft_path.exists():
            story_log("drafting started")
            remaining = max(60, (target - elapsed) / max(1, target_count - len(stories)))
            observed_wpm = (60 * sum(item["words"] for item in stories) /
                            sum(item["seconds"] for item in stories)) if stories else config["words_per_minute"]
            scenes = 2 if smoke else max(1, min(8, round(remaining * observed_wpm / 60 / 680)))
            previous = report.get("recent_concepts", []) + [
                {key: item[key] for key in ("title", "concept")} for item in stories
            ]
            with inference(config, folder / "llama.log") as generate:
                draft = story(generate, location, config, scenes, previous, report["seed"] + index,
                              log=story_log)
            write_json(draft_path, draft)
            story_log(f"draft completed in {elapsed_text(time.monotonic() - draft_started)}: "
                      f"{draft['title']} ({draft['words']:,} words)")
        else:
            draft = read_json(draft_path)
            story_log(f"draft reused: {draft['title']} ({draft['words']:,} words)")
        if not stories:
            with stage(folder, report, "welcome"):
                opening = render_welcome(folder, config, draft, story_count=1 if smoke else target_count)
        transcript = location / "narration.txt"
        body = read(location / "story.txt").partition("\n")[2]
        write(transcript, prepare_text(body))
        audio = location / "narration.wav"
        reuse_audio = audio.is_file()
        narration_started = time.monotonic()
        story_log("checking saved narration" if reuse_audio else "narration started")
        with narration_progress(audio, story_log, narration_started):
            duration = create_voice(transcript, audio, profile_file=folder / "category/voice.json", timeout=7200)
        validate_narration(audio)
        narration_elapsed = time.monotonic() - narration_started
        files = {path.name: sha256(path) for path in (location / "story.txt", transcript, audio)}
        stories.append({**draft, "run_id": location.name, "category": "wizard", "audio": str(audio),
                        "seconds": duration, "files": files})
        if not reuse_audio:
            stories[-1]["narration_render_seconds"] = round(narration_elapsed, 2)
        write_json(folder / "manifest.json", report)
        outcome = "narration reused" if reuse_audio else f"narration completed in {elapsed_text(narration_elapsed)}"
        story_log(f"{outcome}, {elapsed_text(duration)} of audio. "
                  f"Story saved ({len(stories)} complete)")
    duration = sum(item["seconds"] for item in stories) + opening + (len(stories) - 1) * GAP
    verify_duration(duration, config)


def validate_narration(path):
    with wave.open(str(path), "rb") as track:
        rate, frames = track.getframerate(), track.getnframes()
        if track.getsampwidth() != 2 or not rate or not frames:
            raise ValueError(f"Expected nonempty 16-bit PCM narration: {path}")
        audible = 0
        for fraction in (0.05, 0.25, 0.5, 0.75, 0.95):
            track.setpos(int(frames * fraction))
            samples = array("h", track.readframes(4 * rate))
            if sys.byteorder != "little":
                samples.byteswap()
            if samples and sum(sample * sample for sample in samples) / len(samples) > 184**2:
                audible += 1
        track.setpos(frames - 1)
        if audible < 3 or len(track.readframes(1)) != 2 * track.getnchannels():
            raise ValueError(f"Narration is unexpectedly quiet or truncated: {path}")


def verify_duration(duration, config):
    if config["smoke"]:
        if duration < 120:
            raise ValueError("Smoke test produced less than two minutes of video")
        return
    target = config["duration_minutes"] * 60
    if abs(duration - target) > target * config["duration_tolerance"]:
        raise ValueError(f"Measured runtime {duration:.1f}s is outside the requested range around {target:.0f}s")


def thumbnail(folder, report, config):
    brand = read_json(BRAND)
    design = brand["hogwarts_after_dark"]
    source = folder / "thumbnail-artwork.png"
    output = folder / "thumbnail.jpg"
    settings_path = folder / "thumbnail-settings.json"
    if not source.exists():
        settings = production_thumbnail.generate_artwork(folder, RUNS, report["seed"])
    else:
        settings = read_json(settings_path) if settings_path.exists() else {
            "seed": report["seed"], "steps": krea.DEFAULT_STEPS,
        }
        if "scene" not in settings:
            settings.update(check_castle_art(source))
    if not output.exists():
        preview = folder / "thumbnail-preview.png"
        overlay = branding.thumbnail(source, preview, brand, design["hook"], config["theme"],
                                     style=branding.AFTER_DARK, details=design["details"])
        with Image.open(preview) as image:
            if any(image.info.get(key) != value for key, value in overlay.items()):
                raise ValueError("Thumbnail lettering metadata verification failed")
        save_thumbnail(preview, output)
    validate_thumbnail(output)
    checksum = sha256(output)
    if report.get("thumbnail", {}).get("sha256", checksum) != checksum:
        raise ValueError("The saved production thumbnail changed on disk")
    report["thumbnail"] = {"model": krea.MODEL, "local": True, "size": [1280, 720],
                           "sha256": checksum, "file": output.name, **settings}


def validate_thumbnail(path):
    with Image.open(path) as image:
        if image.format != "JPEG" or image.size != (1280, 720) or path.stat().st_size > youtube.THUMBNAIL_MAX_BYTES:
            raise ValueError("Expected a YouTube-compatible 1280×720 JPEG thumbnail")
        image.verify()


def check_castle_art(source):
    with Image.open(source) as image:
        if image.size != (1280, 720):
            raise ValueError("Unexpected Krea artwork dimensions")
        image.verify()
    with Image.open(source) as image:
        luma = image.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
    lettering_area = ImageStat.Stat(luma.crop((0, 4, 65, 70))).mean[0]
    focal_contrast = ImageStat.Stat(luma.crop((87, 10, 155, 74))).stddev[0]
    if lettering_area > 95 or focal_contrast < 12:
        raise ValueError("Krea artwork needs a dark lettering area and visible detail on the right")
    return {"left_luma": round(lettering_area, 1), "right_contrast": round(focal_contrast, 1)}


def assemble(folder, report, config):
    output = folder / "final.mp4"
    if not output.is_file() or not (folder / "final.json").is_file():
        settings = {
            "core_intro": str(CORE), "music": str(MUSIC_TRACK), "background_video": str(ROOT / config["background"]),
            "welcome": str(folder / "welcome.wav"), "stories": report["stories"], "subtitles": True,
            "resumable": True,
        }
        if "sleep_music_seed" in config:
            settings.update(sleep_music_seed=config["sleep_music_seed"],
                            sleep_music_range_minutes=config["sleep_music_range_minutes"])
        write_json(folder / "assembly.json", settings)
        with (folder / "assembly.log").open("ab") as stream:
            render(settings, folder, log=stream)
    return read_json(folder / "final.json")


def validate_export(folder, report, config, manifest):
    output = folder / "final.mp4"
    info = video_info(output)
    duration = info["duration"]
    if not config.get("fixed_story_count"):
        verify_duration(manifest.get("sleep_music_start_seconds", duration), config)
    if (not info["audio_codec"] or tuple(info["size"]) != (1920, 1080)
            or abs(duration - manifest["duration_seconds"]) > 0.3):
        raise ValueError("Encoded video or audio differs from the verified assembly")
    for offset in sorted({0, int(duration / 2), int(duration - 3)}):
        run_command([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-v", "error", "-xerror",
                     "-ss", offset, "-i", output, "-t", 2, "-map", "0:v:0", "-map", "0:a:0",
                     "-f", "null", "-"], folder / "validation.log", timeout=60)
    youtube.upload_files(folder)
    report["final_video_seconds"] = duration
    if "subtitles" in manifest:
        report["subtitles"] = manifest["subtitles"]
    if "sleep_music_seconds" in manifest:
        report["sleep_music_seconds"] = manifest["sleep_music_seconds"]
        report["target_duration_seconds"] = manifest["target_duration_seconds"]
        print(f"Sleep music: {elapsed_text(report['sleep_music_seconds'])}. "
              f"Video runtime: {elapsed_text(duration)}.", flush=True)
    write_json(folder / "status.json", {"state": "complete", "video": "final.mp4", "title": "title.txt",
               "thumbnail": "thumbnail.jpg", "description": "final-description.txt", "duration_seconds": duration})


def publish(folder, report):
    token = Path(os.getenv("VIDEO_YOUTUBE_TOKEN", ROOT / ".youtube/token.json"))
    receipt = folder / "youtube-upload.json"
    known_id = report.get("publication", {}).get("video_id")
    if known_id and (not receipt.is_file() or read_json(receipt).get("video_id") != known_id):
        raise ValueError(f"Restore the original upload receipt for {known_id} before resuming publication.")
    args = SimpleNamespace(client=ROOT / ".youtube/client.json", token=token, thumbnail=None,
                           channel_id=youtube.CHANNEL, visibility="public", made_for_kids=False,
                           non_interactive=True)
    remote = youtube.retry_publication(youtube.upload, args, folder, receipt)
    saved = read_json(receipt)
    video_id = saved["video_id"]
    snippet = remote["snippet"]
    tags = read_json(folder / "packaging.json")["tags"]
    if (remote["privacyStatus"] != "public" or not saved["thumbnail_set"]
            or snippet["title"] != read(folder / "title.txt")
            or snippet["description"].strip() != read(folder / "final-description.txt")
            or set(snippet.get("tags", [])) != set(tags)):
        raise ValueError(f"YouTube metadata, thumbnail or public visibility did not verify for {video_id}")
    report["publication"] = {"status": "public", "video_id": video_id, "url": f"https://youtu.be/{video_id}",
                             "upload_status": remote["uploadStatus"], "processing": remote["processingStatus"],
                             "thumbnail_accepted": True}


def run(folder, report, config):
    publication_preflight(folder, report, config)
    if export_ready(folder, report):
        print(f"{folder.name}: reusing the validated long-form export", flush=True)
        finish_video(folder, report, config)
        return
    with stage(folder, report, "preflight"):
        report["dependencies"] = preflight(config)
        if config["smoke"]:
            try:
                check_channel()
                report["youtube_preflight"] = "Expected channel verified"
            except (OSError, ValueError) as error:
                report["youtube_preflight"] = str(error)
                print(f"YouTube preflight: {error}", flush=True)
    with stage(folder, report, "thumbnail"):
        thumbnail(folder, report, config)
    with stage(folder, report, "stories_and_narration"):
        collect_stories(folder, report, config)
    finish_video(folder, report, config)


def publication_preflight(folder, report, config):
    if config["publish"]:
        with stage(folder, report, "youtube_preflight"):
            report["youtube_preflight"] = "Checking YouTube"
            try:
                report["youtube_preflight"] = check_youtube_publication(folder / "youtube-upload.json")
                youtube.check_comment_channel(ROOT / ".youtube/client.json", youtube.comments_token(),
                                              youtube.CHANNEL, interactive=True)
            except (OSError, ValueError) as error:
                report["youtube_preflight"] = str(error)
                raise
            print(report["youtube_preflight"], flush=True)


def render_welcome(folder, config, first_story, *, story_count):
    category = folder / "category"
    if not category.exists():
        temp = folder / "category.partial"
        temp.mkdir(exist_ok=True)
        snapshot(ROOT / config["category"], temp)
        temp.replace(category)
    welcome = folder / "welcome.txt"
    audio = folder / "welcome.wav"
    # A completed export or an upload receipt already represents a specific file.
    if not (folder / "final.mp4").is_file() and not (folder / "youtube-upload.json").is_file():
        script = welcome_script([first_story], story_count=story_count, subscribe=SUBSCRIBE)
        previous = read(welcome) if welcome.is_file() else None
        if previous != script:
            # Invalidate the encoded mix before replacing the script. An interrupted
            # resume can then reuse the story WAVs and the encoded campfire footage.
            for artifact in (folder / "assembly-checkpoints" / "mix.m4a", audio):
                if artifact.is_file():
                    artifact.replace(artifact.with_suffix(f".previous{artifact.suffix}"))
            write(welcome, script)
    intro = create_voice(welcome, audio, profile_file=category / "voice.json",
                         paragraph_pause=1.25, timeout=900)
    validate_narration(audio)
    return max(video_info(CORE)["duration"], OPENING_HOLD + PICTURE_FADE,
               WELCOME_START + intro + WELCOME_TAIL)


def export_ready(folder, report):
    validation = report["stages"].get("metadata_and_validation", {})
    return validation.get("state") == "completed" and all(
        (folder / name).is_file() for name in (
            "final.mp4", "final.json", "title.txt", "final-description.txt", "thumbnail.jpg", "packaging.json",
        )
    )


def finish_video(folder, report, config):
    if not export_ready(folder, report):
        with stage(folder, report, "render"):
            manifest = assemble(folder, report, config)
        with stage(folder, report, "metadata_and_validation"):
            first_title = report["stories"][0]["title"]
            title = choose_title(folder, report, first_title)
            package = {"title": title, "tags": TAGS,
                       "opening": "Settle in with original, unofficial sleep stories set at Hogwarts after dark.",
                       "synopsis": "Tonight’s stories include " +
                       ", ".join(f"“{item['title']}”" for item in report["stories"]) + "."}
            write_collection_copy(folder, report["stories"], manifest, title_override=title, package=package)
            validate_export(folder, report, config, manifest)
    with youtube.publication_lock(folder) if config["publish"] else nullcontext():
        finish_publication(folder, report, config, read(folder / "title.txt"))


def finish_publication(folder, report, config, title):
    clips = []
    shorts_folder = folder / "shorts"
    if not config["smoke"]:
        with stage(folder, report, "shorts_render"):
            clips = shorts.generate(folder, shorts_folder, count=shorts.COUNT, seed=shorts.collection_seed(folder))
            report["shorts"] = {"folder": shorts_folder.name, "count": len(clips)}
    if config["publish"]:
        try:
            with stage(folder, report, "publication"):
                publish(folder, report)
        except Exception as error:
            saved = folder / "youtube-upload.json"
            video_id = report.get("publication", {}).get("video_id")
            if not video_id and saved.is_file():
                video_id = read_json(saved).get("video_id")
            report["publication"] = {"status": "verification pending" if video_id else "failed",
                                     "video_id": video_id, "error": str(error)}
            raise
        if clips:
            with stage(folder, report, "shorts_publication"):
                token = Path(os.getenv("VIDEO_YOUTUBE_TOKEN", ROOT / ".youtube/token.json"))
                args = SimpleNamespace(client=ROOT / ".youtube/client.json", token=token,
                                       channel_id=youtube.CHANNEL, non_interactive=True,
                                       comments_token=youtube.comments_token())
                report["shorts"]["published"] = youtube.retry_publication(
                    youtube.publish_shorts, args, shorts_folder, clips, report["publication"]["video_id"], "public", title)
    else:
        report["publication"] = {"status": "disabled"}


def shorts_complete(report, config):
    if config["smoke"]:
        return True
    batch = report.get("shorts", {})
    return batch.get("count") == shorts.COUNT and (
        not config["publish"] or len(batch.get("published", ())) == shorts.COUNT
    )


def refill_handoff(queue, config, *, announce_full=True):
    workspace = RUNS / "handoff-desktop"
    workspace.mkdir(exist_ok=True)
    while True:
        stories, covers, claims = queue.transaction(handoff.inventory)
        desired_covers = min(handoff.STOCK // handoff.BATCH_SIZE, len(stories) // handoff.BATCH_SIZE + 1)
        if len(covers) < desired_covers:
            kind = "thumbnail"
        elif len(stories) < handoff.STOCK:
            kind = "story"
        else:
            if announce_full:
                print(f"Git queue: {len(stories)}/{handoff.STOCK} stories, {len(covers)} thumbnails", flush=True)
            return
        print(f"Git queue: {len(stories)}/{handoff.STOCK} stories, {len(covers)} thumbnails", flush=True)
        announce_full = True

        pending = workspace / ("pending-iconic-thumbnail.json" if kind == "thumbnail" else "pending-story.json")
        if not pending.exists():
            item_id = f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S-%f}-{uuid4().hex[:8]}"
            recent_claims = sorted(claims, key=lambda claim: claim["claimed_at"])[-4:]
            previous = [draft for claim in recent_claims for draft in claim["drafts"]]
            previous.extend({key: draft[key] for key in ("title", "concept")} for draft in stories)
            write_json(pending, {"id": item_id, "previous": previous[-handoff.STOCK:],
                                 "seed": secrets.randbits(31), "config": config})
        job = read_json(pending)
        item_id = job["id"]
        folder = workspace / item_id
        folder.mkdir(exist_ok=True)
        if kind == "thumbnail":
            thumbnail(folder, {"seed": job["seed"]}, job["config"])
            cover = (folder / "thumbnail.jpg").read_bytes()
            queue.transaction(lambda checkout: handoff.enqueue(checkout, item_id, cover=cover),
                              f"Queue Harry Potter thumbnail {item_id}")
        else:
            draft_path = folder / "draft.json"
            if not draft_path.is_file():
                scenes = round(30 * job["config"]["words_per_minute"] / 680)
                with inference(job["config"], folder / "llama.log") as generate:
                    draft = story(generate, folder, job["config"], scenes, job["previous"], job["seed"],
                                  log=lambda message: print(f"{item_id} {message}", flush=True))
                body = read(folder / "story.txt").partition("\n")[2]
                write_json(draft_path, {**draft, "narration": prepare_text(body)})
            draft = read_json(draft_path)
            queue.transaction(lambda checkout: handoff.enqueue(checkout, item_id, draft=draft),
                              f"Queue Harry Potter story {item_id}")
        pending.unlink()


def new_video_config(config):
    if config.get("sleep_music_range_minutes") and not config.get("smoke"):
        return {**config, "sleep_music_seed": secrets.randbits(64)}
    return config


def new_production_run(config, *, desktop=False):
    suffix = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    folder = RUNS / f"{PREFIX}{suffix}-{secrets.token_hex(3)}"
    folder.mkdir()
    config = new_video_config(config)
    write_json(folder / "production-config.json", config)
    stage_names = ["preflight", "thumbnail", "welcome", "stories_and_narration", "render",
                   "metadata_and_validation"]
    if config["publish"]:
        stage_names.append("publication")
    recent = []
    for old in sorted(RUNS.glob(f"{PREFIX}*/report.json"))[-3:]:
        recent.extend({key: item[key] for key in ("title", "concept")}
                      for item in read_json(old)["stories"])
    report = {"run_id": folder.name, "started_at": utc_now(), "state": "pending",
              "stages": {name: {"state": "pending"} for name in stage_names},
              "seed": secrets.randbits(31), "stories": [], "recent_concepts": recent[-12:],
              "publication": {"status": "pending"}}
    if desktop:
        report["mode"] = "desktop"
    write_json(folder / "manifest.json", report)
    return folder, report, config


def render_production(folder, report, config):
    print(folder, flush=True)
    report["state"] = "running"
    try:
        run(folder, report, config)
        report["state"] = "completed"
    except KeyboardInterrupt:
        report["state"] = "paused"
        raise
    except Exception:
        report["state"] = "failed"
        raise
    finally:
        stories = report["stories"]
        report.update(
            story_count=len(stories), words=sum(item["words"] for item in stories),
            story_generation_seconds=sum(item["generation_seconds"] for item in stories),
            narration_seconds=sum(item["seconds"] for item in stories),
            editorial_corrections=sum(item["editorial_corrections"] for item in stories),
            total_production_seconds=(datetime.now(timezone.utc) -
                                      datetime.fromisoformat(report["started_at"])).total_seconds(),
            model=config["models"][config["model"]]["label"],
        )
        write_json(folder / "report.json", report)
        write_json(folder / "manifest.json", report)


def render_desktop(config):
    reports = ((path.parent, read_json(path)) for path in RUNS.glob(f"{PREFIX}*/manifest.json"))
    latest = max((item for item in reports if item[1].get("mode") == "desktop"),
                 key=lambda item: item[1]["started_at"], default=None)
    if latest and latest[1]["state"] != "completed":
        folder, report = latest
        saved_config = read_json(folder / "production-config.json")
        if saved_config["publish"] and not config["publish"]:
            raise ValueError("The saved desktop run publishes to YouTube. Resume it in publishing mode.")
    else:
        folder, report, saved_config = new_production_run(
            {**config, "minimum_story_count": config["story_count"]}, desktop=True)
    render_production(folder, report, saved_config)
    print(report["publication"].get("url", folder / "final.mp4"), flush=True)


def render_handoff(queue, config, worker):
    if not queue.transaction(lambda checkout: handoff.batch_available(checkout, worker)):
        return False
    config = {**config, "fixed_story_count": True}
    media_dependencies(config)
    batch = queue.transaction(
        lambda checkout: handoff.claim_batch(checkout, worker, config["publish"], utc_now()),
        f"Claim eight Harry Potter stories for {worker}")
    if batch is None:
        return False
    if batch["publish"] and not config["publish"]:
        raise ValueError("This worker already claimed a publishing batch. Use its original publishing mode.")
    folder = RUNS / batch["id"]
    folder.mkdir(exist_ok=True)
    print(folder, flush=True)
    config_path = folder / "production-config.json"
    if not config_path.exists():
        write_json(config_path, new_video_config({**config, "publish": batch["publish"]}))
    config = read_json(config_path)
    report_path = folder / "report.json"
    if report_path.is_file():
        report = read_json(report_path)
    else:
        report = run_handoff_batch(queue, batch, folder, config)
    result = {"video_seconds": report["final_video_seconds"], "publication": report["publication"],
              "narration_seconds": {item["queue_id"]: item["seconds"] for item in report["stories"]}}
    if "sleep_music_seconds" in report:
        result["sleep_music_seconds"] = report["sleep_music_seconds"]
    queue.transaction(lambda checkout: handoff.complete_batch(checkout, batch, result, utc_now()),
                      f"Complete Harry Potter batch {batch['id']}")
    print(report["publication"].get("url", report_path), flush=True)
    return True


def run_handoff_batch(queue, batch, folder, config):
    manifest_path = folder / "manifest.json"
    report = (read_json(manifest_path) if manifest_path.is_file()
              else {"run_id": batch["id"], "stories": [], "stages": {}})
    report["state"] = "running"
    write_json(manifest_path, report)
    try:
        queue.transaction(lambda checkout: handoff.restore_batch(checkout, batch, folder))
        publication_preflight(folder, report, config)
        with stage(folder, report, "thumbnail"):
            validate_thumbnail(folder / "thumbnail.jpg")
        with stage(folder, report, "welcome"):
            first_story = read_json(folder / "input-01.json")
            render_welcome(folder, config, first_story, story_count=len(batch["stories"]))
        with stage(folder, report, "narration"):
            completed = {item["queue_id"]: item for item in report["stories"]}
            for index, story_id in enumerate(batch["stories"], 1):
                location = folder / f"story-{index:02}"
                audio = location / "narration.wav"
                if story_id in completed and audio.is_file():
                    print(f"{location.name}: reusing saved narration", flush=True)
                    continue
                draft = read_json(folder / f"input-{index:02}.json")
                location.mkdir(exist_ok=True)
                transcript = location / "narration.txt"
                write(transcript, draft.pop("narration"))
                duration = create_voice(transcript, audio, profile_file=folder / "category/voice.json",
                                        timeout=7200)
                validate_narration(audio)
                completed[story_id] = {**draft, "run_id": location.name, "queue_id": story_id,
                                       "audio": str(audio), "seconds": duration, "category": "wizard"}
                report["stories"] = [completed[key] for key in batch["stories"] if key in completed]
                print(f"{location.name}: {draft['title']} ({elapsed_text(duration)})", flush=True)
                write_json(manifest_path, report)
        finish_video(folder, report, config)
    except KeyboardInterrupt:
        report["state"] = "paused"
        write_json(manifest_path, report)
        raise
    except Exception:
        report["state"] = "failed"
        write_json(manifest_path, report)
        raise
    report.update(state="completed", video="final.mp4")
    write_json(folder / "report.json", report)
    write_json(manifest_path, report)
    return report


def handoff_setting(name):
    variable = f"VIDEO_HANDOFF_{name.upper()}"
    if value := os.getenv(variable):
        return value
    if shutil.which("git"):
        result = handoff.git(ROOT, "config", "--local", "--get", f"video.handoff{name}", check=False)
        if result.returncode == 0:
            return result.stdout.decode("utf-8").strip()
    return None


def run_handoff(args, config):
    remote = handoff_setting("repo")
    if not remote:
        raise ValueError("Set VIDEO_HANDOFF_REPO to the private Git queue repository URL")
    if args.handoff == "status":
        with handoff.Queue(remote) as queue:
            stories, covers, claims = queue.transaction(handoff.inventory)
            active = [claim["worker"] for claim in claims if claim["state"] == "claimed"]
            print(f"Harry Potter: {len(stories)}/{handoff.STOCK} queued stories, {len(covers)} thumbnails")
            print(f"Active batches: {', '.join(active) or 'none'}")
        return
    worker = os.getenv("VIDEO_HANDOFF_WORKER") or socket.gethostname()
    idle = False
    while True:
        try:
            with handoff.Queue(remote) as queue:
                while True:
                    if args.handoff in ("desktop", "refill"):
                        refill_handoff(queue, config, announce_full=not idle)
                        if args.handoff == "desktop":
                            render_desktop(config)
                            if args.once:
                                return
                            continue
                        waiting = "Queue stocked. Watching for new claims."
                    elif render_handoff(queue, config, worker):
                        if args.once:
                            return
                        idle = False
                        continue
                    else:
                        waiting = "Waiting for eight queued stories and a thumbnail."
                    if not idle or args.once:
                        print(waiting, flush=True)
                    if args.once:
                        return
                    idle = True
                    time.sleep(HANDOFF_POLL_SECONDS)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            if args.once:
                raise
            print(f"Handoff will retry in {HANDOFF_POLL_SECONDS}s: {error}", file=sys.stderr, flush=True)
            idle = False
            time.sleep(HANDOFF_POLL_SECONDS)


@contextmanager
def production_lock():
    app_data = Path(os.getenv("LOCALAPPDATA") or Path.home())
    computer = app_data / "SleepyStoryKeeper"
    computer.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        for path in (computer / "production.sqlite3", RUNS / "production-queue.sqlite3"):
            lock = stack.enter_context(closing(sqlite3.connect(path, timeout=1)))
            lock.execute("BEGIN EXCLUSIVE")
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", nargs="?", const="latest", metavar="RUN_ID")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--no-publish", action="store_true")
    parser.add_argument("--duration-minutes", type=float)
    parser.add_argument("--model", choices=("muse", "gemma"))
    handoff_roles = ("desktop", "refill", "worker", "status", "standalone")
    parser.add_argument("--handoff", choices=handoff_roles)
    parser.add_argument("--once", action="store_true", help="Run at most one desktop cycle, refill, or worker batch")
    args = parser.parse_args()
    standalone_options = any((args.resume, args.check, args.smoke_test, args.duration_minutes is not None))
    if not args.handoff and not standalone_options:
        args.handoff = handoff_setting("role")
    if args.handoff and args.handoff not in handoff_roles:
        parser.error(f"The configured handoff role must be one of: {', '.join(handoff_roles)}")
    if args.handoff == "standalone":
        args.handoff = None
    if args.handoff and standalone_options:
        parser.error("Git handoff uses a fixed queue and resumes outstanding worker claims automatically")
    if args.once and args.handoff not in ("desktop", "refill", "worker"):
        parser.error("--once requires a handoff desktop, refill, or worker role")
    if args.resume and any((args.check, args.smoke_test, args.duration_minutes is not None, args.model, args.no_publish)):
        parser.error("Resume uses the saved run configuration")
    if args.duration_minutes is not None and not 6 <= args.duration_minutes <= 480:
        parser.error("Duration must be between 6 and 480 minutes")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONUTF8="1")
    config = read_json(CONFIG)
    config.update(model=args.model or config["default_model"], smoke=args.smoke_test,
                  publish=not (args.no_publish or args.smoke_test))
    if args.duration_minutes is not None:
        config["duration_minutes"] = args.duration_minutes
    RUNS.mkdir(parents=True, exist_ok=True)
    try:
        if args.handoff == "status":
            run_handoff(args, config)
            return 0
        with production_lock():
            if args.handoff:
                run_handoff(args, config)
                return 0
            if args.check:
                print(preflight(config))
                if config["publish"]:
                    print(check_youtube_publication(), flush=True)
                    youtube.check_comment_channel(ROOT / ".youtube/client.json", youtube.comments_token(),
                                                  youtube.CHANNEL, interactive=True)
                return 0
            if args.resume:
                candidates = sorted(RUNS.glob(f"{PREFIX}*/manifest.json"))
                if args.resume != "latest":
                    candidates = [path for path in candidates if path.parent.name == args.resume]
                else:
                    incomplete = [path for path in candidates if read_json(path).get("state") != "completed"]
                    candidates = incomplete or candidates
                if not candidates:
                    raise ValueError("No saved production run matched --resume")
                folder = candidates[-1].parent
                config = read_json(folder / "production-config.json")
                report = read_json(folder / "manifest.json")
                if report.get("state") == "completed" and shorts_complete(report, config):
                    print(folder / "report.json")
                    return 0
            else:
                folder, report, config = new_production_run(config)
            render_production(folder, report, config)
    except KeyboardInterrupt:
        print("Paused. Saved work will be reused when you restart.", flush=True)
        return 130
    except Exception as error:
        print(str(error) or type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
