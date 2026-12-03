"""Shared thumbnail and title direction for SleepyStorykeeper."""

SLEEP_HOOK = (
    "Speak directly to someone who wants to fall asleep. Prefer ‘CAN’T SLEEP?’ or use "
    "another short hook with an unmistakable sleep cue, such as ‘FALL ASLEEP’ or ‘DRIFT OFF’. "
    "Choose words that are immediately readable at phone size. Keep story names and plot details out of the hook."
)

THUMBNAIL_TYPOGRAPHY = (
    "Use a heavy condensed block serif for the hook, with thick strokes that stay clear at phone size. "
    "Put the genre label directly below it in a smaller bold cream serif."
)


def thumbnail_direction(categories, count, *, franchise=None):
    plural = "Stories" if count > 1 else "Story"
    category = next(iter(categories)) if len(categories) == 1 else None
    if franchise:
        genre = f"{franchise['genre']} {plural}"
        label = franchise["thumbnail_label"]
    elif category == "wizard":
        genre = f"Harry Potter Sleep {plural}"
        label = "HARRY POTTER"
    elif category == "fae":
        genre = f"ACOTAR-Inspired Sleep {plural}"
        label = genre.upper()
    else:
        genre = f"{'Fantasy ' if categories == {'wizard', 'fae'} else ''}Sleep {plural}"
        label = genre.upper()
    return genre, label, THUMBNAIL_TYPOGRAPHY, SLEEP_HOOK


def thumbnail_headline(value):
    headline = value.strip().upper()
    if not 2 <= len(headline.split()) <= 9 or len(headline) > 48 or len(headline.splitlines()) != 1:
        raise ValueError("Thumbnail headline must be a single phrase of two to nine words, up to 48 characters")
    return headline


def genre_title(hook, genre):
    hook = " ".join(hook.split())
    if hook.casefold().endswith(f" | {genre.casefold()}"):
        hook = hook[:-len(genre) - len(" | ")]
    elif genre.casefold() in hook.casefold() and len(hook) <= 100:
        return hook
    max_hook = 100 - len(genre) - len(" | ")
    if len(hook) > max_hook:
        hook = hook[:max_hook + 1].rsplit(" ", 1)[0][:max_hook].rstrip(" |–—:,-")
    return f"{hook} | {genre}" if hook else genre
