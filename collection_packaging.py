"""Plan and write one package for the assembled collection."""
import random
import subprocess

from create_transcript import MODEL
from pipeline_music import MUSIC_TRACK, append_music_credit
from pipeline_io import packaging_fields, read, read_json, render_prompt, write, write_json
from video_assembly.chapters import timestamp
from video_packaging.chapters import update_description
from video_packaging.description import render_description
from video_packaging import branding
from video_packaging.thumbnail import collection_genre


DEFAULT_SUBSCRIBE = ("Before you drift off, be sure to subscribe for daily sleep content "
                     "and comment down below what kind of stories you want to hear.")


def context_for(stories):
    return "\n".join(f"{index}. {story['title']} {story.get('brief', '')}".strip()
                     for index, story in enumerate(stories, 1))


def welcome_script(stories, *, franchise=None, story_count=None, subscribe=DEFAULT_SUBSCRIBE):
    categories = {story.get("category", "wizard") for story in stories}
    count = len(stories) if story_count is None else story_count
    bedtime = "an original bedtime story" if count == 1 else "original bedtime stories"
    if franchise:
        world = f"Tonight, we’re stepping into {franchise['world']} for {bedtime}."
    elif categories == {"wizard"}:
        world = f"Tonight, we’re stepping into the world of Harry Potter for {bedtime}."
    elif categories == {"fae"}:
        world = f"Tonight, we’ll listen to {bedtime} inspired by A Court of Thorns and Roses."
    elif categories == {"wizard", "fae"}:
        world = ("Tonight, we’ll visit the world of Harry Potter and linger in a fae world "
                 "inspired by A Court of Thorns and Roses.")
    else:
        world = f"Tonight, we’ll listen to {bedtime} as the evening winds down."
    first_story = stories[0]["title"].strip().rstrip(".")
    return render_prompt("collection-welcome", story_world=world, first_story=first_story, subscribe=subscribe)


def plan_thumbnail(folder, stories, *, reasoning=None, franchise=None):
    prompt_path = folder / "thumbnail-prompt.txt"
    layout_path = folder / branding.THUMBNAIL_LAYOUT
    if prompt_path.is_file() and (layout_path.is_file() or (folder / "thumbnail.jpg").is_file()):
        return
    categories = {story.get("category", "wizard") for story in stories}
    settings = next((config for config in read_json(branding.CONFIG / "franchises.json").values()
                     if {config["category"]} == categories), None)
    if settings is None:
        settings = {
            "franchise": franchise["genre"].removesuffix(" Sleep") if franchise else "Sleepy Story Keeper",
            "location": franchise["world"] if franchise else "a quiet fantasy sitting room",
            "scene": "Include a warm hearth and a folded quilt.",
        }
    choice = branding.select(read_json(branding.CONFIG / "content.json"), settings, folder.name, branding.history())
    scene_path = folder / branding.THUMBNAIL_SCENE
    style = branding.thumbnail_style("wizard" if categories == {"wizard"} else None)
    if scene_path.is_file():
        settings = read_json(scene_path)
    else:
        brief = stories[0].get("brief")
        if brief and style == branding.SLEEPING_CAST:
            scene_prompt = render_prompt("thumbnail-scene-plan", title=stories[0]["title"],
                                         brief=brief, location=settings["location"])
            try:
                scene = packaging_fields(folder, "thumbnail-scene-plan", scene_prompt, ("location", "cue"),
                                         model=MODEL if reasoning else None, reasoning=reasoning,
                                         timeout=120, attempts=1)
                if any(len(value.split()) > 40 or "\n" in value.strip() for value in scene.values()):
                    raise ValueError("Thumbnail scene fields must be short descriptions")
                settings = {**settings, "location": scene["location"].strip(), "scene": scene["cue"].strip()}
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                with (folder / "thumbnail-scene-plan.log").open("a", encoding="utf-8") as log:
                    log.write(f"Using the configured franchise scene: {error}\n")
        write_json(scene_path, {key: value for key, value in settings.items()
                               if key in {"franchise", "location", "scene", "characters"}})
    write(folder / "thumbnail_text.txt", choice["hook"])
    layout = {"franchise": settings["franchise"], "hook": choice["hook"], "style": style}
    if style == branding.AFTER_DARK:
        seed = random.Random(folder.name).getrandbits(64)
        layout["seed"] = seed
        prompt = branding.after_dark_prompt(read_json(branding.CONFIG / "brand.json"), seed)
    else:
        prompt = branding.artwork_prompt(settings)
    write(prompt_path, prompt)
    write_json(layout_path, layout)


