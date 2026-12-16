"""Collection genres and review-time thumbnail headlines."""


def collection_genre(categories, count, *, franchise=None):
    plural = "Stories" if count > 1 else "Story"
    if franchise:
        return f"{franchise['genre']} {plural}"
    if categories == {"wizard"}:
        return f"Harry Potter Sleep {plural}"
    if categories == {"fae"}:
        return f"ACOTAR-Inspired Sleep {plural}"
    return f"{'Fantasy ' if categories == {'wizard', 'fae'} else ''}Sleep {plural}"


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
