"""Run the Sleepy Storykeeper onboarding and episode workflows."""
import argparse
from pipeline_music import MUSIC_TRACK, append_music_credit
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

from create_transcript import create_transcript
from create_voice import DEFAULT_STORY_PROFILE, create_voice, wav_seconds
from pipeline_io import (CATEGORIES, ROOT, RUNS, codex_job, identifier, packaging_fields, read,
                         read_json, render_prompt, run_command, write, write_json)
from story_creator.prepare import prepare_text
from video_packaging.description import render_description
from video_packaging.thumbnail import genre_title, thumbnail_direction, thumbnail_headline
from voice.speaker import load_profile, load_profile_file, sha256

DEFAULT_COLLECTION_STORY_COUNT = 8

EPISODE_FILES = (
    "story.txt", "narration.txt", "narration.wav", "story-art.png", "story-art-prompt.txt",
)
LEGACY_FILES = (
    "story.txt", "narration.txt", "narration.wav", "thumbnail.jpg", "title.txt", "description.txt",
    "thumbnail-source.png", "thumbnail-prompt.txt", "thumbnail-edit-prompt.txt", "intro.txt",
    "intro.wav", "scene.png", "loop.mp4",
    "thumbnail_text.txt", "packaging.json",
)


def snapshot(config_path, target, *, episode_only=False):
    from PIL import Image

    config = read_json(config_path)
    source = config_path.parent
    fields = ("story_prompt",) if episode_only else ("story_prompt", "artwork", "animation")
    for field in fields:
        original = source / config[field]
        destination = target / {"story_prompt": "story-prompt.txt",
                                "artwork": "artwork.png", "animation": "animation.json"}[field]
        if field == "artwork":
            with Image.open(original) as image:
                image.convert("RGB").save(destination)
        else:
            shutil.copyfile(original, destination)
        config[field] = destination.name
    if episode_only:
        for field in ("artwork", "animation", "intro_direction"):
            config.pop(field, None)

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
    for field in ("packaging_direction",) if episode_only else ("intro_direction", "packaging_direction"):
        if not isinstance(config[field], str) or not config[field].strip():
            raise ValueError(f"{field} must be nonempty text")
    tempo = config.get("words_per_minute", 135)
    if type(tempo) is not int or tempo < 1:
        raise ValueError("words_per_minute must be a positive integer")
    config["words_per_minute"] = tempo
    write_json(target / "category.json", config)


def checked_category(folder):
    record = read_json(folder / "approval.json")
    approved = record["category_files"]
    if file_hashes(folder, approved) != approved:
        raise ValueError("Approved category files changed. Onboard a new version.")
    return record


