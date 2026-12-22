from contextlib import nullcontext
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import upload_youtube as youtube
import run_pipeline
from pipeline_io import read_json, write_json
from video_assembly import shorts, shorts_copy, subtitles


class ShortsTests(TestCase):
    def test_copy_assigns_10000_unique_combinations_per_field_and_replays_the_seed(self):
        first = [{"story": "An evening walk"} for _ in range(10_000)]
        second = [{"story": "An evening walk"} for _ in range(10_000)]
        shorts_copy.assign(first, seed=2)
        shorts_copy.assign(second, seed=2)
        self.assertEqual(first, second)
        self.assertEqual(len({(clip["hook"], clip["invitation"]) for clip in first}), 10_000)
        self.assertEqual(len({clip["comment_copy"] for clip in first}), 10_000)
        snippets = [youtube.short_snippet(clip, "parent", "The complete collection") for clip in first]
        self.assertEqual(len({item["title"] for item in snippets}), 10_000)
        self.assertEqual(len({item["description"] for item in snippets}), 10_000)
        self.assertTrue(all(len(item["title"]) <= 100 for item in snippets))
        self.assertTrue(all(item["description"].splitlines()[1] == "https://youtu.be/parent" for item in snippets))

    def test_caption_timing_uses_the_story_handoff_and_shared_style(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            output = folder / "short-01.mp4"
            clip = {"hook": "Still awake?", "invitation": "Play the full story.", "start": 33,
                    "passage": "The castle grew quiet."}
            with (patch.object(shorts, "wav_seconds", return_value=5),
                  patch.object(subtitles, "transcribe_excerpt",
                               side_effect=[[(0.2, 4.4, "Still awake?")], [(0.15, 2, clip["passage"])]]) as transcribe):
                ass = shorts.write_captions(None, "ffmpeg", output, folder / "intro.wav", clip,
                                            folder / "source.mp4", None, join=5.15, excerpt=28)
                self.assertEqual(transcribe.call_args.args[3], 33)
            cues = list(subtitles.read_srt(output.with_suffix(".srt")))
            self.assertEqual(cues[0][2], ["Still awake?"])
            self.assertAlmostEqual(cues[1][0], 5.2)
            style = ass.read_text(encoding="utf-8")
            self.assertIn("PlayResY: 1920", style)
            self.assertIn("Style: Halo,Segoe UI Semibold,62,&HFFFFFFFF,&HFFFFFFFF,&HB4FFF9F1", style)
            self.assertEqual(style.count(",8,110,110,294,1"), 2)

    def test_mainline_publishes_parent_then_all_ten_shorts(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            clips = [{"number": index} for index in range(1, 11)]
            report = {"stages": {}}
            sequence = []

            def generate(*_args, count, **_kwargs):
                self.assertEqual(count, 10)
                sequence.append("render")
                return clips

            def publish(_folder, data):
                sequence.append("parent")
                data["publication"] = {"video_id": "parent"}

            def publish_shorts(args, _folder, batch, parent, *_args):
                self.assertEqual((batch, parent), (clips, "parent"))
                self.assertTrue(args.comments_token)
                sequence.append("shorts")
                return clips

            with (patch.object(shorts, "generate", side_effect=generate),
                  patch.object(run_pipeline, "publish", side_effect=publish),
                  patch.object(youtube, "publish_shorts", side_effect=publish_shorts)):
                run_pipeline.finish_publication(folder, report, {"smoke": False, "publish": True}, "Full collection")
            self.assertEqual(sequence, ["render", "parent", "shorts"])
            self.assertEqual(len(report["shorts"]["published"]), 10)

    def test_resume_of_completed_run_backfills_shorts_until_the_batch_is_published(self):
        with TemporaryDirectory() as directory:
            runs = Path(directory)
            folder = runs / "production-saved"
            folder.mkdir()
            config = {"smoke": False, "publish": True}
            report = {"state": "completed", "stages": {}}
            write_json(folder / "production-config.json", config)
            write_json(folder / "manifest.json", report)
            with (patch.object(run_pipeline, "RUNS", runs),
                  patch.object(run_pipeline, "production_lock", return_value=nullcontext()),
                  patch.object(sys, "argv", ["run_pipeline.py", "--resume", folder.name]),
                  patch.object(run_pipeline, "render_production") as resume):
                self.assertEqual(run_pipeline.main(), 0)
                resume.assert_called_once_with(folder, report, config)
                report["shorts"] = {"count": 10, "published": [{"video_id": str(i)} for i in range(10)]}
                write_json(folder / "manifest.json", report)
                self.assertEqual(run_pipeline.main(), 0)
                resume.assert_called_once()

    def test_resume_reuses_validated_export_and_preserves_the_saved_publish_mode(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ("final.mp4", "final.json", "final-description.txt", "thumbnail.jpg", "packaging.json"):
                (folder / name).touch()
            (folder / "title.txt").write_text("Saved title", encoding="utf-8")
            report = {"stages": {"metadata_and_validation": {"state": "completed"}}}
            config = {"smoke": False, "publish": False}
            with (patch.object(run_pipeline, "preflight") as preflight,
                  patch.object(run_pipeline, "assemble") as assemble,
                  patch.object(run_pipeline, "finish_publication") as publication):
                run_pipeline.run(folder, report, config)
            assemble.assert_not_called()
            preflight.assert_not_called()
            publication.assert_called_once_with(folder, report, config, "Saved title")

    def test_missing_receipt_for_a_known_parent_blocks_a_duplicate_upload(self):
        with TemporaryDirectory() as directory, patch.object(youtube, "upload") as upload:
            report = {"publication": {"video_id": "known-parent"}}
            with self.assertRaisesRegex(ValueError, "Restore the original upload receipt"):
                run_pipeline.publish(Path(directory), report)
            upload.assert_not_called()

    def test_requires_script_sentence_boundaries_when_available(self):
        words = [SimpleNamespace(word=text, start=start, end=end) for text, start, end in [
            (" a pause.", 0, 1), (" The castle gates opened.", 2, 6),
            (" The lanterns lit the hall.", 14, 30), (" Then came another step.", 31, 39),
        ]]
        self.assertTrue(list(shorts.excerpts(words, 45)))
        self.assertFalse(list(shorts.excerpts(words, 45, shorts.script_boundaries(
            "After a pause the castle gates opened. The lanterns lit the hall. Then came another step."))))
        self.assertEqual(len(list(shorts.excerpts(words, 45, shorts.script_boundaries(
            "There was a pause. The castle gates opened. The lanterns lit the hall. Then came another step.")))), 1)

    def test_windows_do_not_intersect_or_enter_music(self):
        timeline = {"duration_seconds": 600, "chapters": [
            {"title": "Welcome", "start_seconds": 0},
            {"title": "First", "start_seconds": 40},
            {"title": "Second", "start_seconds": 200},
            {"title": "Sleep music", "start_seconds": 350},
        ]}
        windows = list(shorts.story_windows(timeline, Random(21)))
        self.assertEqual({item[1] for item in windows[:2]}, {"First", "Second"})
        spans = sorted((offset, offset + duration) for _, _, offset, duration in windows)
        self.assertTrue(all(first[1] <= second[0] for first, second in zip(spans, spans[1:])))
        self.assertLess(spans[-1][1], 350)

    def test_upload_resumes_and_defers_the_cover_until_processing_succeeds(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "short-01.mp4").write_bytes(b"video")
            (folder / "short-01.jpg").write_bytes(b"cover")
            args = SimpleNamespace(client=None, token=None, non_interactive=True, channel_id="channel")
            clips = [{"number": 1, "hook": "A quiet\nstory", "story": "The castle gates"}]
            calls = []
            snippet = {}

            def transfer(_session, _video, _total, state, receipt, metadata, *, notify_subscribers):
                self.assertFalse(notify_subscribers)
                snippet.update(metadata["snippet"])
                self.assertIn("https://youtu.be/parent", snippet["description"])
                state["video_id"] = "short"
                write_json(receipt, state)
                calls.append("transfer")

            def remote(*_args):
                calls.append("report")
                return {"privacyStatus": "unlisted", "snippet": snippet,
                        "processingStatus": "succeeded" if calls.count("report") > 1 else "processing"}

            def request(_session, method, url, **_kwargs):
                self.assertEqual((method, url), ("POST", f"{youtube.UPLOAD}/thumbnails/set"))
                calls.append("thumbnail")

            with (patch.object(youtube, "connect", return_value=nullcontext(None)),
                  patch.object(youtube, "check_channel"), patch.object(youtube, "transfer", side_effect=transfer),
                  patch.object(youtube, "report", side_effect=remote),
                  patch.object(youtube, "request", side_effect=request), patch.object(youtube.time, "sleep")):
                first = youtube.publish_shorts(args, folder, clips, "parent", "unlisted", "Full collection")
                second = youtube.publish_shorts(args, folder, clips, "parent", "unlisted", "Full collection")
            self.assertEqual(first, second)
            self.assertEqual(calls, ["transfer", "report", "report", "thumbnail", "report"])
            self.assertTrue(read_json(folder / "short-01.youtube-upload.json")["thumbnail_set"])

    def test_creator_comment_recovers_a_completed_request_without_posting_again(self):
        with TemporaryDirectory() as directory:
            receipt = Path(directory) / "receipt.json"
            state = {"video_id": "short", "channel_id": "channel"}
            text = "Full sleep story: https://youtu.be/parent"
            posted = {"id": "comment", "snippet": {"textOriginal": text, "authorChannelId": {"value": "channel"}}}
            with patch.object(youtube, "request", side_effect=ValueError("Lost response")):
                with self.assertRaisesRegex(ValueError, "Lost response"):
                    youtube.set_creator_comment(None, state, receipt, text)
            recovered = read_json(receipt)
            self.assertEqual(recovered["comment_text"], text)
            response = SimpleNamespace(json=lambda: {"items": [{"snippet": {"topLevelComment": posted}}]})
            with patch.object(youtube, "request", return_value=response) as request:
                self.assertEqual(youtube.set_creator_comment(None, recovered, receipt, text), "comment")
                self.assertEqual(youtube.set_creator_comment(None, recovered, receipt, text), "comment")
            self.assertEqual(request.call_args.args[1], "GET")
            request.assert_called_once()
