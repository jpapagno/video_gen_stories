"""Rotate bedtime hooks locally without changing the first story's title."""

import re
from datetime import datetime, timezone

from pipeline_io import ROOT, read, read_json, write_json


TEMPLATE_FILE = ROOT / "config/production_titles.txt"
MAX_LENGTH = 100


def hook_id(template):
    return " ".join(re.findall(r"[\w]+(?:['’][\w]+)?", template.split("{story}")[0].casefold())[:3])


def templates():
    return read(TEMPLATE_FILE).splitlines()


def format_title(template, story):
    title = template.format(story=story)
    if len(title) <= MAX_LENGTH:
        return title
    # Keep the hook and complete story name when the optional ending won't fit.
    title = template.split("{story}")[0] + story
    return title if len(title) <= MAX_LENGTH else None


def choose_title(folder, report, story):
    """Prefer unused hooks, then the least recently selected eligible hook.

    A run reserves its hook in its manifest before writing upload metadata.
    The rotation covers standalone and handoff runs on this machine.
    """
    if "title_selection" in report:
        return report["title_selection"]["title"]
    # Existing packages, especially interrupted uploads, must keep their metadata.
    existing = folder / "title.txt"
    if existing.is_file():
        return read(existing)

    last_used = {}
    for pattern in ("production-*/manifest.json", "handoff-*/manifest.json"):
        for path in folder.parent.glob(pattern):
            if path.parent == folder:
                continue
            saved = read_json(path).get("title_selection")
            if saved:
                key = saved["hook_id"]
                last_used[key] = max(last_used.get(key, ""), saved["selected_at"])

    eligible = [(hook_id(template), title) for template in templates()
                if (title := format_title(template, story)) is not None]
    if not eligible:
        raise ValueError("No title hook fits the complete story title")
    key, title = min(eligible, key=lambda item: last_used.get(item[0], ""))
    report["title_selection"] = {"hook_id": key, "title": title,
                                 "selected_at": datetime.now(timezone.utc).isoformat()}
    write_json(folder / "manifest.json", report)
    return title
