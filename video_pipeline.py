"""Run the Sleepy Storykeeper episode and collection pipeline."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

from create_transcript import create_transcript
from create_voice import create_voice, wav_seconds
from pipeline_io import (CATEGORIES, ROOT, RUNS, identifier, read,
                         read_json, run_command, write, write_json)
from pipeline_music import MUSIC_TRACK
from story_creator.prepare import prepare_text
from video_packaging.thumbnail import thumbnail_headline
from voice.speaker import DEFAULT_STORY_PROFILE, load_profile, load_profile_file, sha256

DEFAULT_COLLECTION_STORY_COUNT = 8

EPISODE_FILES = ("story.txt", "narration.txt", "narration.wav")
COLLECTION_BACKGROUND = ROOT / "assets/scenes/hogwarts/campfire-loop.mp4"


def snapshot(config_path, target):
    config = read_json(config_path)
    source = config_path.parent
    shutil.copyfile(source / config["story_prompt"], target / "story-prompt.txt")
    config["story_prompt"] = "story-prompt.txt"

    profile_value = config.get("voice", DEFAULT_STORY_PROFILE)
    profile_file = source / profile_value
    profile = load_profile_file(profile_file) if profile_file.is_file() else load_profile(profile_value)
    if profile["engine"] == "voice_clone":
        reference = ROOT / profile["reference_audio"]
        shutil.copyfile(reference, target / "reference.wav")
        if sha256(target / "reference.wav") != profile["reference_sha256"]:
            raise ValueError("Voice reference checksum differs from the profile")
        profile["reference_audio"] = "reference.wav"
    write_json(target / "voice.json", profile)
    config["voice"] = "voice.json"
    tempo = config.get("words_per_minute", 135)
    if type(tempo) is not int or tempo < 1:
        raise ValueError("words_per_minute must be a positive integer")
    config["words_per_minute"] = tempo
    write_json(target / "category.json", config)


def prepare_run(folder, config_path, category, version, brief, minutes, *, reasoning=None):
    folder.mkdir(parents=True, exist_ok=False)
    try:
        target = folder / "category"
        target.mkdir()
        snapshot(config_path, target)
        write_json(folder / "run.json", {
            "kind": "episode", "category": category, "version": version,
            "episode_only": True,
            "brief": brief, "minutes": minutes,
            **({"reasoning": reasoning} if reasoning else {}),
            "category_files": file_hashes(target, sorted(p.name for p in target.iterdir())),
        })
        write_json(folder / "status.json", {"state": "queued"})
    except Exception:
        shutil.rmtree(folder)
        raise


@contextmanager
def lock(folder):
    marker = folder / ".running"
    try:
        with marker.open("x", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    except FileExistsError as error:
        raise ValueError(f"Run already locked: {marker}") from error
    try:
        yield
    finally:
        marker.unlink()


def file_hashes(folder, names):
    return {name: sha256(folder / name) for name in names}


def narration(folder):
    source = folder / "narration.txt"
    _, _, body = read(folder / "story.txt").partition("\n")
    write(source, prepare_text(body))
    create_voice(source, folder / "narration.wav", profile_file=folder / "category" / "voice.json")


def save_thumbnail(artwork, output, *, headline=None):
    from PIL import Image, ImageOps

    headline = thumbnail_headline(headline) if headline is not None else None
    with Image.open(artwork) as source:
        image = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGB"), (1280, 720), Image.Resampling.LANCZOS)
    temporary = output.with_suffix(".partial.jpg")
    try:
        image.save(temporary, quality=92, optimize=True)
        if headline is not None:
            write(output.with_name("thumbnail_text.txt"), headline)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def is_story_episode(run):
    return run["kind"] == "episode" and run.get("episode_only", False)


def generate(folder):
    with lock(folder):
        state = read_json(folder / "status.json")["state"]
        if state in {"review", "complete"}:
            return
        run = read_json(folder / "run.json")
        write_json(folder / "status.json", {"state": "generating"})
        try:
            verify_category_snapshot(folder, run)
            category = read_json(folder / "category/category.json")
            create_transcript(folder, run, category, folder / "category" / category["story_prompt"])
            narration(folder)
            for name in EPISODE_FILES:
                if (folder / name).stat().st_size == 0:
                    raise ValueError(f"Empty review asset: {name}")
            status = {
                "state": "review", "files": file_hashes(folder, EPISODE_FILES),
                "narration_seconds": wav_seconds(folder / "narration.wav"),
            }
            write_json(folder / "status.json", status)
        except Exception as error:
            write_json(folder / "status.json", {"state": "failed", "error": str(error)})
            raise


def verify_category_snapshot(folder, run):
    expected = run["category_files"]
    if file_hashes(folder / "category", expected) != expected:
        raise ValueError("Category snapshot changed. Start a new run.")


def prepare_collection(folder, run_ids):
    if len(set(run_ids)) != len(run_ids):
        raise ValueError("Each source episode may appear once in a collection")
    stories = []
    reasoning_levels = set()
    franchise = None
    background = COLLECTION_BACKGROUND
    for run_id in run_ids:
        run_folder = RUNS / run_id
        run = read_json(run_folder / "run.json")
        status = read_json(run_folder / "status.json")
        if run["kind"] != "episode" or status["state"] not in {"review", "complete"}:
            raise ValueError(f"Expected a reviewed episode: {run_id}")
        assets = ("story.txt", "narration.wav")
        if file_hashes(run_folder, assets) != {name: status["files"][name] for name in assets}:
            raise ValueError(f"Reviewed collection assets changed: {run_id}")
        reasoning_levels.add(run.get("reasoning"))
        verify_category_snapshot(run_folder, run)
        theme = read_json(run_folder / "category/category.json").get("franchise")
        if stories and theme != franchise:
            raise ValueError("Themed collections require matching franchise settings in every episode")
        franchise = theme
        stories.append({"run_id": run_id, "title": read(run_folder / "story.txt").splitlines()[0],
                        "audio": str(run_folder / "narration.wav"),
                        "category": run["category"], "brief": run["brief"]})
    first_category = RUNS / run_ids[0] / "category"
    if franchise:
        background = ROOT / franchise["background_video"]
    if not background.is_file():
        raise FileNotFoundError(f"Missing background animation: {background}")
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / "run.json", {"kind": "collection", "episode_runs": run_ids})
    reasoning = next(iter(reasoning_levels)) if len(reasoning_levels) == 1 else None
    write_json(folder / "assembly.json", {
        **({"reasoning": reasoning} if reasoning else {}),
        "core_intro": str(ROOT / "assets/core-intro.mp4"),
        "background_video": str(background),
        **({"franchise": franchise} if franchise else {}),
        "music": str(MUSIC_TRACK),
        "welcome": str(folder / "welcome.wav"), "stories": stories,
        "welcome_profile": str(first_category / "voice.json"),
    })
    write_json(folder / "status.json", {"state": "queued"})


def resume(folder):
    run = read_json(folder / "run.json")
    if is_story_episode(run):
        generate(folder)
        return
    if run["kind"] not in {"collection", "sleep_extension"}:
        raise ValueError(f"Cannot resume run type: {run['kind']}")
    with lock(folder):
        state = read_json(folder / "status.json")["state"]
        if run["kind"] == "sleep_extension":
            if state == "complete":
                return
            from extend_sleep_music import render_extension

            write_json(folder / "status.json", {"state": "extending"})
            try:
                manifest = render_extension(folder, run)
                write_json(folder / "status.json", {"state": "complete", "video": "final.mp4",
                           "description": "final-description.txt", "title": "title.txt",
                           "thumbnail": "thumbnail.jpg", "duration_seconds": manifest["duration_seconds"]})
            except Exception as error:
                write_json(folder / "status.json", {"state": "failed", "error": str(error)})
                raise
            return
        if state == "complete" and (folder / "packaging.json").exists():
            return
        write_json(folder / "status.json", {"state": "assembling"})
        try:
            preset = read_json(folder / "assembly.json")
            from collection_packaging import plan_thumbnail, welcome_script, write_collection_copy

            welcome_text = folder / "welcome.txt"
            if preset.get("welcome_profile") and not welcome_text.exists() and not Path(preset["welcome"]).exists():
                write(welcome_text, welcome_script(preset["stories"], franchise=preset.get("franchise")))
            plan_thumbnail(folder, preset["stories"], reasoning=preset.get("reasoning"),
                           franchise=preset.get("franchise"))
            if not (folder / "thumbnail.jpg").exists():
                status = {"state": "awaiting_thumbnail", "thumbnail_prompt": "thumbnail-prompt.txt"}
                if not preset.get("background_video") and preset["stories"][0].get("art"):
                    status["thumbnail_reference"] = preset["stories"][0]["art"]
                write_json(folder / "status.json", status)
                return
            if not ((folder / "final.mp4").is_file() and (folder / "final.json").is_file()):
                if preset.get("welcome_profile"):
                    create_voice(welcome_text, Path(preset["welcome"]),
                                 profile_file=Path(preset["welcome_profile"]), paragraph_pause=1.25)
                run_command([sys.executable, "-m", "video_assembly.collection", folder / "assembly.json"],
                            folder / "assembly.log")
            manifest = read_json(folder / "final.json")
            write_collection_copy(folder, preset["stories"], manifest, reasoning=preset.get("reasoning"),
                                  franchise=preset.get("franchise"))
            write_json(folder / "status.json", {"state": "complete", "video": "final.mp4",
                       "description": "final-description.txt", "title": "title.txt",
                       "thumbnail": "thumbnail.jpg", "duration_seconds": manifest["duration_seconds"]})
        except Exception as error:
            write_json(folder / "status.json", {"state": "failed", "error": str(error)})
            raise


def set_collection_thumbnail(folder, source, *, headline=None):
    with lock(folder):
        if read_json(folder / "status.json")["state"] != "awaiting_thumbnail":
            raise ValueError("Expected a collection awaiting its thumbnail")
        target = folder / "thumbnail.jpg"
        if target.exists():
            raise FileExistsError(f"Collection thumbnail is already attached: {target}")
        save_thumbnail(source, target, headline=headline)
    print(target)


def start(folder, background):
    print(f"Run {folder.name}\nFolder {folder}", flush=True)
    if not background:
        resume(folder)
        return
    with (folder / "pipeline.log").open("a", encoding="utf-8") as log:
        subprocess.Popen(
            [sys.executable, __file__, "resume", folder.name], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            if os.name == "nt" else 0,
        )


def preview_collection(folder):
    from video_assembly.collection import render

    with lock(folder):
        config = read_json(folder / "assembly.json")
        welcome = Path(config["welcome"])
        if not welcome.exists():
            create_voice(folder / "welcome.txt", welcome,
                         profile_file=Path(config["welcome_profile"]), paragraph_pause=1.25)
        return render(config, folder, preview=True)


def main(argv=None, *, prog=None, subcommand_help=False):
    parser = argparse.ArgumentParser(description=__doc__, prog=prog)
    commands = parser.add_subparsers(dest="action", required=True)
    episode = commands.add_parser("produce", help="Create one narrated story episode")
    episode.add_argument("category", type=identifier)
    episode.add_argument("--version", type=identifier)
    episode.add_argument("--brief", required=True)
    episode.add_argument("--minutes", type=int)
    episode.add_argument("--reasoning", choices=("low", "medium", "high"))
    episode.add_argument("--background", action="store_true")
    for name in ("resume", "status", "preview"):
        commands.add_parser(name).add_argument("run_id", type=identifier)
    collection = commands.add_parser("collect", help="Assemble ordered episodes into a single video")
    collection.add_argument("name", type=identifier)
    collection.add_argument("episodes", nargs="+", type=identifier, help="Reviewed episode IDs in playback order")
    collection.add_argument("--story-count", type=int, default=DEFAULT_COLLECTION_STORY_COUNT,
                            help="Expected number of episodes (default: %(default)s)")
    collection.add_argument("--background", action="store_true")
    thumbnail = commands.add_parser("set-collection-thumbnail")
    thumbnail.add_argument("run_id", type=identifier)
    thumbnail.add_argument("image", type=Path)
    thumbnail.add_argument("--headline", help="Exact hook if the approved thumbnail changed the planned copy")
    if subcommand_help and argv is not None:
        # The public scripts omit the internal dispatch verb from their CLI.
        selected = commands.choices[argv[0]]
        selected.prog = prog
    args = parser.parse_args(argv)
    try:
        if args.action == "produce":
            version = args.version or ("v2" if args.category == "wizard" else "v1")
            config = CATEGORIES / args.category / version / "category.json"
            default_minutes = read_json(config).get("default_minutes", 20)
            minutes = args.minutes if args.minutes is not None else default_minutes
            if type(minutes) is not int or minutes < 1 or not args.brief.strip():
                parser.error("A nonempty brief and positive minutes are required")
            folder = RUNS / f"{args.category}-{uuid4().hex[:12]}"
            prepare_run(folder, config, args.category, version, args.brief, minutes, reasoning=args.reasoning)
            start(folder, args.background)
        elif args.action == "collect":
            if args.story_count < 1:
                parser.error("--story-count must be positive")
            if len(args.episodes) != args.story_count:
                parser.error(f"Expected {args.story_count} episode IDs, got {len(args.episodes)}. "
                             "Use --story-count to request a different collection length.")
            folder = RUNS / args.name
            prepare_collection(folder, args.episodes)
            start(folder, args.background)
        else:
            folder = RUNS / args.run_id
            if args.action == "status":
                print(folder)
                print(read(folder / "status.json"))
            elif args.action == "resume":
                resume(folder)
                print(read(folder / "status.json"))
            elif args.action == "preview":
                print(preview_collection(folder))
            else:
                set_collection_thumbnail(folder, args.image, headline=args.headline)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
