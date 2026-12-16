"""Select and render the reusable Sleepy Story Keeper branding."""
from contextlib import closing
from datetime import datetime, timezone
from itertools import product
import random
import sqlite3
from uuid import uuid4

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps, PngImagePlugin

from pipeline_io import ROOT, read_json, render_prompt, write, write_json

CONFIG = ROOT / "branding"
HISTORY = ROOT / "outputs/pipeline/published_metadata.json"
FIELDS = ("hook", "title_template", "intro_id")
THUMBNAIL_LAYOUT = "thumbnail-layout.json"
THUMBNAIL_SCENE = "thumbnail-scene.json"
AFTER_DARK = "hogwarts-after-dark"
SLEEPING_CAST = "sleeping-cast"
THUMBNAIL_STYLES = (AFTER_DARK, SLEEPING_CAST)
AFTER_DARK_LETTERING = CONFIG / "thumbnail-references/hogwarts-after-dark-lettering-8h.png"
AFTER_DARK_REFERENCE_HOOK = "Stories to Fall Asleep To"
AFTER_DARK_REFERENCE_DETAILS = "8+ Hours • Soft Voice"


def thumbnail_style(category):
    return AFTER_DARK if category == "wizard" else SLEEPING_CAST


def after_dark_prompt(brand, seed, scene=None):
    scenes = brand["hogwarts_after_dark"]["scenes"]
    return render_prompt("hogwarts-after-dark", scene=scene or random.Random(seed).choice(scenes))


def artwork_prompt(franchise):
    characters = franchise.get("characters", {})
    framing = franchise.get("framing", "room")
    if framing == "room":
        cast = " and ".join(f"{name} ({look})" for name, look in characters.items())
        return render_prompt("branded-artwork", cast=cast or "two companions", **franchise)
    if framing == "overhead":
        location = franchise["location"]
        opening = ("Sleeping at Hogwarts, seen from just above a cushion." if "hogwarts" in location.lower()
                   else "Two sleepers seen from just above a cushion.")
        cast = ", and ".join(f"{name}, with {look}" for name, look in characters.items())
        scene = franchise["scene"].strip().rstrip(".")
        if not scene:
            raise ValueError("Thumbnail scene must contain a visual cue")
        return render_prompt("branded-artwork-overhead", opening=opening, cast=cast or "two companions",
                             location=location, scene=f"{scene[0].upper()}{scene[1:]}.")
    raise ValueError("Thumbnail framing must be room or overhead")


def now():
    return datetime.now(timezone.utc).isoformat()


def history(path=None):
    path = path or HISTORY
    return read_json(path) if path.exists() else []


def publish_metadata(folder, receipt, youtube_status, path=None):
    """Record only an acknowledged, non-private YouTube upload with its thumbnail."""
    metadata = folder / "branded-metadata.json"
    if (not metadata.exists() or not receipt.get("thumbnail_set")
            or youtube_status["privacyStatus"] not in {"public", "unlisted"}
            or youtube_status["uploadStatus"] not in {"uploaded", "processed"}):
        return
    path = path or HISTORY
    entry = read_json(metadata)
    entry.update(video_id=receipt["video_id"], visibility=youtube_status["privacyStatus"], published_at=now())
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path.with_suffix(".sqlite3"), timeout=30)) as db, db:
        db.execute("BEGIN EXCLUSIVE")
        rows = history(path)
        if not any(row["video_id"] == entry["video_id"] for row in rows):
            write_json(path, [*rows, entry])


