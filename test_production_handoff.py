from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import production_handoff as handoff
import run_pipeline
from pipeline_io import read_json


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.folder = Path(temp)
        self.remote = self.folder / "remote.git"
        handoff.git(self.folder, "init", "--quiet", "--bare", "--initial-branch=main", str(self.remote))

    def seed(self, checkout):
        for index in range(10):
            title = f"Story {index}"
            handoff.enqueue(checkout, f"{index:02}",
                            draft={"title": title, "concept": title, "narration": "A quiet night."})
        handoff.enqueue(checkout, "00", cover=b"test cover")

    def test_claim_removes_fifo_batch_and_can_restore_after_restart(self):
        with handoff.Queue(self.remote) as queue:
            queue.transaction(self.seed, "Seed queue")
            batch = queue.transaction(lambda checkout: handoff.claim_batch(checkout, "laptop", True, "now"),
                                      "Claim stories")
            self.assertEqual(batch["stories"], [f"{index:02}" for index in range(8)])
            stories, covers, claims = queue.transaction(handoff.inventory)
            self.assertEqual([story["title"] for story in stories], ["Story 8", "Story 9"])
            self.assertEqual(covers, [])
            self.assertEqual(claims[0]["state"], "claimed")

        with handoff.Queue(self.remote) as queue:
            resumed = queue.transaction(lambda checkout: handoff.claim_batch(checkout, "laptop", True, "later"),
                                        "Resume stories")
            self.assertEqual(resumed, batch)
            queue.transaction(lambda checkout: handoff.restore_batch(checkout, resumed, self.folder))
            self.assertEqual(read_json(self.folder / "input-01.json")["title"], "Story 0")
            self.assertEqual((self.folder / "thumbnail.jpg").read_bytes(), b"test cover")
            result = {"publication": {"url": "https://example.test/video"}}
            queue.transaction(lambda checkout: handoff.complete_batch(checkout, batch, result, "done"),
                              "Complete batch")
            queue.transaction(lambda checkout: handoff.enqueue(checkout, "00", draft={"title": "Duplicate"}),
                              "Retry an earlier enqueue")
            stories, _, claims = queue.transaction(handoff.inventory)
            self.assertEqual(len(stories), 2)
            self.assertEqual(claims[0]["state"], "completed")
            self.assertEqual(claims[0]["publication"], result["publication"])

    def test_conflicting_claim_retries_against_remote_and_cannot_take_same_batch(self):
        with handoff.Queue(self.remote) as first, handoff.Queue(self.remote) as second:
            first.transaction(self.seed, "Seed queue")
            winner = None

            def race(checkout):
                nonlocal winner
                result = handoff.claim_batch(checkout, "first", True, "now")
                if winner is None:
                    winner = second.transaction(
                        lambda current: handoff.claim_batch(current, "second", True, "now"), "Claim second")
                return result

            self.assertIsNone(first.transaction(race, "Claim first"))
            self.assertEqual(winner["worker"], "second")
            _, _, claims = first.transaction(handoff.inventory)
            self.assertEqual([claim["worker"] for claim in claims], ["second"])

    def test_legacy_cover_is_reserved_for_existing_claims(self):
        def stock_legacy_cover(checkout):
            path = checkout.path(handoff.LEGACY_COVERS, "old.jpg")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"old cover")

        with handoff.Queue(self.remote) as queue:
            queue.transaction(stock_legacy_cover, "Stock an old cover")
            source = queue.transaction(lambda checkout: checkout.revision)
            queue.transaction(self.seed, "Stock stories and a new cover")
            batch = queue.transaction(lambda checkout: handoff.claim_batch(checkout, "laptop", False, "now"),
                                      "Take a new cover")
            self.assertEqual(batch["thumbnail_queue"], handoff.COVERS)
            previous = {"source": source, "stories": [], "thumbnail": "old"}
            queue.transaction(lambda checkout: handoff.restore_batch(checkout, previous, self.folder))
            self.assertEqual((self.folder / "thumbnail.jpg").read_bytes(), b"old cover")

    def test_worker_retries_shared_completion_without_rendering_again(self):
        def finish(folder, report, config):
            report.update(final_video_seconds=14500, publication={"url": "https://example.test/video"})

        with handoff.Queue(self.remote) as queue:
            queue.transaction(self.seed, "Seed queue")
            with (
                patch.object(run_pipeline, "RUNS", self.folder),
                patch.object(run_pipeline, "media_dependencies"),
                patch.object(run_pipeline, "publication_preflight"),
                patch.object(run_pipeline, "validate_thumbnail"),
                patch.object(run_pipeline, "render_welcome") as welcome,
                patch.object(run_pipeline, "create_voice", return_value=1800) as voice,
                patch.object(run_pipeline, "validate_narration"),
                patch.object(run_pipeline, "finish_video", side_effect=finish) as export,
            ):
                with patch.object(handoff, "complete_batch", side_effect=ValueError("push unavailable")):
                    with self.assertRaisesRegex(ValueError, "push unavailable"):
                        run_pipeline.render_handoff(queue, {"publish": True}, "laptop")
                run_pipeline.render_handoff(queue, {"publish": True}, "laptop")
            self.assertEqual(voice.call_count, 8)
            self.assertEqual(welcome.call_args.args[2]["title"], "Story 0")
            self.assertEqual(welcome.call_args.kwargs["story_count"], 8)
            export.assert_called_once()
            _, _, claims = queue.transaction(handoff.inventory)
            self.assertEqual(claims[0]["state"], "completed")
            self.assertEqual(claims[0]["video_seconds"], 14500)
            self.assertEqual(set(claims[0]["narration_seconds"].values()), {1800})

    def test_worker_pause_reuses_completed_story(self):
        calls = []

        def voice(transcript, audio, **options):
            calls.append(audio.parent.name)
            if len(calls) == 2:
                raise KeyboardInterrupt
            audio.write_bytes(b"finished")
            return 1800

        def finish(folder, report, config):
            report.update(final_video_seconds=14500, publication={"status": "disabled"})

        with handoff.Queue(self.remote) as queue:
            queue.transaction(self.seed, "Seed queue")
            with (
                patch.object(run_pipeline, "RUNS", self.folder),
                patch.object(run_pipeline, "media_dependencies"),
                patch.object(run_pipeline, "publication_preflight"),
                patch.object(run_pipeline, "validate_thumbnail"),
                patch.object(run_pipeline, "render_welcome"),
                patch.object(run_pipeline, "create_voice", side_effect=voice),
                patch.object(run_pipeline, "validate_narration"),
                patch.object(run_pipeline, "finish_video", side_effect=finish),
            ):
                with self.assertRaises(KeyboardInterrupt):
                    run_pipeline.render_handoff(queue, {"publish": False}, "laptop")
                manifest, = self.folder.glob("handoff-*/manifest.json")
                report = read_json(manifest)
                self.assertEqual(report["state"], "paused")
                self.assertEqual(report["stages"]["narration"]["state"], "paused")
                self.assertEqual(len(report["stories"]), 1)
                run_pipeline.render_handoff(queue, {"publish": False}, "laptop")
            self.assertEqual(calls[:3], ["story-01", "story-02", "story-02"])
            self.assertEqual(len(calls), 9)

    def test_continuous_worker_checks_for_next_batch_before_waiting(self):
        args = SimpleNamespace(handoff="worker", once=False)
        with (
            patch.object(run_pipeline, "handoff_setting", return_value="private-repo"),
            patch.object(handoff, "Queue"),
            patch.object(run_pipeline, "render_handoff", side_effect=(True, True, False)) as render,
            patch.object(run_pipeline.time, "sleep", side_effect=KeyboardInterrupt) as sleep,
        ):
            with self.assertRaises(KeyboardInterrupt):
                run_pipeline.run_handoff(args, {"publish": True})
        self.assertEqual(render.call_count, 3)
        sleep.assert_called_once_with(run_pipeline.HANDOFF_POLL_SECONDS)

    def test_desktop_refills_before_each_video_without_claiming(self):
        args = SimpleNamespace(handoff="desktop", once=False)
        events = []

        def refill(queue, config, *, announce_full):
            events.append("refill")
            if len(events) == 5:
                raise KeyboardInterrupt
            queue.transaction(self.seed, "Refill queue")

        def render(config):
            events.append("video")

        with (
            patch.object(run_pipeline, "handoff_setting", return_value=str(self.remote)),
            patch.object(run_pipeline, "refill_handoff", side_effect=refill),
            patch.object(run_pipeline, "render_desktop", side_effect=render),
        ):
            with self.assertRaises(KeyboardInterrupt):
                run_pipeline.run_handoff(args, {"publish": False})

        self.assertEqual(events, ["refill", "video", "refill", "video", "refill"])
        with handoff.Queue(self.remote) as queue:
            stories, covers, claims = queue.transaction(handoff.inventory)
        self.assertEqual(len(stories), 10)
        self.assertEqual(len(covers), 1)
        self.assertEqual(claims, [])

    def test_desktop_resumes_its_interrupted_video_then_starts_a_fresh_one(self):
        config = {**read_json(run_pipeline.CONFIG), "model": "muse", "publish": False}
        folders = []

        def render(folder, report, saved_config):
            folders.append(folder)
            self.assertEqual(saved_config["minimum_story_count"], 8)
            if len(folders) == 1:
                raise KeyboardInterrupt
            report["publication"] = {"status": "disabled"}

        with (
            patch.object(run_pipeline, "RUNS", self.folder),
            patch.object(run_pipeline, "run", side_effect=render),
        ):
            run_pipeline.new_production_run(config)
            with self.assertRaises(KeyboardInterrupt):
                run_pipeline.render_desktop(config)
            run_pipeline.render_desktop(config)
            run_pipeline.render_desktop(config)

        self.assertEqual(folders[0], folders[1])
        self.assertNotEqual(folders[1], folders[2])
        for folder in folders:
            self.assertEqual(read_json(folder / "manifest.json")["state"], "completed")


if __name__ == "__main__":
    unittest.main()
