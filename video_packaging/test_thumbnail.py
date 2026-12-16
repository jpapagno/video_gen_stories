import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from PIL import Image

from collection_packaging import plan_thumbnail, write_collection_copy
from pipeline_io import read, read_json, write, write_json
from video_packaging import krea
from video_packaging.branding import AFTER_DARK, THUMBNAIL_LAYOUT
from video_packaging.thumbnail_bank import ThumbnailBank
from video_pipeline import main, set_collection_thumbnail, thumbnail_review_status


class ThumbnailTests(unittest.TestCase):
    @staticmethod
    def write_bank_fixture(folder, _scene, _seed):
        for name in ("thumbnail-candidate.jpg", "thumbnail-phone.jpg", "thumbnail-artwork.png",
                     "thumbnail-source-prompt.txt"):
            write(folder / name, "fixture")

    def test_thumbnail_queue_assigns_fifo_and_generates_when_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            bank = ThumbnailBank(directory)
            render = self.write_bank_fixture
            self.assertEqual([item["id"] for item in bank.fill(2, render=render)], [1, 2])
            self.assertEqual(list(bank.fill(2, render=render)), [])
            first = bank.get("first", render=render)
            self.assertEqual(first["id"], 1)
            self.assertEqual(ThumbnailBank(directory).get("first", render=render), first)
            self.assertEqual(bank.get("second", render=render)["id"], 2)
            self.assertEqual(bank.get("third", render=render)["id"], 3)
            status = bank.status()
            self.assertEqual((status["unused"], status["assigned"]), (0, 3))

    def test_thumbnail_queue_can_assign_existing_stock_during_refill(self):
        with tempfile.TemporaryDirectory() as directory:
            bank = ThumbnailBank(directory)
            list(bank.fill(1, render=self.write_bank_fixture))
            started, ready = Event(), Event()

            def slow_render(*args):
                started.set()
                self.assertTrue(ready.wait(5))
                self.write_bank_fixture(*args)

            with ThreadPoolExecutor(max_workers=2) as pool:
                refill = pool.submit(lambda: list(bank.fill(1 + 1, render=slow_render)))
                try:
                    self.assertTrue(started.wait(5))
                    self.assertEqual(pool.submit(bank.get, "while-refilling").result(timeout=3)["id"], 1)
                finally:
                    ready.set()
                self.assertEqual([item["id"] for item in refill.result(timeout=5)], [2, 3])

    def test_fae_sleep_extension_updates_the_saved_title(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            stories = [{"title": f"Story {index}", "category": "fae"} for index in range(8)]
            write_json(folder / "packaging.json", {
                "title": "Old title", "opening": "Settle in.", "synopsis": "Eight gentle evenings.",
            })
            write_collection_copy(folder, stories, {"duration_seconds": 14000, "chapters": []})
            base = "8 Original ACOTAR-INSPIRED Sleep Stories"
            self.assertEqual(read(folder / "title.txt"), base)
            write_collection_copy(folder, stories, {
                "duration_seconds": 28800, "sleep_music_start_seconds": 14000, "chapters": [],
            })
            self.assertEqual(read(folder / "title.txt"), f"{base} | 4 hours+ Sleep Music")

    def test_collection_attachment_uses_approved_hook_and_genre_in_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            stories = [{"title": "The Observatory", "category": "wizard"},
                       {"title": "The Quiet Stair", "category": "wizard"}]
            write(folder / "thumbnail-prompt.txt", "Legacy CAN’T SLEEP? thumbnail prompt")
            plan_thumbnail(folder, stories)
            prompt = read(folder / "thumbnail-prompt.txt")
            layout = read_json(folder / THUMBNAIL_LAYOUT)
            self.assertEqual(layout["franchise"], "Harry Potter")
            self.assertEqual(layout["hook"], read(folder / "thumbnail_text.txt"))
            self.assertEqual(layout["style"], AFTER_DARK)
            self.assertIn("Hogwarts after everyone has gone to sleep", prompt)
            self.assertNotIn("CAN’T SLEEP?", prompt)

            write_json(folder / "status.json", {"state": "awaiting_thumbnail"})
            source = folder / "image.png"
            Image.new("RGB", (1600, 960), "#002244").save(source)
            set_collection_thumbnail(folder, source, headline="Still Awake After Ten Minutes?")
            self.assertEqual(read(folder / "thumbnail_text.txt"), "STILL AWAKE AFTER TEN MINUTES?")
            with Image.open(folder / "thumbnail.jpg") as attached:
                self.assertEqual(attached.size, (1280, 720))

            with patch("collection_packaging.packaging_fields", return_value={
                "opening": "Come in from the rain.",
                "synopsis": "Two quiet nights at the castle.",
            }) as model:
                write_collection_copy(folder, stories, {"duration_seconds": 3600, "chapters": []})
            self.assertIn("STILL AWAKE AFTER TEN MINUTES?", model.call_args.args[2])
            self.assertEqual(read(folder / "title.txt"), "2 Original HARRY POTTER Sleep Stories")

    def test_scenic_collection_generation_and_import_share_the_lettering(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            collection = folder / "collection"
            collection.mkdir()
            plan_thumbnail(collection, [{"title": "The Bridge", "category": "wizard"}])

            def generate(command, _log):
                Image.new("RGB", (1280, 720), "#1b2436").save(command[3])

            with patch("video_pipeline.run_command", side_effect=generate) as krea:
                status = thumbnail_review_status(collection)
            krea.assert_called_once()
            self.assertEqual(status["thumbnail_visual_review"], "manual")
            artwork = collection / "thumbnail-artwork.png"
            output = folder / "relettered"
            with patch("video_pipeline.run_command") as krea:
                main(["generate-thumbnail", "--output", str(output), "--background", str(artwork),
                      "--hook", "The Snowlit Bridge", "--details", "8 Hours • Soft Voice"])
            krea.assert_not_called()
            generation = read_json(output / "thumbnail-generation.json")
            self.assertEqual(generation["model"], "import")
            self.assertEqual(generation["overlay"]["headline"], "Hogwarts After Dark")
            self.assertEqual(generation["overlay"]["subheading"], "The Snowlit Bridge")
            self.assertEqual(generation["overlay"]["subtitle"], "8 Hours • Soft Voice")
            with Image.open(output / "thumbnail-phone.jpg") as phone:
                self.assertEqual(phone.size, (320, 180))

    def test_krea_retries_the_same_graph_after_host_buffer_failure(self):
        with (patch.object(Path, "is_file", return_value=True),
              patch.object(krea, "render_workflow", side_effect=[RuntimeError("hostbuf_file_reader_read failed"), None])
              as render):
            krea.render("Moonlit castle", Path("output.png"), 137)
        first, retry = render.call_args_list
        self.assertEqual(first.args, retry.args)
        self.assertEqual(first.kwargs, {})
        self.assertEqual(retry.kwargs, {"disable_dynamic_vram": True})

    def test_single_story_fae_collection_uses_shared_thumbnail_style(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            stories = [{"title": "The Last Ferry", "category": "fae", "brief": "A moonlit ferry trip."}]
            with patch("collection_packaging.packaging_fields", return_value={
                "location": "a quiet Velaris ferry cabin", "cue": "A lantern glows against a moonlit porthole.",
            }):
                plan_thumbnail(folder, stories)
            prompt = read(folder / "thumbnail-prompt.txt")
            layout = read_json(folder / THUMBNAIL_LAYOUT)
            self.assertEqual(layout["franchise"], "A Court of Thorns and Roses")
            self.assertIn("a quiet Velaris ferry cabin", prompt)
            self.assertIn("moonlit porthole", prompt)
            self.assertNotIn("A moonlit ferry trip.", prompt)
            self.assertNotIn(layout["hook"], prompt)
            self.assertIn("eyes are fully closed", prompt)
