import json
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import imageio_ffmpeg

from .__main__ import ROOT, intro_settings, main


def silence(path, seconds):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(24000)
        audio.writeframes(b"\0\0" * round(24000 * seconds))


class IntroTests(unittest.TestCase):
    def test_explicit_opt_out_has_no_timing_shift(self):
        self.assertEqual(intro_settings({"intro": None})["story_start_seconds"], 0)

    def check_encoded_intro(self, core_intro=None):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            loop = folder / "loop.mp4"
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                            "-i", "color=blue:s=320x180:r=24:d=0.5", "-c:v", "libx264",
                            str(loop)], check=True)
            silence(folder / "intro.wav", .5)
            silence(folder / "story.wav", .7)
            from voice.collection import join_stories
            join_stories([("Test story", folder / "story.wav")], folder / "body.wav")
            config = {"video": str(loop),
                      "audio": str(folder / "body.wav"), "output": str(folder / "final.mp4"),
                      "intro": str(folder / "intro.wav"), "intro_lead_seconds": .2,
                      "intro_pause_seconds": .3}
            if core_intro:
                config["core_intro"] = str(core_intro)
                config["music"] = str(ROOT / "assets/music/moonlit-pad.flac")
            preset = folder / "preset.json"
            preset.write_text(json.dumps(config))
            with patch("sys.argv", ["video_assembly", str(preset)]):
                main()
            manifest = json.loads((folder / "final.json").read_text())
            self.assertAlmostEqual(manifest["intro"]["story_start_seconds"], 1)
            core_seconds = manifest["core_intro"]["seconds"] if core_intro else 0
            if core_intro:
                self.assertGreater(core_seconds, 0)
                self.assertTrue(manifest["features"]["music"])
                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
                first_pixel = subprocess.check_output([
                    ffmpeg, "-v", "error", "-i", str(folder / "final.mp4"),
                    "-vf", "scale=1:1", "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
                ])
                self.assertGreater(first_pixel[0], 20)
                music = subprocess.check_output([
                    ffmpeg, "-v", "error", "-ss", str(core_seconds + 1.1),
                    "-i", str(folder / "final.mp4"), "-t", "0.2", "-ac", "1", "-f", "s16le", "-",
                ])
                self.assertGreater(max(abs(sample) for (sample,) in struct.iter_unpack("<h", music)), 50)
            self.assertLess(abs(manifest["duration_seconds"] - core_seconds - 1.7), .25)
            self.assertTrue(manifest["features"]["settling_intro"])
            self.assertEqual(manifest["body_narration_seconds"], .7)
            timestamp = f"0:{int(core_seconds + 1):02d}"
            self.assertEqual(manifest["chapters"]["chapters"][1]["timestamp"], timestamp)
            self.assertIn(f"{timestamp} Test story", (folder / "description.txt").read_text(encoding="utf-8"))

    def test_encoded_video_contains_intro_pause_and_body(self):
        self.check_encoded_intro()

    def test_core_video_precedes_spoken_intro_and_shifts_chapters(self):
        self.check_encoded_intro(ROOT / "assets/core-intro.mp4")
