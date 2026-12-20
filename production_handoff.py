"""A Git-backed FIFO of drafts and claim receipts for video production."""

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from pipeline_io import read_json, write_json


BATCH_SIZE = 8
STOCK = 32
BRANCH = "refs/heads/main"
BUCKET = "harry-potter"
COVERS = "thumbnails-iconic"
LEGACY_COVERS = "thumbnails"


def git(folder, *args, check=True):
    result = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=120)
    if check and result.returncode:
        raise ValueError(result.stderr.decode("utf-8", errors="replace").strip()
                         or f"Git {args[0]} failed")
    return result


@dataclass
class Checkout:
    folder: Path
    revision: str | None

    def files(self, directory, pattern="*.json"):
        return sorted((self.folder / BUCKET / directory).glob(pattern))

    def path(self, directory, filename):
        return self.folder / BUCKET / directory / filename

    def save(self, directory, filename, data):
        path = self.path(directory, filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, data)

    def claims(self):
        return [(path, read_json(path)) for path in self.files("claims")]


class Queue:
    def __init__(self, remote):
        self.remote = remote

    def __enter__(self):
        self.temp = TemporaryDirectory(prefix="story-handoff-")
        self.folder = Path(self.temp.name)
        try:
            git(self.folder, "clone", "--quiet", "--no-checkout", "--", self.remote, ".")
        except BaseException:
            self.temp.cleanup()
            raise
        return self

    def __exit__(self, *exc):
        self.temp.cleanup()

    def transaction(self, action, message=None):
        """Apply an update to the latest main with a normal, fast-forward-only push."""
        folder = self.folder
        for _ in range(5):
            git(folder, "fetch", "--quiet", "--prune", "origin")
            tip = git(folder, "rev-parse", "--verify", "refs/remotes/origin/main", check=False)
            revision = tip.stdout.decode().strip() if tip.returncode == 0 else None
            if revision:
                git(folder, "checkout", "--force", "--quiet", "--detach", revision)
            elif (git(folder, "for-each-ref", "refs/remotes/origin").stdout
                  or git(folder, "rev-parse", "--verify", "HEAD", check=False).returncode == 0):
                raise ValueError("The handoff repository must use a main branch")
            result = action(Checkout(folder, revision))
            if not message or not git(folder, "status", "--porcelain").stdout:
                return result
            git(folder, "add", "--", BUCKET)
            git(folder, "-c", "user.name=Sleepy Story Keeper Pipeline",
                "-c", "user.email=story-handoff@localhost", "commit", "--quiet", "-m", message)
            push = git(folder, "push", "origin", f"HEAD:{BRANCH}", check=False)
            if push.returncode == 0:
                return result
            remote = git(folder, "ls-remote", "origin", BRANCH).stdout.split()
            if (remote[0].decode() if remote else None) == revision:
                raise ValueError(push.stderr.decode("utf-8", errors="replace").strip())
        raise ValueError("The handoff queue kept changing. Run the command again.")


def inventory(checkout):
    stories = [read_json(path) for path in checkout.files("stories")]
    covers = checkout.files(COVERS, "*.jpg")
    claims = [claim for _, claim in checkout.claims()]
    return stories, covers, claims


def batch_available(checkout, worker):
    if any(claim["worker"] == worker and claim["state"] == "claimed" for _, claim in checkout.claims()):
        return True
    return (len(checkout.files("stories")) >= BATCH_SIZE
            and bool(checkout.files(COVERS, "*.jpg")))


def enqueue(checkout, item_id, *, draft=None, cover=None):
    if draft is not None:
        path = checkout.path("stories", f"{item_id}.json")
        if (path.exists() or len(checkout.files("stories")) >= STOCK
                or any(item_id in claim["stories"] for _, claim in checkout.claims())):
            return
        checkout.save("stories", path.name, draft)
    else:
        path = checkout.path(COVERS, f"{item_id}.jpg")
        if (path.exists() or len(checkout.files(COVERS, "*.jpg")) >= STOCK // BATCH_SIZE
                or any(item_id == claim["thumbnail"] for _, claim in checkout.claims())):
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(cover)


def claim_batch(checkout, worker, publish, now):
    for path, claim in checkout.claims():
        if claim["worker"] == worker and claim["state"] == "claimed":
            return {**claim, "id": path.stem}
    stories = checkout.files("stories")[:BATCH_SIZE]
    covers = checkout.files(COVERS, "*.jpg")
    if len(stories) < BATCH_SIZE or not covers:
        return None
    batch_id = f"handoff-{uuid4().hex}"
    claim = {"worker": worker, "state": "claimed", "claimed_at": now, "publish": publish,
             "source": checkout.revision, "stories": [path.stem for path in stories],
             "drafts": [{key: data[key] for key in ("title", "concept")}
                        for data in map(read_json, stories)],
             "thumbnail": covers[0].stem, "thumbnail_queue": COVERS}
    checkout.save("claims", f"{batch_id}.json", claim)
    for path in [*stories, covers[0]]:
        path.unlink()
    return {**claim, "id": batch_id}


def restore_batch(checkout, batch, folder):
    """Read the claimed inputs from the parent revision that still contains them."""
    revision = batch["source"]
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise ValueError("Invalid source revision in handoff claim")
    paths = [
        (f"{BUCKET}/stories/{story_id}.json", folder / f"input-{index:02}.json")
        for index, story_id in enumerate(batch["stories"], 1)
    ]
    cover_queue = batch.get("thumbnail_queue", LEGACY_COVERS)
    if cover_queue not in (COVERS, LEGACY_COVERS):
        raise ValueError("Invalid thumbnail directory in handoff claim")
    paths.append((f"{BUCKET}/{cover_queue}/{batch['thumbnail']}.jpg", folder / "thumbnail.jpg"))
    for source, destination in paths:
        if not destination.is_file():
            data = git(checkout.folder, "show", f"{revision}:{source}").stdout
            temporary = destination.with_suffix(".partial")
            temporary.write_bytes(data)
            temporary.replace(destination)


def complete_batch(checkout, batch, result, now):
    name = f"{batch['id']}.json"
    saved = read_json(checkout.path("claims", name))
    if saved["state"] == "completed":
        return
    checkout.save("claims", name, {**saved, "state": "completed", "completed_at": now, **result})