def prepare_collection_copy(folder, stories, *, reasoning=None, franchise=None):
    package_path = folder / "packaging.json"
    if package_path.exists():
        return read_json(package_path)
    branded = folder / "branded-metadata.json"
    if branded.exists():
        selection = read_json(branded)
        package = {
            "title": selection["title"],
            "opening": f"Settle in with {len(stories)} original, unofficial {selection['franchise']} sleep stories.",
            "synopsis": "Tonight’s stories include " + ", ".join(f"“{story['title']}”" for story in stories) + ".",
            "tags": (franchise or {}).get("tags", []),
        }
        write_json(package_path, package)
        return package
    categories = {story.get("category", "wizard") for story in stories}
    genre = collection_genre(categories, len(stories), franchise=franchise)
    audience = "Harry Potter and Hogwarts" if categories == {"wizard"} else "adult sleep-story listeners"
    if franchise:
        audience = franchise["audience"]
    prompt = render_prompt("collection-copy", audience=audience, stories=context_for(stories),
                           headline=read(folder / "thumbnail_text.txt"), genre=genre, count=len(stories))
    package = packaging_fields(folder, "collection-copy", prompt, ("opening", "synopsis"),
                               image=folder / "thumbnail.jpg", model=MODEL if reasoning else None, reasoning=reasoning)
    if franchise:
        package["tags"] = franchise.get("tags", [])
    write_json(package_path, package)
    return package


def review_thumbnail_artwork(folder, image, layout, artwork):
    prompt = render_prompt("thumbnail-review", artwork=artwork, hook=layout["hook"], franchise=layout["franchise"])
    result = packaging_fields(folder, "thumbnail-visual-check", prompt, ("decision", "notes"),
                              image=image, timeout=120, attempts=1)
    if result["decision"] not in {"pass", "retry"}:
        raise ValueError("Thumbnail visual check must return pass or retry")
    return result


def write_collection_copy(folder, stories, manifest, *, reasoning=None, franchise=None,
                          title_override=None, package=None):
    hogwarts = all(story.get("category", "wizard") == "wizard" for story in stories)
    count = len(stories)
    genre = collection_genre({story.get("category", "wizard") for story in stories}, count, franchise=franchise)
    story_label = "Sleep Story" if count == 1 else "Sleep Stories"
    theme = genre.removesuffix(story_label).strip().upper()
    title = " ".join(part for part in (f"{count} Original", theme, story_label) if part)
    if "sleep_music_start_seconds" in manifest:
        seconds = manifest["duration_seconds"] - manifest["sleep_music_start_seconds"]
        hours = int(seconds // 3600)
        minutes = int(seconds // 60)
        music = "Sleep Music"
        if hours:
            music = f"{hours} {'hour' if hours == 1 else 'hours'}+ {music}"
        elif minutes:
            music = f"{minutes} {'minute' if minutes == 1 else 'minutes'}+ {music}"
        title += f" | {music}"
    if package is None:
        package = prepare_collection_copy(folder, stories, reasoning=reasoning, franchise=franchise)
    branded = folder / "branded-metadata.json"
    if branded.exists():
        title = read_json(branded)["title"]
    if title_override is not None:
        title = title_override
    package["title"] = title
    write_json(folder / "packaging.json", package)
    write(folder / "title.txt", title)
    description = folder / "final-description.txt"
    experience = "gentle narration, soft background music and story illustrations."
    if manifest.get("background_video"):
        experience = "gentle narration, soft background music and a looping campfire scene."
    if "sleep_music_start_seconds" in manifest:
        experience = "sleep stories and soft background music, with a music-only stretch after the final story."
    if franchise:
        experience = franchise["experience"].rstrip(".")
        experience += (", followed by music alone." if "sleep_music_start_seconds" in manifest else ".")
    description.write_text(render_description(
        opening=package["opening"], seconds=manifest["duration_seconds"],
        experience=experience,
        synopsis=package["synopsis"],
        intro=("A short welcome fades in over the opening, with a quiet pause between stories."
               if len(stories) > 1 else "A short welcome fades in over the opening."),
        hashtags=(franchise["hashtag"] if franchise else "#HarryPotter" if hogwarts else "#SleepyStorykeeper",
                  "#SleepStories", "#BedtimeStoriesForAdults"),
    ), encoding="utf-8")
    chapter_text = "\n".join(f"{timestamp(item['start_seconds'])} {item['title']}"
                             for item in manifest["chapters"])
    update_description(description, chapter_text)

    if manifest.get("music") == MUSIC_TRACK.name:
        append_music_credit(description)