def select(pool, franchise, seed, published):
    """Pick one theme, then rotate its fields away from recent publications."""
    rng = random.Random(seed)
    recent = published[-8:]
    themes = sorted(pool)
    alternatives = [theme for theme in themes if not recent or theme != recent[-1]["theme"]]
    counts = {theme: sum(row["theme"] == theme for row in recent) for theme in alternatives or themes}
    theme = rng.choice([theme for theme in counts if counts[theme] == min(counts.values())])
    group = pool[theme]
    choices = []
    for field, values in zip(FIELDS, (group["hooks"], group["titles"], sorted(group["intros"]))):
        ordered = sorted(values)
        previous = [row[field] for row in reversed(recent) if row["theme"] == theme]
        fresh = [value for value in ordered if value not in previous]
        choices.append(rng.choice(fresh or [value for value in ordered if value not in previous[:1]] or ordered))
    # If the independent selections repeat a combination, keep as many as possible.
    used = {tuple(row[field] for field in FIELDS) for row in recent if row["theme"] == theme}
    if tuple(choices) in used:
        pools = (group["hooks"], group["titles"], group["intros"])
        variants = [values for values in product(*(sorted(pool) for pool in pools)) if values not in used]
        if variants:
            distances = [sum(a != b for a, b in zip(choices, values)) for values in variants]
            choices = rng.choice([values for values, distance in zip(variants, distances)
                                  if distance == min(distances)])
    hook, template, intro_id = choices
    title = template.format(**franchise)
    if not 3 <= len(hook.split()) <= 6 or franchise["franchise"] not in title or len(title) > 100:
        raise ValueError(f"Invalid thumbnail hook or YouTube title: {hook!r}, {title!r}")
    return {"theme": theme, "hook": hook, "title_template": template, "title": title,
            "intro_id": intro_id, "intro": group["intros"][intro_id].format(**franchise)}


def export_libraries(folder, pool):
    intros = ["# Spoken intro library", "", "The pipeline substitutes the configured story location for `{location}`."]
    metadata = ["# Title and thumbnail library", "", "The pipeline substitutes the official franchise name for `{franchise}`."]
    for theme, group in pool.items():
        heading = ["", f"## {theme.title()}", ""]
        intros.extend(heading)
        metadata.extend(heading)
        for key, body in group["intros"].items():
            intros.extend([f"### {key}", "", body, ""])
        for heading, values in (("Thumbnail hooks", group["hooks"]), ("Video titles", group["titles"])):
            metadata.extend([f"### {heading}", "", *(f"- {value}" for value in values), ""])
    write(folder / "all_intros.md", "\n".join(intros))
    write(folder / "metadata_library.md", "\n".join(metadata))


def font(brand, family, size, weight=700):
    face = ImageFont.truetype(str(ROOT / brand[family]), size)
    if weight is not None:
        face.set_variation_by_axes([weight])
    return face


def artwork(source, size):
    with Image.open(source) as image:
        return ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"), size, Image.Resampling.LANCZOS)


def save_png(image, path, overlay):
    metadata = PngImagePlugin.PngInfo()
    for key, value in overlay.items():
        metadata.add_text(key, value)
    pending = path.with_name(f".{uuid4().hex}.png")
    try:
        image.save(pending, pnginfo=metadata)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def moon(draw, x, y, size, gold, background):
    draw.ellipse((x, y, x + size, y + size), fill=gold)
    draw.ellipse((x + size * .36, y - 2, x + size + 4, y + size * .77), fill=background)


def gilded_text(image, draw, position, text, face, shadow):
    left, top, right, bottom = draw.textbbox(position, text, font=face, anchor="mt", stroke_width=3)
    width, height = right - left, bottom - top
    rise = round(width * .045)
    mask = Image.new("L", (width, height + rise))
    x, y = position
    ImageDraw.Draw(mask).text((x - left, y - top), text, font=face, anchor="mt", fill=255)

    # Lower the ends with a quadratic curve and keep the line centered vertically.
    mesh = []
    for start in range(0, width, 8):
        end = min(start + 8, width)
        start_drop = rise * (2 * start / width - 1) ** 2
        end_drop = rise * (2 * end / width - 1) ** 2
        mesh.append(((start, 0, end, mask.height),
                     (start, -start_drop, start, mask.height - start_drop,
                      end, mask.height - end_drop, end, -end_drop)))
    mask = mask.transform(mask.size, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC)
    top -= rise // 2

    gold = ImageOps.colorize(Image.linear_gradient("L"), "#FFF0B4", "#B67B2D", mid="#E8B75B")
    image.paste(shadow, (left, top + 3, right, top + 3 + mask.height), mask.filter(ImageFilter.MaxFilter(7)))
    image.paste(gold.resize(mask.size, Image.Resampling.BILINEAR), (left, top), mask)
    return top + mask.getbbox()[3]


