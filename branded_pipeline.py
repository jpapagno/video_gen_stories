"""Scripted production and lightweight preview using the existing media pipeline."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
from uuid import uuid4

from branded_assets import (artwork_prompt, confirm_cast, digest, finish_thumbnail,
                            prepare_preview, preview_audio, preview_video, record_assets, render_banner)
from create_transcript import MODEL, REASONING
from pipeline_io import CATEGORIES, PROMPTS, ROOT, RUNS, identifier, read, read_json, render_prompt, run_command, write, write_json
from video_packaging.krea import default_artwork_provider
from video_packaging.branding import AFTER_DARK, CONFIG, after_dark_prompt, history, now, select, thumbnail_style
from voice.speaker import sha256

BRANDED_RUNS = RUNS / "branded"


def franchise_config(key):
    config = read_json(CONFIG / "franchises.json")[key]
    for field in ("franchise", "location", "category", "version", "scene"):
        if not isinstance(config.get(field), str) or not config[field].strip():
            raise ValueError(f"Franchise {key} requires {field}")
    cast = config.get("characters")
    if not isinstance(cast, dict) or not cast or any(not name.strip() or not isinstance(look, str)
                                                     or not look.strip() for name, look in cast.items()):
        raise ValueError(f"Franchise {key} requires character names and visual descriptions")
    return config


def manifest_path(folder, preview):
    return folder / ("preview_manifest.json" if preview else "manifest.json")


def artwork_provider(path):
    provider = read_json(path)
    if (not isinstance(provider.get("argv"), list) or not provider["argv"]
            or not all(isinstance(part, str) for part in provider["argv"])
            or not {"{prompt}", "{output}"}.issubset(provider["argv"])
            or not isinstance(provider.get("model"), str) or not provider["model"].strip()
            or type(provider.get("attempts")) is not int or not 1 <= provider["attempts"] <= 3
            or type(provider.get("timeout_seconds")) is not int or not 1 <= provider["timeout_seconds"] <= 1800):
        raise ValueError("Image provider requires argv with {prompt} and {output}, a model, 1–3 attempts and a timeout")
    return provider


def new_run(args, folder):
    from video_pipeline import COLLECTION_BACKGROUND, snapshot

    franchise = franchise_config(args.franchise)
    if args.version:
        franchise["version"] = args.version
    category_file = CATEGORIES / franchise["category"] / franchise["version"] / "category.json"
    category = read_json(category_file)
    library = read_json(CONFIG / "content.json")
    brand = read_json(CONFIG / "brand.json")
    seed = args.seed if args.seed is not None else secrets.randbits(64)
    style = thumbnail_style(franchise["category"])
    provider = (artwork_provider(args.artwork_provider) if args.artwork_provider else
                default_artwork_provider(seed=seed) if style == AFTER_DARK else default_artwork_provider())
    published = history()
    choice = select(library, franchise, seed, published)
    artwork_template = "hogwarts-after-dark" if style == AFTER_DARK else "branded-artwork"
    templates = (artwork_template, "branded-story-brief", "branded-story-transition",
                 "branded-banner", "continuity-outline", "continuity-part")
    briefs = franchise["briefs"]
    if not args.preview and (len(briefs) < 8 or len(briefs) != len(set(briefs))):
        raise ValueError("Provide at least eight distinct story briefs for production")
    if args.preview and not args.story:
        raise ValueError("Preview requires an existing story.txt via --story")
    transition = render_prompt("branded-story-transition", intro=choice["intro"])
    thumbnail_prompt = after_dark_prompt(brand, seed) if style == AFTER_DARK else artwork_prompt(franchise)
    prompts = {"thumbnail": thumbnail_prompt, "story_briefs": [
        render_prompt("branded-story-brief", task=task, cast=", ".join(franchise["characters"]),
                      transition=transition if index == 0 else "", **franchise)
        for index, task in enumerate(briefs)
    ]}
    background = category.get("franchise", {}).get("background_video", COLLECTION_BACKGROUND)
    folder.mkdir(parents=True, exist_ok=True)
    if any(manifest_path(folder, mode).exists() for mode in (True, False)):
        raise FileExistsError(f"Run already exists at {folder}. Use --resume {folder}.")
    snapshot_dir = folder / "category"
    snapshot_dir.mkdir(exist_ok=True)
    snapshot(category_file, snapshot_dir)
    if args.preview:
        supplied_profile = args.story.parent / "category/voice.json"
        profile = read_json(supplied_profile if supplied_profile.is_file() else snapshot_dir / "voice.json")
        if profile.get("reference_audio") == "reference.wav":
            profile["reference_audio"] = str((supplied_profile.parent if supplied_profile.is_file()
                                              else snapshot_dir) / "reference.wav")
        write_json(folder / "voice-profile.json", profile)
        write(folder / "preview-source-story.txt", read(args.story))
    stamp = now()
    settings = {"story": str(folder / "preview-source-story.txt") if args.story else None,
                "original_story": str(args.story) if args.story else None, "background": str(ROOT / background),
                "story_model": args.story_model, "story_reasoning": args.reasoning, "minutes": 30,
                "hours": 8, "words_per_minute": category["words_per_minute"],
                "video_preview": args.video_preview, "inset_artwork": args.inset_artwork,
                "artwork_provider": provider, "thumbnail_style": style, "upload_visibility": args.upload_visibility,
                "thumbnail_bank": style == AFTER_DARK and args.artwork_provider is None and not args.preview}
    manifest = {"schema": 1, "run_id": folder.name, "preview": args.preview, "seed": seed,
                "franchise_key": args.franchise, "franchise": franchise, "brand": brand,
                "selection": choice, "library": library, "settings": settings, "prompts": prompts,
                "hashes": {"library": digest(library), "brand": digest(brand), "franchise": digest(franchise),
                           "published_history": digest(published),
                           "fonts": {key: sha256(ROOT / brand[key])
                                     for key in ("display_font", "hook_font", "thumbnail_font") if key in brand},
                           "category": {file.name: sha256(file) for file in snapshot_dir.iterdir()},
                           "templates": {name: sha256(PROMPTS / f"{name}.txt") for name in templates}},
                "assets": {}, "model_calls": [], "validation": {}, "created_at": stamp, "state": "queued"}
    write_json(manifest_path(folder, args.preview), manifest)
    return manifest


def write_status(folder, manifest, state):
    manifest.update(state=state, updated_at=now())
    write_json(manifest_path(folder, manifest["preview"]), manifest)
    print(f"{folder.name}: {state}", flush=True)


def publish_check(run):
    if run["settings"]["upload_visibility"] is not None:
        from upload_youtube import CHANNEL, check_channel, connect

        with connect(ROOT / ".youtube/client.json", ROOT / ".youtube/token.json",
                     interactive=False) as session:
            check_channel(session, CHANNEL)


def capture_story_calls(folder, manifest, episode):
    manifest["model_calls"] = [call for call in manifest["model_calls"]
                               if call.get("episode") != episode.name]
    for path in sorted(episode.glob("*-input.txt")):
        job = path.name.removesuffix("-input.txt")
        if job != "outline" and not job.startswith("writer-"):
            continue
        response = episode / f"{job}-response.txt"
        manifest["model_calls"].append({"stage": "story", "provider": "Codex CLI", "episode": episode.name,
           "model": manifest["settings"]["story_model"], "reasoning": manifest["settings"]["story_reasoning"],
           "prompt": read(path), "timestamp": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
           "response_sha256": sha256(response) if response.exists() else None,
           "log": str(episode / f"{job}.log")})
    recipe = episode / "narration.json"
    if recipe.exists():
        manifest["model_calls"].append({"stage": "narration", "provider": "local Qwen", "episode": episode.name,
            "timestamp": datetime.fromtimestamp(recipe.stat().st_mtime, timezone.utc).isoformat(),
            "settings": read_json(recipe), "log": str(episode / "voice.log")})
    write_json(manifest_path(folder, False), manifest)


def produce(folder, manifest, image):
    from extend_sleep_music import prepare_extension
    from pipeline_music import MUSIC_TRACK
    from video_pipeline import generate, prepare_collection, resume, save_thumbnail

    settings, franchise, choice = (manifest[key] for key in ("settings", "franchise", "selection"))
    collection = RUNS / f"{folder.name}-collection"
    category = folder / "category"
    for required in (Path(settings["background"]), ROOT / "assets/core-intro.mp4", MUSIC_TRACK):
        if not required.is_file():
            raise FileNotFoundError(f"Required production media is missing: {required}")
    export = collection
    # Draft every story with its own saved prompt and the original snapshot.
    if not collection.exists() or read_json(collection / "status.json")["state"] != "complete":
        for filename in ("continuity-outline", "continuity-part"):
            if sha256(PROMPTS / f"{filename}.txt") != manifest["hashes"]["templates"][filename]:
                raise ValueError(f"Restore the run's original {filename} template before resuming")
        write_status(folder, manifest, "drafting")
        episodes = []
        for index, brief in enumerate(manifest["prompts"]["story_briefs"], 1):
            episode = RUNS / f"{folder.name}-story-{index:02}"
            episodes.append(episode)
            if not episode.exists():
                staging = RUNS / f".{episode.name}-{uuid4().hex[:8]}"
                staging.mkdir()
                shutil.copytree(category, staging / "category")
                write_json(staging / "run.json", {"kind": "episode", "episode_only": True, "transcript_only": True,
                           "category": franchise["category"], "version": franchise["version"], "brief": brief,
                           "minutes": settings["minutes"], "model": settings["story_model"],
                           "reasoning": settings["story_reasoning"], "category_files": manifest["hashes"]["category"]})
                write_json(staging / "status.json", {"state": "queued"})
                staging.rename(episode)
            try:
                generate(episode)
                body = read(episode / "story.txt").partition("\n")[2]
                confirm_cast(body, franchise)
                if index == 1 and re.match(r"\s*(welcome\b|before we begin\b|tonight we\b)", body, re.I):
                    raise ValueError("The first story starts with a second spoken introduction")
                manifest["validation"].setdefault("stories", {})[episode.name] = {
                    "cast_name_mentions": True, "sha256": sha256(episode / "story.txt")}
            finally:
                capture_story_calls(folder, manifest, episode)
        if not collection.exists():
            prepare_collection(collection, [episode.name for episode in episodes], allow_drafts=True)
        write(collection / "welcome.txt", choice["intro"])
        write(collection / "thumbnail-prompt.txt", read(folder / "thumbnail_prompt.txt"))
        write(collection / "thumbnail_text.txt", choice["hook"])
        save_thumbnail(image, collection / "thumbnail.jpg")
        write_json(collection / "branded-metadata.json", {
            **choice, "franchise": franchise["franchise"], "run_id": manifest["run_id"]})
        write_status(folder, manifest, "narrating")
        for episode in episodes:
            try:
                generate(episode, narrate_draft=True)
            finally:
                capture_story_calls(folder, manifest, episode)
        write_status(folder, manifest, "assembling")
        resume(collection)
    status = read_json(collection / "status.json")
    if status["state"] != "complete":
        raise ValueError(f"Collection failed to complete: {collection}")
    welcome = collection / "welcome.json"
    if welcome.exists():
        manifest["model_calls"] = [call for call in manifest["model_calls"] if call["stage"] != "welcome"]
        manifest["model_calls"].append({"stage": "welcome", "provider": "local Qwen",
            "timestamp": datetime.fromtimestamp(welcome.stat().st_mtime, timezone.utc).isoformat(),
            "settings": read_json(welcome), "log": str(collection / "voice.log")})
    if status["duration_seconds"] < settings["hours"] * 3600:
        export = RUNS / f"{collection.name}-{settings['hours']}h"
        write_status(folder, manifest, "extending")
        if not export.exists():
            prepare_extension(export, collection, settings["hours"] * 3600)
        resume(export)
    status = read_json(export / "status.json")
    if status["state"] != "complete" or status["duration_seconds"] < settings["hours"] * 3600 - 1:
        raise ValueError(f"Export did not reach the requested runtime: {export}")
    manifest["export"] = {key: str(export / status[key]) for key in ("video", "title", "thumbnail", "description")}
    manifest["validation"]["export_files"] = {
        key: {"bytes": Path(path).stat().st_size} for key, path in manifest["export"].items()}
    if (read(Path(manifest["export"]["title"])) != choice["title"]
            or any(not item["bytes"] for item in manifest["validation"]["export_files"].values())):
        raise ValueError("Export files were empty or the title disagreed with the run manifest")
    manifest["validation"]["export_seconds"] = status["duration_seconds"]
    if settings["upload_visibility"]:
        write_status(folder, manifest, "uploading")
        run_command([sys.executable, ROOT / "upload_youtube.py", export.name, "--non-interactive",
                     "--visibility", settings["upload_visibility"]], folder / "upload.log")
        receipt = read_json(export / "youtube-upload.json")
        manifest["export"]["youtube"] = f"https://youtu.be/{receipt['video_id']}"


def main(argv=None):
    from video_pipeline import lock

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--franchise", choices=tuple(read_json(CONFIG / "franchises.json")))
    parser.add_argument("--version", type=identifier)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--story", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--regenerate", choices=("thumbnail",))
    parser.add_argument("--artwork", type=Path)
    parser.add_argument("--artwork-prompt", type=Path)
    parser.add_argument("--artwork-provider", type=Path)
    parser.add_argument("--story-model", default=MODEL)
    parser.add_argument("--reasoning", choices=("low", "medium", "high"), default=REASONING)
    parser.add_argument("--video-preview", action="store_true")
    parser.add_argument("--preview-cpu", action="store_true", help="Render preview narration on CPU")
    parser.add_argument("--inset-artwork", action="store_true", help="Fit legacy full-frame artwork for preview only")
    parser.add_argument("--upload-visibility", choices=("private", "unlisted", "public"))
    parser.add_argument("--banner", action="store_true", help="Render only the reusable channel banner")
    args = parser.parse_args(argv)
    if bool(args.artwork) != bool(args.artwork_prompt):
        parser.error("Supply both --artwork and its original --artwork-prompt.")
    if args.banner:
        if not args.output:
            parser.error("--banner requires --output")
        args.output.mkdir(parents=True, exist_ok=True)
        render_banner(args.output, read_json(CONFIG / "brand.json"))
        print(args.output.resolve() / "channel_banner.png")
        return
    if args.resume and any((args.franchise, args.preview, args.seed is not None, args.output, args.story,
                            args.upload_visibility, args.version, args.inset_artwork,
                            args.video_preview, args.story_model != MODEL, args.reasoning != REASONING)):
        parser.error("Resume uses the saved run settings. Start a new run to change them.")
    if not args.resume and (not args.franchise or args.regenerate):
        parser.error("Start with --franchise or use --resume. Regeneration requires --resume.")
    if not args.preview and not args.resume and any((args.story, args.video_preview, args.inset_artwork, args.preview_cpu)):
        parser.error("--story, --video-preview and --inset-artwork require --preview")
    if args.preview and args.upload_visibility:
        parser.error("Preview cannot upload")
    if not args.resume and not args.preview and args.output:
        parser.error("Production runs are stored under outputs/pipeline/branded")
    for key in ("artwork", "artwork_prompt", "story"):
        path = getattr(args, key)
        if path:
            setattr(args, key, path.resolve())
    if args.resume:
        folder = (args.resume if args.resume.is_dir() else BRANDED_RUNS / args.resume).resolve()
    else:
        name = f"{args.franchise.replace('_', '-')}-{uuid4().hex[:12]}"
        folder = (args.output or BRANDED_RUNS / name).resolve()
        folder.mkdir(parents=True, exist_ok=True)
    try:
        with lock(folder):
            path = next((manifest_path(folder, mode) for mode in (True, False)
                         if manifest_path(folder, mode).exists()), None) if args.resume else None
            if args.resume and path is None:
                raise FileNotFoundError(f"No run manifest found in {folder}")
            manifest = read_json(path) if path else new_run(args, folder)
            if args.preview_cpu and not manifest["preview"]:
                raise ValueError("--preview-cpu requires a preview run")
            if path and args.artwork_provider:
                if manifest["assets"].get("thumbnail_artwork.png") and not args.regenerate:
                    raise ValueError("Changing the saved artwork provider requires --regenerate thumbnail")
                manifest["settings"]["artwork_provider"] = artwork_provider(args.artwork_provider)
                manifest["settings"]["thumbnail_bank"] = False
            if args.artwork and manifest["assets"].get("thumbnail_artwork.png") and not args.regenerate:
                raise ValueError("Changing saved artwork requires --regenerate thumbnail")
            print(folder, flush=True)
            if manifest["state"] == "complete" and not args.regenerate:
                invalid = [name for name, item in manifest["assets"].items()
                           if not (folder / name).is_file() or sha256(folder / name) != item["sha256"]]
                if not invalid:
                    if any(not Path(manifest["export"][key]).is_file() for key in
                           ("video", "title", "thumbnail", "description") if key in manifest.get("export", {})):
                        raise FileNotFoundError("One or more completed export files are missing")
                    print("Reused completed run", flush=True)
                    return
                raise ValueError(f"Saved run assets missing or changed: {', '.join(invalid)}")
            try:
                prior_state = manifest["state"]
                if manifest["preview"] and not args.regenerate:
                    prepare_preview(folder, manifest)
                    write_status(folder, manifest, "previewing")
                elif not args.regenerate:
                    publish_check(manifest)
                write(folder / "thumbnail_production_prompt.txt", manifest["prompts"]["thumbnail"])
                record_assets(folder, manifest, ("thumbnail_production_prompt.txt",))
                if (manifest["preview"] and not args.artwork and not args.regenerate
                        and not manifest["settings"]["artwork_provider"]
                        and "thumbnail_artwork.png" not in manifest["assets"]):
                    preview_audio(folder, manifest, cpu=args.preview_cpu)
                    if manifest["settings"]["video_preview"]:
                        preview_video(folder, manifest)
                    write_status(folder, manifest, "awaiting_artwork")
                    print("Resume with --artwork and --artwork-prompt to finish the thumbnail.", flush=True)
                    return
                image = finish_thumbnail(folder, manifest, source=args.artwork, source_prompt=args.artwork_prompt,
                                         regenerate=bool(args.regenerate))
                write_status(folder, manifest, "thumbnail_ready")
                if args.regenerate:
                    if manifest.get("export"):
                        from video_pipeline import save_thumbnail

                        save_thumbnail(image, Path(manifest["export"]["thumbnail"]))
                    write_status(folder, manifest, prior_state)
                    return
                if manifest["preview"]:
                    preview_audio(folder, manifest, cpu=args.preview_cpu)
                    write_status(folder, manifest, "audio_ready")
                    if manifest["settings"]["video_preview"]:
                        preview_video(folder, manifest)
                else:
                    produce(folder, manifest, image)
                manifest.pop("error", None)
                write_status(folder, manifest, "complete")
            except Exception as error:
                manifest["error"] = str(error)
                write_status(folder, manifest, "failed")
                raise
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")
