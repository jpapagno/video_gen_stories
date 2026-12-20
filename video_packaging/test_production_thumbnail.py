from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pipeline_io import read_json
from video_packaging import production_thumbnail as covers


class ProductionThumbnailTests(unittest.TestCase):
    def test_production_and_handoff_reserve_different_scenes(self):
        with TemporaryDirectory() as directory:
            runs = Path(directory)
            production = runs / "production-test"
            handoff = runs / "handoff-desktop" / "test"
            production.mkdir()
            handoff.mkdir(parents=True)
            first = covers.reserve_scene(production, runs, 137)
            second = covers.reserve_scene(handoff, runs, 137)
            self.assertNotEqual(first["scene"], second["scene"])
            self.assertEqual(covers.reserve_scene(production, runs, 42), first)

    def test_rejected_artwork_resumes_with_a_new_seed(self):
        def render(command, log, *, timeout):
            Path(command[3]).write_bytes(b"artwork")

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            with (
                patch.object(covers, "run_command", side_effect=render) as render_one,
                patch.object(covers, "review", return_value={"passed": False, "reasons": ["too dark"]}),
            ):
                with self.assertRaisesRegex(ValueError, "resume to try new seeds"):
                    covers.generate_artwork(folder, folder, 137)
                self.assertEqual(render_one.call_count, covers.ATTEMPTS)
                self.assertFalse((folder / "thumbnail-artwork.png").exists())
            with (
                patch.object(covers, "run_command", side_effect=render),
                patch.object(covers, "review", return_value={"passed": True, "reasons": []}),
            ):
                accepted = covers.generate_artwork(folder, folder, 42)
            self.assertEqual(accepted["seed"], 137 + covers.ATTEMPTS * 1471)
            self.assertEqual(accepted["resolution"], "864p")
            self.assertTrue(accepted["passed"])
            self.assertEqual(len(read_json(folder / "thumbnail-plan.json")["attempts"]), covers.ATTEMPTS + 1)
            self.assertTrue((folder / "thumbnail-artwork.png").is_file())