def after_dark_lettering(image, brand, hook, details):
    config = brand["hogwarts_after_dark"]
    center, width = config["text_center"], config["text_width"]
    shadow = brand["colors"]["midnight"]
    with Image.open(AFTER_DARK_LETTERING) as source:
        lettering = source.resize(image.size, Image.Resampling.LANCZOS) if source.size != image.size else source.copy()
    draw = ImageDraw.Draw(lettering)
    for text, reference, bounds, ceiling, fill in (
        (hook, AFTER_DARK_REFERENCE_HOOK, (327, 386), 55, "#F6E8CA"),
        (details, AFTER_DARK_REFERENCE_DETAILS, (420, 469), 43, "#F4C776"),
    ):
        if text == reference:
            continue
        top, bottom = bounds
        lettering.paste((0, 0, 0, 0), (0, top, lettering.width, bottom))
        for size in range(ceiling, 26, -1):
            face = font(brand, "hook_font", size)
            left, text_top, right, text_bottom = face.getbbox(text, anchor="mt", stroke_width=2)
            if right - left <= width and text_bottom - text_top <= bottom - top:
                break
        else:
            raise ValueError(f"Thumbnail line does not fit: {text}")
        draw.text((center, top + 3 - text_top), text, font=face, anchor="mt", fill=fill,
                  stroke_width=2, stroke_fill=shadow)
    image.paste(lettering, (0, 0), lettering)


