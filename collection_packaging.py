"""Plan and write one package for the assembled collection."""
from create_transcript import MODEL
from pipeline_music import MUSIC_TRACK, append_music_credit
from pipeline_io import packaging_fields, read, read_json, render_prompt, write, write_json
from video_assembly.chapters import timestamp
from video_packaging.chapters import update_description
from video_packaging.description import render_description
from video_packaging.thumbnail import thumbnail_direction, thumbnail_headline


def context_for(stories):
    return "\n".join(f"{index}. {story['title']} {story.get('brief', '')}".strip()
                     for index, story in enumerate(stories, 1))


def welcome_script(stories, *, franchise=None):
    categories = {story.get("category", "wizard") for story in stories}
    bedtime = "an original bedtime story" if len(stories) == 1 else "original bedtime stories"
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
    return render_prompt("collection-welcome", story_world=world, first_story=first_story)


def plan_thumbnail(folder, stories, *, reasoning=None, franchise=None):
    prompt_path = folder / "thumbnail-prompt.txt"
    if prompt_path.exists():
        return
    genre, label, typography, hook_direction = thumbnail_direction(
        {story.get("category", "wizard") for story in stories}, len(stories), franchise=franchise)
    if franchise and franchise.get("thumbnail_headline"):
        headline = thumbnail_headline(franchise["thumbnail_headline"])
    else:
        prompt = render_prompt("collection-thumbnail-plan", genre=genre, hook_direction=hook_direction,
                               stories=context_for(stories))
        copy = packaging_fields(folder, "collection-thumbnail-plan", prompt, ("headline",),
                                model=MODEL if reasoning else None, reasoning=reasoning)
        headline = thumbnail_headline(copy["headline"])
    write(folder / "thumbnail_text.txt", headline)
    write(prompt_path, render_prompt("collection-thumbnail", headline=headline, genre=label,
                                    typography=typography, first_story=stories[0]["title"],
                                    first_brief=stories[0].get("brief") or "Use the title and genre for setting."))


def prepare_collection_copy(folder, stories, *, reasoning=None, franchise=None):
    package_path = folder / "packaging.json"
    if package_path.exists():
        return read_json(package_path)
    categories = {story.get("category", "wizard") for story in stories}
    genre, _, _, _ = thumbnail_direction(categories, len(stories), franchise=franchise)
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


def write_collection_copy(folder, stories, manifest, *, reasoning=None, franchise=None):
    hogwarts = all(story.get("category", "wizard") == "wizard" for story in stories)
    count = len(stories)
    genre, _, _, _ = thumbnail_direction({story.get("category", "wizard") for story in stories}, count,
                                        franchise=franchise)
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
    package = prepare_collection_copy(folder, stories, reasoning=reasoning, franchise=franchise)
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
