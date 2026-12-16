"""Persistent first-in, first-out inventory of Hogwarts After Dark covers."""
from contextlib import closing, contextmanager
from pathlib import Path
import secrets
import sqlite3

from pipeline_io import RUNS, read_json
from video_packaging import branding


class ThumbnailBank:
    def __init__(self, root=RUNS / "thumbnail-bank"):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "queue.sqlite3"
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS covers (
                id INTEGER PRIMARY KEY,
                seed INTEGER NOT NULL UNIQUE,
                scene TEXT NOT NULL,
                request_id TEXT UNIQUE
            )""")

    @contextmanager
    def connection(self, path=None):
        try:
            with closing(sqlite3.connect(path or self.database, timeout=900)) as db, db:
                db.row_factory = sqlite3.Row
                yield db
        except sqlite3.Error as error:
            raise RuntimeError(f"Thumbnail bank database error in {self.root}: {error}") from error

    @contextmanager
    def generation_lock(self):
        # Keep model work outside the inventory transaction so existing stock is available during refill.
        with self.connection(self.root / "generator.sqlite3") as db:
            db.execute("BEGIN IMMEDIATE")
            yield

    def entry(self, row):
        folder = self.root / f"{row['id']:06d}"
        return {**dict(row), "thumbnail": str(folder / "thumbnail-candidate.jpg"),
                "phone": str(folder / "thumbnail-phone.jpg"), "artwork": str(folder / "thumbnail-artwork.png"),
                "prompt": str(folder / "thumbnail-source-prompt.txt")}

    def status(self):
        with self.connection() as db:
            rows = db.execute("SELECT * FROM covers ORDER BY id").fetchall()
        entries = [self.entry(row) for row in rows]
        unused = sum(entry["request_id"] is None for entry in entries)
        return {"folder": str(self.root), "unused": unused, "assigned": len(entries) - unused, "covers": entries}

    def get(self, request_id, *, render=None):
        """Assign the oldest unused cover, or render one when the queue is empty."""
        if not request_id.strip():
            raise ValueError("A stable thumbnail request ID is required")
        cover = self.assign(request_id)
        if cover is not None:
            return cover
        with self.generation_lock():
            return self.assign(request_id) or self.generate(render, request_id=request_id)

    def assign(self, request_id):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM covers WHERE request_id = ?", (request_id,)).fetchone()
            if row is None:
                row = db.execute("SELECT * FROM covers WHERE request_id IS NULL ORDER BY id LIMIT 1").fetchone()
                if row is None:
                    return None
            result = self.entry(row)
            self.check_files(result)
            if row["request_id"] is None:
                db.execute("UPDATE covers SET request_id = ? WHERE id = ?", (request_id, row["id"]))
            return {**result, "request_id": request_id}

    @staticmethod
    def check_files(entry):
        for field in ("thumbnail", "phone", "artwork", "prompt"):
            if not Path(entry[field]).is_file():
                raise FileNotFoundError(f"Thumbnail bank item {entry['id']} is missing {entry[field]}")

    def fill(self, count=10, *, render=None):
        """Yield each new cover after it reaches the end of the unused queue."""
        if count < 1:
            raise ValueError("Unused target must be positive")
        while True:
            with self.generation_lock():
                with self.connection() as db:
                    unused = db.execute("SELECT COUNT(*) FROM covers WHERE request_id IS NULL").fetchone()[0]
                if unused >= count:
                    return
                result = self.generate(render)
            yield result

    def generate(self, render, *, request_id=None):
        if render is None:
            from video_pipeline import render_bank_cover

            render = render_bank_cover
        with self.connection() as db:
            number = db.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM covers").fetchone()[0]
        seed = secrets.randbits(63)
        scenes = read_json(branding.CONFIG / "brand.json")["hogwarts_after_dark"]["scenes"]
        scene = scenes[(number - 1) % len(scenes)]
        folder = self.root / f"{number:06d}"
        folder.mkdir(exist_ok=True)
        render(folder, scene, seed)
        entry = self.entry({"id": number, "seed": seed, "scene": scene, "request_id": request_id})
        self.check_files(entry)
        with self.connection() as db:
            db.execute("INSERT INTO covers (id, seed, scene, request_id) VALUES (?, ?, ?, ?)",
                       (number, seed, scene, request_id))
        return entry
