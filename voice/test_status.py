import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from .status import inspect


class StatusTests(unittest.TestCase):
    def test_batched_eta_uses_completed_batches_and_preserves_chunk_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "story.wav"
            cache = output.parent / "story-chunks-recipe"
            cache.mkdir()
            (cache / "recipe.json").write_text(json.dumps({"chunks": ["text"] * 7, "batch_size": 2}))
            output.with_suffix(".stdout.log").write_text("Rendering 5/7 (batch size 2)\n")
            for number, timestamp in enumerate((100, 100, 160, 160, 180), 1):
                path = cache / f"{number:04d}.wav"
                path.touch()
                os.utime(path, (timestamp, timestamp))
            with patch("voice.status.time.time", return_value=190):
                result = inspect(output, True)
            self.assertEqual(result["completed_chunks"], 5)
            self.assertEqual(result["current_chunk"], 5)
            self.assertEqual(result["estimated_remaining_minutes"], 1.5)

    def test_final_audio_completes_even_when_process_has_exited(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "story.wav"
            with wave.open(str(output), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(24000)
                audio.writeframes(b"\0\0" * 24000)
            self.assertEqual(inspect(output, False)["state"], "complete")

    def test_process_exit_is_not_mistaken_for_success(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "story.wav"
            self.assertEqual(inspect(output, False)["state"], "stopped_incomplete")
            output.with_suffix(".stderr.log").write_text("Traceback (most recent call last)\nOOM")
            self.assertEqual(inspect(output, False)["state"], "failed")
