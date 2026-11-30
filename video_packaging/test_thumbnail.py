import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from collection_packaging import plan_thumbnail, write_collection_copy
from pipeline_io import read, write, write_json
from video_pipeline import packaging, set_collection_thumbnail


class ThumbnailTests(unittest.TestCase):
    def test_fae_sleep_extension_updates_the_saved_title(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            stories = [{"title": f"Story {index}", "category": "fae"} for index in range(8)]
            write_json(folder / "packaging.json", {
                "title": "Old title", "opening": "Settle in.", "synopsis": "Eight gentle evenings.",
            })
            write_collection_copy(folder, stories, {"duration_seconds": 14000, "chapters": []})
            base = "8 Gentle Fae Bedtime Stories | ACOTAR-Inspired Sleep Stories"
            self.assertEqual(read(folder / "title.txt"), base)
            write_collection_copy(folder, stories, {
                "duration_seconds": 28800, "sleep_music_start_seconds": 14000, "chapters": [],
            })
            self.assertEqual(read(folder / "title.txt"), f"{base} | 8 Hours")

    def test_collection_attachment_uses_approved_hook_and_genre_in_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            stories = [{"title": "The Observatory", "category": "wizard"},
                       {"title": "The Quiet Stair", "category": "wizard"}]
            with patch("collection_packaging.packaging_fields",
                       return_value={"headline": "Can You Stay Awake?"}):
                plan_thumbnail(folder, stories)
            prompt = read(folder / "thumbnail-prompt.txt")
            self.assertIn("HARRY POTTER", prompt)
            self.assertIn("Anton-style", prompt)
            self.assertIn("CAN YOU STAY AWAKE?", prompt)

            write_json(folder / "status.json", {"state": "awaiting_thumbnail"})
            source = folder / "image.png"
            Image.new("RGB", (1600, 960), "#002244").save(source)
            set_collection_thumbnail(folder, source, headline="Still Awake After Ten Minutes?")
            self.assertEqual(read(folder / "thumbnail_text.txt"), "STILL AWAKE AFTER TEN MINUTES?")
            with Image.open(folder / "thumbnail.jpg") as attached:
                self.assertEqual(attached.size, (1280, 720))

            with patch("collection_packaging.packaging_fields", return_value={
                "title": "The Castle After the Rain", "opening": "Come in from the rain.",
                "synopsis": "Two quiet nights at the castle.",
            }) as model:
                write_collection_copy(folder, stories, {"duration_seconds": 3600, "chapters": []})
            self.assertIn("STILL AWAKE AFTER TEN MINUTES?", model.call_args.args[2])
            self.assertEqual(read(folder / "title.txt"), "The Castle After the Rain | Harry Potter Sleep Stories")

    def test_standalone_fae_thumbnail_and_video_title_use_same_genre(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            write(folder / "story.txt", "The Last Ferry\n\nThe lantern lit the water.")
            run = {"category": "fae", "brief": "A moonlit ferry trip."}
            category = {"packaging_direction": "A quiet fae story."}
            with patch("video_pipeline.packaging_fields", return_value={
                "image_prompt": "Illustrate the ferry.", "thumbnail_text": "Would you take the last ferry?",
            }):
                packaging(folder, run, category)
            prompt = read(folder / "thumbnail-edit-prompt.txt")
            self.assertIn("ACOTAR-INSPIRED SLEEP STORY", prompt)
            self.assertIn("high-contrast display serif", prompt)

            Image.new("RGB", (1280, 720)).save(folder / "thumbnail.jpg")
            with patch("video_pipeline.packaging_fields", return_value={
                "title": "A Boat for the Moon | ACOTAR-Inspired Sleep Story",
                "opening": "Welcome to Lantern Isle.", "experience": "gentle narration.",
                "synopsis": "A quiet ferry trip.", "hashtags": "#Fae #SleepStories #Fantasy",
            }):
                packaging(folder, run, category)
            self.assertEqual(read(folder / "title.txt"), "A Boat for the Moon | ACOTAR-Inspired Sleep Story")
