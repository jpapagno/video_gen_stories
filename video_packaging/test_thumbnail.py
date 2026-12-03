import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from collection_packaging import plan_thumbnail, write_collection_copy
from pipeline_io import read, write_json
from video_pipeline import set_collection_thumbnail


class ThumbnailTests(unittest.TestCase):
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
            with patch("collection_packaging.packaging_fields",
                       return_value={"headline": "Can’t Sleep?"}):
                plan_thumbnail(folder, stories)
            prompt = read(folder / "thumbnail-prompt.txt")
            self.assertIn("HARRY POTTER", prompt)
            self.assertIn("heavy condensed block serif", prompt)
            self.assertIn("CAN’T SLEEP?", prompt)
            self.assertIn("clearly closed eyes", prompt)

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

    def test_single_story_fae_collection_uses_shared_thumbnail_style(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            stories = [{"title": "The Last Ferry", "category": "fae", "brief": "A moonlit ferry trip."}]
            with patch("collection_packaging.packaging_fields", return_value={"headline": "Fall asleep"}):
                plan_thumbnail(folder, stories)
            prompt = read(folder / "thumbnail-prompt.txt")
            self.assertIn("ACOTAR-INSPIRED SLEEP STORY", prompt)
            self.assertIn("heavy condensed block serif", prompt)
            self.assertIn("FALL ASLEEP", prompt)
            self.assertIn("clearly closed eyes", prompt)
