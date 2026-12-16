from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

import branded_pipeline
import collection_packaging
from branded_assets import acquire_artwork, artwork_prompt, confirm_cast, opening_sample
from pipeline_io import read_json, write, write_json
from video_packaging import branding


class BrandedPipelineTests(unittest.TestCase):
    def setUp(self):
        self.library = read_json(branding.CONFIG / "content.json")
        self.franchise = branded_pipeline.franchise_config("harry_potter")

    def test_seed_and_theme_are_consistent_across_libraries(self):
        for key in read_json(branding.CONFIG / "franchises.json"):
            franchise = branded_pipeline.franchise_config(key)
            for seed in range(30):
                with self.subTest(franchise=key, seed=seed):
                    choice = branding.select(self.library, franchise, seed, [])
                    self.assertEqual(choice, branding.select(self.library, franchise, seed, []))
                    group = self.library[choice["theme"]]
                    self.assertIn(choice["hook"], group["hooks"])
                    self.assertIn(choice["title_template"], group["titles"])
                    self.assertEqual(choice["intro"], group["intros"][choice["intro_id"]].format(**franchise))
                    self.assertIn(franchise["franchise"], choice["title"])
                    self.assertNotIn("{", choice["title"])
                    self.assertNotIn("{", choice["intro"])

    def test_rotation_avoids_recent_theme_and_used_fields(self):
        published = []
        for _ in range(20):
            choice = branding.select(self.library, self.franchise, 42, published)
            if published:
                self.assertNotEqual(choice["theme"], published[-1]["theme"])
            for row in published[-8:]:
                if row["theme"] == choice["theme"]:
                    for field in branding.FIELDS:
                        self.assertNotEqual(choice[field], row[field])
            published.append(choice)

    def test_character_metadata_controls_story_validation_and_prompt(self):
        with patch.object(branded_pipeline, "read_json", return_value={
            "test": {**self.franchise, "characters": {}},
        }):
            with self.assertRaisesRegex(ValueError, "character names"):
                branded_pipeline.franchise_config("test")
        confirm_cast("Ron and Hermione were here.", self.franchise)
        with self.assertRaisesRegex(ValueError, "Hermione Granger"):
            confirm_cast("Only Ron was here.", self.franchise)
        prompt = artwork_prompt(self.franchise)
        self.assertIn("Ron Weasley", prompt)
        self.assertIn("Hermione Granger", prompt)
        self.assertIn("eyes are fully closed", prompt)
        self.assertIn(self.franchise["location"], prompt)

    def test_opening_stops_at_a_real_sentence(self):
        opening = "He sat near the stove. “It’s warm in here,” he said. "
        story = opening + "A clock ticked in a quiet corner of the room and he listened for a spell. " * 8
        excerpt = opening_sample(story, 100)
        self.assertTrue(story.startswith(excerpt))
        self.assertTrue(excerpt.endswith("."))

    def test_resume_reuses_selection_art_and_leaves_history_untouched(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            history_path, output = root / "published.json", root / "preview"
            write_json(history_path, [])
            history_before = history_path.read_bytes()
            source = root / "art.png"
            Image.new("RGB", (1024, 576), "#404050").save(source)
            prompt, story = root / "prompt.txt", root / "story.txt"
            write(prompt, "Illustration fixture")
            write(story, "The Clock\n\nRon adjusted the clock and listened to it. "
                  "Hermione took her place by the window and waited for the rain. " * 6)
            cli = ["--franchise", "harry_potter", "--seed", "42", "--preview", "--story", str(story),
                   "--artwork", str(source), "--artwork-prompt", str(prompt), "--output", str(output)]
            with (patch.object(branding, "HISTORY", history_path),
                  patch.object(branded_pipeline, "preview_audio") as voice, redirect_stdout(io.StringIO())):
                branded_pipeline.main(cli)
                manifest_path = output / "preview_manifest.json"
                before = read_json(manifest_path)
                self.assertEqual(history_before, history_path.read_bytes())
                source.unlink()
                story.unlink()
                prompt.unlink()
                write_json(history_path, [{**before["selection"], "video_id": "another"}])
                branded_pipeline.main(["--resume", str(output)])
                self.assertEqual(read_json(manifest_path), before)
                voice.assert_called_once()
            self.assertNotEqual(history_before, history_path.read_bytes())
            self.assertEqual(len(branding.history(history_path)), 1)
            self.assertEqual(branding.history(history_path)[0]["video_id"], "another")
            self.assertEqual(before["state"], "complete")
            self.assertEqual(before["seed"], 42)
            self.assertEqual(before["settings"]["thumbnail_style"], branding.AFTER_DARK)
            self.assertIn("Photorealistic", before["prompts"]["thumbnail"])
            self.assertIn("thumbnail_artwork.png", before["assets"])
            with Image.open(output / "thumbnail_preview.png") as thumbnail:
                self.assertEqual(thumbnail.size, (1280, 720))
                self.assertEqual(thumbnail.info["hook"], before["selection"]["hook"])
                self.assertEqual(thumbnail.info["franchise"], "Harry Potter")
                self.assertEqual(thumbnail.info["brand"], "Sleepy Story Keeper")
                self.assertEqual(thumbnail.info["voice"], "soft voice")
                self.assertEqual(thumbnail.info["headline"], "Hogwarts After Dark")
                self.assertEqual(thumbnail.info["subtitle"], "Sleep Stories • Soft Voice")
                base = thumbnail.convert("RGB")
            edited = root / "other.png"
            branding.thumbnail(output / "thumbnail_artwork.png", edited, before["brand"],
                               "You Can Rest Now", "The Lord of the Rings")
            with Image.open(edited) as variant:
                self.assertIsNotNone(ImageChops.difference(base.crop((50, 230, 540, 550)),
                                                           variant.crop((50, 230, 540, 550))).getbbox())
            with Image.open(output / "channel_banner.png") as image:
                self.assertEqual(image.size, (2560, 1440))

    def test_confirmed_publication_is_idempotent(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            path = folder / "history.json"
            choice = branding.select(self.library, self.franchise, 42, [])
            write_json(folder / "branded-metadata.json", choice)
            receipt = {"video_id": "test", "thumbnail_set": True}
            for visibility in ("private", "public", "public"):
                branding.publish_metadata(folder, receipt, {
                    "privacyStatus": visibility, "uploadStatus": "processed"}, path)
                self.assertEqual(len(branding.history(path)), int(visibility == "public"))

    def test_programmatic_artwork_cache_and_explicit_regeneration(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            first, second = root / "first", root / "second"
            first.mkdir()
            second.mkdir()
            provider = {"argv": ["renderer", "{prompt}", "{output}"], "model": "fixture",
                        "timeout_seconds": 10, "attempts": 1}

            def manifest():
                return {"assets": {}, "settings": {"artwork_provider": provider},
                        "prompts": {"thumbnail": "Renderable fixture prompt"}}

            def render(command, _log, **kwargs):
                self.assertEqual(Path(command[1]).read_text().strip(), "Renderable fixture prompt")
                self.assertEqual(kwargs["timeout"], 10)
                Image.new("RGB", (1024, 576), "#111B2B").save(command[-1])

            with (patch("branded_assets.RUNS", root), patch("branded_assets.run_command", side_effect=render) as call):
                first_manifest, second_manifest = manifest(), manifest()
                acquire_artwork(first, first_manifest)
                acquire_artwork(second, second_manifest)
                call.assert_called_once()
                self.assertEqual(first_manifest["assets"]["thumbnail_artwork.png"]["sha256"],
                                 second_manifest["assets"]["thumbnail_artwork.png"]["sha256"])
                acquire_artwork(second, second_manifest, regenerate=True)
                self.assertEqual(call.call_count, 2)

    def test_branded_collection_copy_uses_saved_title_without_model(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            choice = branding.select(self.library, self.franchise, 42, [])
            write_json(folder / "branded-metadata.json", {**choice, "franchise": "Harry Potter"})
            stories = [{"title": "The Clock", "category": "wizard"}]
            with patch.object(collection_packaging, "packaging_fields") as model:
                package = collection_packaging.prepare_collection_copy(folder, stories)
                self.assertEqual(package["title"], choice["title"])
                model.assert_not_called()


if __name__ == "__main__":
    unittest.main()