def thumbnail(source, output, brand, hook, franchise, *, inset=False, hook_first=False,
              style=SLEEPING_CAST, details=None):
    config = brand["thumbnail"]
    colors = brand["colors"]
    width, height = config["size"]
    image = artwork(source, (width, height))
    if inset:
        scene = image
        image = scene.filter(ImageFilter.GaussianBlur(65))
        picture_width = width * 3 // 5
        picture = artwork(source, (picture_width, height * 4 // 5))
        mask = Image.new("L", picture.size)
        ImageDraw.Draw(mask).rectangle((35, 45, mask.width - 1, mask.height - 45), fill=255)
        image.paste(picture, (width - picture_width, height // 10), mask.filter(ImageFilter.GaussianBlur(36)))
    shade = brand["hogwarts_after_dark"] if style == AFTER_DARK else config
    shade_end = shade["shade_end"]
    shade_opacity = shade.get("shade_opacity", 227)
    alpha = Image.new("L", (width, 1))
    alpha.putdata([int(shade_opacity * max(0, 1 - (x / shade_end) ** 3)) for x in range(width)])
    image.paste(colors["midnight"], (0, 0, width, height), alpha.resize((width, height)))
    if style == AFTER_DARK:
        details = details or shade["details"]
        after_dark_lettering(image, brand, hook, details)
        overlay = {"hook": hook, "franchise": franchise, "brand": brand["name"], "voice": "soft voice",
                   "headline": " ".join(shade["title_lines"]), "subheading": hook, "subtitle": details}
        save_png(image, output, overlay)
        return overlay
    draw = ImageDraw.Draw(image)
    left, max_width = config["text_left"], config["text_width"]
    center = left + max_width // 2
    headline, subheading = (hook, franchise) if hook_first else (franchise, hook)
    words = headline.split()
    wraps = [[headline], *[[" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))]]
    family, weight = ("thumbnail_font", None) if "thumbnail_font" in brand else ("hook_font", 700)
    largest, smallest = config.get("title_sizes", (144, 44))
    for size in range(largest, smallest - 1, -1):
        face = font(brand, family, size, weight)
        lines = min(wraps, key=lambda lines: max(face.getlength(line) for line in lines))
        if max(face.getlength(line) for line in lines) <= max_width - 12:
            break
    else:
        raise ValueError(f"Headline does not fit the reserved area: {headline}")
    line_spacing = int(size * .88)
    top = 238 - len(lines) * line_spacing // 2
    for index, line in enumerate(lines):
        bottom = gilded_text(image, draw, (center, top + index * line_spacing), line, face, colors["midnight"])
    for size in range(43, 21, -1):
        subheading_face = font(brand, "hook_font", size)
        if subheading_face.getlength(subheading) <= max_width - 12:
            break
    else:
        raise ValueError(f"Subheading does not fit the reserved area: {subheading}")
    subheading_position = (center, bottom + 17)
    draw.text(subheading_position, subheading, font=subheading_face, anchor="mt", fill=colors["parchment"],
              stroke_width=2, stroke_fill=colors["midnight"])
    y = draw.textbbox(subheading_position, subheading, font=subheading_face, anchor="mt")[3] + 21
    gold = colors["gold"]
    draw.line((left + 42, y, center - 23, y), fill=gold, width=2)
    draw.line((center + 23, y, left + max_width - 42, y), fill=gold, width=2)
    star = ((0, -14), (3, -3), (11, 0), (3, 3), (0, 14), (-3, 3), (-11, 0), (-3, -3))
    draw.polygon([(center + x, y + dy) for x, dy in star], fill=gold)
    voice = config.get("voice_label", "soft voice").lower()
    story_label = "sleep stories | "
    subtitle = story_label + voice
    for size in range(34, 17, -1):
        label = font(brand, "hook_font", size)
        story_width = label.getlength(story_label)
        subtitle_width = story_width + label.getlength(voice)
        if subtitle_width <= max_width - 8:
            break
    else:
        raise ValueError(f"Subtitle does not fit the reserved area: {subtitle}")
    x = center - subtitle_width / 2
    draw.text((x, y + 22), story_label, font=label, anchor="la", fill=colors["parchment"],
              stroke_width=1, stroke_fill=colors["midnight"])
    draw.text((x + story_width, y + 22), voice, font=label, anchor="la", fill="#F8CE7C",
              stroke_width=1, stroke_fill=colors["midnight"])
    overlay = {"hook": hook, "franchise": franchise, "brand": brand["name"], "voice": voice,
               "headline": headline, "subheading": subheading, "subtitle": subtitle}
    save_png(image, output, overlay)
    return overlay


def banner(output, brand, source=None):
    settings = brand["banner"]
    width, height = settings["size"]
    source = source or ROOT / settings["artwork"]
    image = artwork(source, (width, height)).convert("RGBA")
    image = Image.alpha_composite(image, Image.new("RGBA", image.size, (*ImageColor.getrgb(brand["colors"]["midnight"]), 85)))
    colors = brand["colors"]
    center, middle = width // 2, height // 2
    safe_width, safe_height = settings["safe_area"]
    panel = (center - safe_width // 2 + 38, middle - safe_height // 2 + 35,
             center + safe_width // 2 - 38, middle + safe_height // 2 - 35)
    overlay = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(panel, radius=26, fill=(*ImageColor.getrgb(colors["midnight"]), 225),
                           outline=colors["gold"], width=2)
    image = Image.alpha_composite(image, overlay).convert("RGB")
    draw = ImageDraw.Draw(image)
    moon(draw, center - 28, middle - 143, 56, colors["gold"], colors["midnight"])
    name = font(brand, "display_font", settings["name_size"])
    tagline = font(brand, "hook_font", settings["tagline_size"], 600)
    if max(name.getlength(brand["name"]), tagline.getlength(brand["tagline"])) > safe_width - 140:
        raise ValueError("Banner text exceeds the safe area")
    draw.text((center, middle - 5), brand["name"], font=name, anchor="mm", fill=colors["parchment"])
    draw.text((center, middle + 88), brand["tagline"], font=tagline, anchor="mm", fill=colors["gold"])
    save_png(image, output, {"brand": brand["name"], "tagline": brand["tagline"]})
