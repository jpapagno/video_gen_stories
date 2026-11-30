"""Plan and write one package for the assembled collection."""
from pipeline_music import MUSIC_TRACK, append_music_credit
from pipeline_io import packaging_fields, read, read_json, render_prompt, write, write_json
from video_assembly.chapters import timestamp
from video_packaging.chapters import update_description
from video_packaging.description import render_description
from video_packaging.thumbnail import genre_title, thumbnail_direction, thumbnail_headline


def context_for(stories):
    return "\n".join(f"{index}. {story['title']} {story.get('brief', '')}".strip()
                     for index, story in enumerate(stories, 1))


def welcome_script(stories):
    categories = {story.get("category", "wizard") for story in stories}
    bedtime = "an original bedtime story" if len(stories) == 1 else "original bedtime stories"
    if categories == {"wizard"}:
        world = f"Tonight, we’re stepping into the world of Harry Potter for {bedtime}."
    elif categories == {"fae"}:
        world = f"Tonight, we’ll listen to {bedtime} inspired by A Court of Thorns and Roses."
    elif categories == {"wizard", "fae"}:
        world = ("Tonight, we’ll visit the world of Harry Potter and linger in a fae world "
                 "inspired by A Court of Thorns and Roses.")
    else:
        world = f"Tonight, we’ll listen to {bedtime} as the evening winds down."
    return render_prompt("collection-welcome", story_world=world)


def plan_thumbnail(folder, stories):
    prompt_path = folder / "thumbnail-prompt.txt"
    if prompt_path.exists():
        return
    genre, label, typography, hook_direction = thumbnail_direction(
        {story.get("category", "wizard") for story in stories}, len(stories))
    prompt = render_prompt("collection-thumbnail-plan", genre=genre, hook_direction=hook_direction,
                           stories=context_for(stories))
    copy = packaging_fields(folder, "collection-thumbnail-plan", prompt, ("headline",))
    headline = thumbnail_headline(copy["headline"])
    write(folder / "thumbnail_text.txt", headline)
    write(prompt_path, render_prompt("collection-thumbnail", headline=headline, genre=label,
                                    typography=typography, first_story=stories[0]["title"]))


def write_collection_copy(folder, stories, manifest):
    package_path = folder / "packaging.json"
    hogwarts = all(story.get("category", "wizard") == "wizard" for story in stories)
    fae = all(story.get("category") == "fae" for story in stories)
    count = len(stories)
    genre, _, _, _ = thumbnail_direction({story.get("category", "wizard") for story in stories}, count)
    if fae:
        story_label = "Story" if count == 1 else "Stories"
        title = f"{count} Gentle Fae Bedtime {story_label} | {genre}"
        if "sleep_music_start_seconds" in manifest:
            hours = round(manifest["duration_seconds"] / 3600)
            title += f" | {hours} {'Hour' if hours == 1 else 'Hours'}"
    if not package_path.exists():
        audience = "Harry Potter and Hogwarts" if hogwarts else "adult sleep-story listeners"
        prompt = render_prompt("collection-copy", audience=audience, stories=context_for(stories),
                               headline=read(folder / "thumbnail_text.txt"), genre=genre, count=len(stories))
        package = packaging_fields(folder, "collection-copy", prompt, ("title", "opening", "synopsis"),
                                   image=folder / "thumbnail.jpg")
        package["title"] = title if fae else genre_title(package["title"], genre)
        write_json(package_path, package)
    package = read_json(package_path)
    if fae and package["title"] != title:
        package["title"] = title
        write_json(package_path, package)
    write(folder / "title.txt", package["title"])
    description = folder / "final-description.txt"
    experience = "gentle narration, soft background music and story illustrations."
    if "sleep_music_start_seconds" in manifest:
        experience = "sleep stories and soft background music, with a music-only stretch after the final story."
    description.write_text(render_description(
        opening=package["opening"], seconds=manifest["duration_seconds"],
        experience=experience,
        synopsis=package["synopsis"],
        intro=("A short welcome fades in over the opening, with a quiet pause between stories."
               if len(stories) > 1 else "A short welcome fades in over the opening."),
        hashtags=("#HarryPotter" if hogwarts else "#SleepyStorykeeper", "#SleepStories", "#BedtimeStoriesForAdults"),
    ), encoding="utf-8")
    chapter_text = "\n".join(f"{timestamp(item['start_seconds'])} {item['title']}"
                             for item in manifest["chapters"])
    update_description(description, chapter_text)

    if manifest.get("music") == MUSIC_TRACK.name:
        append_music_credit(description)
