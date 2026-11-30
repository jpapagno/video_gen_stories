import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import speaker


class SpeakerTests(unittest.TestCase):
    def test_reference_changes_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "voice/profiles").mkdir(parents=True)
            reference = root / "reference.wav"
            reference.write_bytes(b"fixed reference")
            profile = {"engine": "voice_clone", "reference_text": "Exact words.",
                       "reference_audio": "reference.wav",
                       "reference_sha256": hashlib.sha256(reference.read_bytes()).hexdigest()}
            (root / "voice/profiles/test.json").write_text(json.dumps(profile))
            with patch.object(speaker, "ROOT", root):
                self.assertEqual(speaker.load_profile("test"), profile)
                reference.write_bytes(b"another speaker")
                with self.assertRaisesRegex(ValueError, "Reference audio changed"):
                    speaker.load_profile("test")

    def test_design_profiles_cannot_enter_narration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "voice/profiles").mkdir(parents=True)
            (root / "voice/profiles/old.json").write_text('[{"instruction":"A voice"}]')
            with patch.object(speaker, "ROOT", root):
                with self.assertRaisesRegex(ValueError, "audition-only"):
                    speaker.load_profile("old")

    def test_custom_voice_is_pinned_to_its_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "voice/profiles").mkdir(parents=True)
            model = root / "custom"
            model.mkdir()
            (model / "config.json").write_text("{}")
            weights = model / "model.safetensors"
            weights.write_bytes(b"original checkpoint")
            profile = {"engine": "custom_voice", "model": "custom", "speaker": "bookkeeper",
                       "model_sha256": hashlib.sha256(weights.read_bytes()).hexdigest()}
            (root / "voice/profiles/custom_v1.json").write_text(json.dumps(profile))
            with patch.object(speaker, "ROOT", root):
                saved = speaker.load_profile("custom_v1")
                self.assertEqual(speaker.model_fingerprint(saved)["model.safetensors"],
                                 profile["model_sha256"])
                weights.write_bytes(b"another checkpoint")
                with self.assertRaisesRegex(ValueError, "Custom voice checkpoint changed"):
                    speaker.model_fingerprint(saved)