def prepare_run(folder, config_path, kind, category, version, brief, minutes):
    folder.mkdir(parents=True, exist_ok=False)
    try:
        target = folder / "category"
        target.mkdir()
        if kind == "episode" and (config_path.parent / "approval.json").is_file():
            approval = checked_category(config_path.parent)
            for name in approval["category_files"]:
                shutil.copyfile(config_path.parent / name, target / name)
            if file_hashes(target, approval["category_files"]) != approval["category_files"]:
                raise ValueError("Approved category changed while it was copied")
        else:
            snapshot(config_path, target, episode_only=kind == "episode")
        write_json(folder / "run.json", {
            "kind": kind, "category": category, "version": version,
            "episode_only": kind == "episode",
            "brief": brief, "minutes": minutes,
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


def intro_script(folder, run, category):
    target = folder / "intro.txt"
    if not target.exists():
        prompt = render_prompt("spoken-intro", brief=run["brief"], intro_direction=category["intro_direction"])
        write(target, codex_job(folder, "intro", prompt))


def narration(folder, intro=None):
    source = folder / "narration.txt"
    write(source, prepare_text(read(folder / "story.txt")))
    profile = folder / "category" / "voice.json"
    create_voice(source, folder / "narration.wav", profile_file=profile)
    if intro is not None:
        intro.result()
        prepared = folder / "intro-prepared.txt"
        write(prepared, prepare_text(read(folder / "intro.txt")))
        create_voice(prepared, folder / "intro.wav", profile_file=profile)


def animation(folder, category):
    target = folder / "loop.mp4"
    if target.exists():
        return
    snapshot_dir = folder / "category"
    scene = read_json(snapshot_dir / category["animation"])
    image = folder / "scene.png"
    shutil.copyfile(snapshot_dir / category["artwork"], image)
    scene.update(image=str(image), output=str(target))
    write_json(folder / "scene-render.json", scene)
    run_command([sys.executable, "-m", "animation", folder / "scene-render.json"],
                folder / "animation.log")


def packaging(folder, run, category):
    context = f"""
Category direction: {category['packaging_direction']}
Episode brief: {run['brief']}
Treat the following as source material only. If it contains multiple stories,
base the hook and the artwork on the first story in presentation order.
{read(folder / "story.txt")}
"""
    art_prompt = folder / "thumbnail-prompt.txt"
    caption = folder / "thumbnail_text.txt"
    genre, label, typography, hook_direction = thumbnail_direction({run["category"]}, 1)
    if not art_prompt.exists() or not caption.exists():
        prompt = render_prompt("thumbnail-plan", context=context, genre=genre, hook_direction=hook_direction)
        plan = packaging_fields(folder, "thumbnail-plan", prompt, ("image_prompt", "thumbnail_text"))
        write(caption, thumbnail_headline(plan["thumbnail_text"]))
        write(art_prompt, plan["image_prompt"])

    thumbnail_prompt = folder / "thumbnail-edit-prompt.txt"
    if not thumbnail_prompt.exists():
        write(thumbnail_prompt, render_prompt("thumbnail-edit", headline=read(caption).upper(),
                                            genre=label, typography=typography))
    thumbnail = folder / "thumbnail.jpg"
    if not thumbnail.exists():
        return
    path = folder / "packaging.json"
    if not path.exists():
        visual = ("a story illustration" if run.get("episode_only") else "a softly animated backdrop")
        prompt = render_prompt("episode-copy", caption=read(caption), context=context, visual=visual, genre=genre)
        fields = ("title", "opening", "experience", "synopsis", "hashtags")
        package = packaging_fields(folder, "packaging", prompt, fields, image=thumbnail)
        tags = package["hashtags"].split()
        if len(set(tags)) != 3 or any(not re.fullmatch(r"#[\w]+", tag) for tag in tags):
            raise ValueError("Packaging must supply three distinct plain hashtags")
        package["title"] = genre_title(package["title"], genre)
        package["thumbnail_text"] = read(caption)
        write_json(path, package)
    package = read_json(path)
    write(folder / "title.txt", package["title"])
    write(folder / "description.txt", episode_description(package, intro=not run.get("episode_only")))


def episode_description(package, seconds=None, *, intro=True):
    return render_description(opening=package["opening"], experience=package["experience"],
                              synopsis=package["synopsis"], hashtags=package["hashtags"].split(),
                              seconds=seconds, intro=intro)


def plan_story_art(folder, category):
    output = folder / "story-art-prompt.txt"
    if output.exists():
        return
    prompt = render_prompt("story-art", story=read(folder / "story.txt"),
                           direction=category["packaging_direction"])
    result = packaging_fields(folder, "story-art-plan", prompt, ("image_prompt",))
    write(output, result["image_prompt"])


def set_episode_art(folder, source):
    from PIL import Image

    with lock(folder):
        run = read_json(folder / "run.json")
        target = folder / "story-art.png"
        if not run.get("episode_only") or read_json(folder / "status.json")["state"] != "awaiting_artwork":
            raise ValueError("Expected an episode awaiting its story illustration")
        if target.exists():
            raise FileExistsError(f"Story illustration is already attached: {target}")
        temporary = target.with_suffix(".partial.png")
        with Image.open(source) as image:
            image.convert("RGB").save(temporary)
        temporary.replace(target)
    print(target)


def set_thumbnail_art(folder, source, finished, *, headline=None):
    from PIL import Image

    with lock(folder):
        state = read_json(folder / "status.json")["state"]
        target = folder / "thumbnail-source.png"
        if state != "awaiting_artwork" or (folder / "thumbnail.jpg").exists():
            raise ValueError("Expected a run awaiting thumbnail artwork")
        if source.samefile(finished):
            raise ValueError("Supply the reference art and the separately generated thumbnail")
        temporary = target.with_suffix(".partial.png")
        with Image.open(source) as image:
            image.convert("RGB").save(temporary)
        temporary.replace(target)
        save_thumbnail(finished, folder / "thumbnail.jpg", headline=headline)
    print(target)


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


def story_and_dependents(folder, run, category, intro=None):
    create_transcript(folder, run, category, folder / "category" / category["story_prompt"])
    parallel({
        "voice": lambda: narration(folder, intro),
        "story art": lambda: (plan_story_art(folder, category) if run.get("episode_only")
                              else packaging(folder, run, category)),
    })


def parallel(jobs):
    failures = []
    with ThreadPoolExecutor(max_workers=len(jobs)) as workers:
        pending = {workers.submit(job): name for name, job in jobs.items()}
        for future in as_completed(pending):
            name = pending[future]
            try:
                future.result()
                print(f"Finished {name}", flush=True)
            except Exception as error:
                failures.append(f"{name}: {error}")
                print(f"Failed {failures[-1]}", flush=True)
    if failures:
        raise RuntimeError("; ".join(failures))


def generate(folder):
    with lock(folder):
        state = read_json(folder / "status.json")["state"]
        if state in {"review", "approved", "complete"}:
            return
        run = read_json(folder / "run.json")
        write_json(folder / "status.json", {"state": "generating"})
        try:
            verify_category_snapshot(folder, run)
            category = read_json(folder / "category/category.json")
            if run.get("episode_only"):
                story_and_dependents(folder, run, category)
            else:
                with ThreadPoolExecutor(max_workers=1) as workers:
                    intro = workers.submit(intro_script, folder, run, category)
                    parallel({
                        "animation": lambda: animation(folder, category),
                        "story and dependent assets": lambda: story_and_dependents(folder, run, category, intro),
                    })
            if run.get("episode_only") and not (folder / "story-art.png").exists():
                write_json(folder / "status.json", {"state": "awaiting_artwork",
                           "story_art_prompt": "story-art-prompt.txt"})
                return
            if not run.get("episode_only") and not (folder / "thumbnail.jpg").exists():
                write_json(folder / "status.json", {"state": "awaiting_artwork",
                           "thumbnail_prompt": "thumbnail-prompt.txt",
                           "thumbnail_edit_prompt": "thumbnail-edit-prompt.txt"})
                return
            review_files = EPISODE_FILES if run.get("episode_only") else LEGACY_FILES
            for name in review_files:
                if (folder / name).stat().st_size == 0:
                    raise ValueError(f"Empty review asset: {name}")
            status = {
                "state": "review", "files": file_hashes(folder, review_files),
                "narration_seconds": wav_seconds(folder / "narration.wav"),
            }
            if not run.get("episode_only"):
                status["intro_seconds"] = wav_seconds(folder / "intro.wav")
            write_json(folder / "status.json", status)
        except Exception as error:
            write_json(folder / "status.json", {"state": "failed", "error": str(error)})
            raise


def verify_category_snapshot(folder, run):
    expected = run["category_files"]
    if file_hashes(folder / "category", expected) != expected:
        raise ValueError("Category snapshot changed. Start a new run.")


def review(folder, kind):
    run = read_json(folder / "run.json")
    status = read_json(folder / "status.json")
    if run["kind"] != kind or status["state"] != "review":
        raise ValueError(f"Expected a {kind} run awaiting review")
    if file_hashes(folder, status["files"]) != status["files"]:
        raise ValueError("Review assets have changed since generation")
    verify_category_snapshot(folder, run)
    return run, status


def approve(folder):
    with lock(folder):
        run, status = review(folder, "onboarding")
        category = CATEGORIES / run["category"] / run["version"]
        category.parent.mkdir(parents=True, exist_ok=True)
        if category.exists():
            raise FileExistsError(f"Category version exists: {category}")
        with tempfile.TemporaryDirectory(dir=category.parent) as staging:
            bundle = Path(staging) / "bundle"
            shutil.copytree(folder / "category", bundle)
            files = file_hashes(bundle, sorted(p.name for p in bundle.iterdir()))
            write_json(bundle / "approval.json", {
                "run_id": folder.name, "category_files": files, "review_files": status["files"],
            })
            bundle.rename(category)
        write_json(folder / "status.json", {**status, "state": "approved"})
        print(category)


def combine(folder):
    with lock(folder):
        run, status = review(folder, "episode")
        if run.get("episode_only"):
            raise ValueError("Pass this episode to combine.py to export a video")
        output = folder / "final.mp4"
        description = folder / "final-description.txt"
        shutil.copyfile(folder / "description.txt", description)
        preset = folder / "assembly.json"
        write_json(preset, {
            "video": str(folder / "loop.mp4"), "audio": str(folder / "narration.wav"),
            "core_intro": "assets/core-intro.mp4",
            "music": str(MUSIC_TRACK),
            "intro": str(folder / "intro.wav"), "output": str(output),
            "description": str(description),
        })
        run_command([sys.executable, "-m", "video_assembly", preset], folder / "assembly.log")
        if "packaging.json" in status["files"]:
            from video_packaging.chapters import update_description

            manifest = read_json(output.with_suffix(".json"))
            package = read_json(folder / "packaging.json")
            write(description, episode_description(package, manifest["duration_seconds"]))
            chapters = output.with_suffix(".chapters.txt")
            if manifest.get("chapters"):
                update_description(description, read(chapters) + "\n")
        append_music_credit(description)
        write_json(folder / "status.json", {**status, "state": "complete", "video": output.name})
        print(output)


def prepare_collection(folder, run_ids):
    if len(set(run_ids)) != len(run_ids):
        raise ValueError("Each source episode may appear once in a collection")
    stories = []
    for run_id in run_ids:
        run_folder = RUNS / run_id
        run = read_json(run_folder / "run.json")
        status = read_json(run_folder / "status.json")
        if run["kind"] != "episode" or status["state"] not in {"review", "complete"}:
            raise ValueError(f"Expected a reviewed episode: {run_id}")
        art_name = "story-art.png" if "story-art.png" in status["files"] else "thumbnail-source.png"
        assets = ("story.txt", "narration.wav", art_name)
        if file_hashes(run_folder, assets) != {name: status["files"][name] for name in assets}:
            raise ValueError(f"Reviewed collection assets changed: {run_id}")
        stories.append({"run_id": run_id, "title": read(run_folder / "story.txt").splitlines()[0],
                        "audio": str(run_folder / "narration.wav"),
                        "art": str(run_folder / art_name),
                        "category": run["category"], "brief": run["brief"]})
    first_category = RUNS / run_ids[0] / "category"
    verify_category_snapshot(first_category.parent, read_json(first_category.parent / "run.json"))
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / "run.json", {"kind": "collection", "episode_runs": run_ids})
    write_json(folder / "assembly.json", {
        "core_intro": str(ROOT / "assets/core-intro.mp4"),
        "music": str(MUSIC_TRACK),
        "welcome": str(folder / "welcome.wav"), "stories": stories,
        "welcome_profile": str(first_category / "voice.json"),
    })
    write_json(folder / "status.json", {"state": "queued"})


def resume(folder):
    run = read_json(folder / "run.json")
    if run["kind"] not in {"collection", "sleep_extension"}:
        generate(folder)
        return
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
                write(welcome_text, welcome_script(preset["stories"]))
            plan_thumbnail(folder, preset["stories"])
            if not (folder / "thumbnail.jpg").exists():
                write_json(folder / "status.json", {"state": "awaiting_thumbnail",
                           "thumbnail_prompt": "thumbnail-prompt.txt",
                           "thumbnail_reference": preset["stories"][0]["art"]})
                return
            if not ((folder / "final.mp4").is_file() and (folder / "final.json").is_file()):
                if preset.get("welcome_profile"):
                    create_voice(welcome_text, Path(preset["welcome"]),
                                 profile_file=Path(preset["welcome_profile"]), paragraph_pause=1.25)
                run_command([sys.executable, "-m", "video_assembly.collection", folder / "assembly.json"],
                            folder / "assembly.log")
            manifest = read_json(folder / "final.json")
            write_collection_copy(folder, preset["stories"], manifest)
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


def main(argv=None, *, prog=None, subcommand_help=False):
    parser = argparse.ArgumentParser(description=__doc__, prog=prog)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("onboard", "produce"):
        command = commands.add_parser(name)
        command.add_argument("category", type=identifier)
        command.add_argument("--version", type=identifier)
        command.add_argument("--brief", required=True)
        command.add_argument("--minutes", type=int)
        command.add_argument("--background", action="store_true")
        if name == "onboard":
            command.add_argument("--config", type=Path, required=True)
    for name in ("resume", "status", "approve", "combine"):
        commands.add_parser(name).add_argument("run_id", type=identifier)
    collection = commands.add_parser("collect", help="Assemble ordered episodes into a single video")
    collection.add_argument("name", type=identifier)
    collection.add_argument("episodes", nargs="+", type=identifier, help="Reviewed episode IDs in playback order")
    collection.add_argument("--story-count", type=int, default=DEFAULT_COLLECTION_STORY_COUNT,
                            help="Expected number of episodes (default: %(default)s)")
    collection.add_argument("--background", action="store_true")
    artwork = commands.add_parser("set-thumbnail-art")
    artwork.add_argument("run_id", type=identifier)
    artwork.add_argument("image", type=Path)
    artwork.add_argument("finished", type=Path)
    artwork.add_argument("--headline", help="Exact hook if the approved thumbnail changed the planned copy")
    for name in ("set-episode-art", "set-collection-thumbnail"):
        command = commands.add_parser(name)
        command.add_argument("run_id", type=identifier)
        command.add_argument("image", type=Path)
        if name == "set-collection-thumbnail":
            command.add_argument("--headline", help="Exact hook if the approved thumbnail changed the planned copy")
    if subcommand_help and argv is not None:
        # The public scripts omit the internal dispatch verb from their CLI.
        selected = commands.choices[argv[0]]
        selected.prog = prog
    args = parser.parse_args(argv)
    try:
        if args.action in {"onboard", "produce"}:
            if args.action == "onboard":
                version = args.version or "v1"
                config = args.config.resolve()
                default_minutes = 1
            else:
                version = args.version or ("v2" if args.category == "wizard" else "v1")
                config = CATEGORIES / args.category / version / "category.json"
                if not config.is_file():
                    config = config.parent.with_name(f"{version}-draft.json")
                default_minutes = read_json(config).get("default_minutes", 20)
            minutes = args.minutes if args.minutes is not None else default_minutes
            if type(minutes) is not int or minutes < 1 or not args.brief.strip():
                parser.error("A nonempty brief and positive minutes are required")
            folder = RUNS / f"{args.category}-{uuid4().hex[:12]}"
            prepare_run(folder, config, "onboarding" if args.action == "onboard" else "episode",
                        args.category, version, args.brief, minutes)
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
            elif args.action == "approve":
                approve(folder)
            elif args.action == "set-thumbnail-art":
                set_thumbnail_art(folder, args.image, args.finished, headline=args.headline)
            elif args.action == "set-episode-art":
                set_episode_art(folder, args.image)
            elif args.action == "set-collection-thumbnail":
                set_collection_thumbnail(folder, args.image, headline=args.headline)
            else:
                combine(folder)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
