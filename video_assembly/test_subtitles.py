from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from . import subtitles


class ProductionSubtitlesTest(TestCase):
    def test_welcome_title_restores_spelling_before_its_last_word(self):
        from faster_whisper.transcribe import Word

        words = [Word(0, 1, word, 0.9) for word in "Our first story is The Night Re-aligning of the scon Snuffers.".split()]
        expected = "Our first story is The Night Re-aligning of the Sconce Snuffers."
        self.assertEqual(" ".join(word.word for word in subtitles.match_script(words, expected)), expected)

    def test_resume_keeps_transcription_and_reapplies_chapter_offsets(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            audio = folder / "narration.wav"
            audio.touch()
            script = audio.with_suffix(".txt")
            script.write_text("A quiet night.", encoding="utf-8")
            with (patch.object(subtitles, "load_model") as load,
                  patch.object(subtitles, "transcribe_track", return_value=[(1, 2, "A quiet night.")]) as transcribe):
                metadata = subtitles.build("ffmpeg", folder, [(audio, 10, 3)], 13, intro_until=11)
                self.assertEqual(metadata["cue_count"], 1)
                self.assertEqual(list(subtitles.read_srt(folder / "captions.srt"))[0][0], 10.9)
                intro_ass = (folder / "captions.ass").read_text(encoding="utf-8")
                self.assertEqual(intro_ass.count(",0,0,178,,"), 2)

                subtitles.build("ffmpeg", folder, [(audio, 20, 3)], 23)
                load.assert_called_once()
                transcribe.assert_called_once()
                start, end, _ = next(subtitles.read_srt(folder / "captions.srt"))
                self.assertEqual(start, 20.9)
                self.assertLessEqual(end, 23)
                ass = (folder / "captions.ass").read_text(encoding="utf-8")
                self.assertNotIn(",0,0,178,,", ass)
                self.assertIn("Style: Halo,Segoe UI Semibold,62,&HFFFFFFFF,&HFFFFFFFF,&HB4FFF9F1", ass)
                self.assertEqual(ass.count("\\fad("), 2)

                script.write_text("A slightly different quiet night.", encoding="utf-8")
                subtitles.build("ffmpeg", folder, [(audio, 20, 3)], 23)
                self.assertEqual(transcribe.call_count, 2)
