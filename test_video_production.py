import io
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

import imageio_ffmpeg
from PIL import Image

import collection_packaging
import create_transcript
import extend_sleep_music
import upload_youtube
import video_pipeline
from video_assembly import collection
from video_assembly.media import video_info


class VideoProductionTest(unittest.TestCase):
    def test_prepared_video_reuses_render_and_upload_after_thumbnail_failure(self):
        with TemporaryDirectory() as directory:
            self.exercise_production(Path(directory))

    def exercise_production(self, root):
        runs = root / "runs"
        (root / ".youtube").mkdir()
        (root / ".youtube/token.json").touch()
        media = root / "assets"
        media.mkdir()
        core, music = media / "core-intro.mp4", media / "test-music.wav"
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=24",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4",
                        "-c:v", "libx264", "-c:a", "aac", str(core)], check=True)
        Image.new("RGB", (320, 180)).save(root / "thumbnail.png")

        def write_voice(_source, output, **_kwargs):
            with wave.open(str(output), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\0" * 2 * 48000 * 2)

        write_voice(None, music)
        prepare_extension = extend_sleep_music.prepare_extension
        requests = []
        collection_renders = []
        thumbnail_renders = []
        thumbnail_reviews = []
        session_url = f"{upload_youtube.UPLOAD}/test-session"

        def youtube_request(_session, method, url, *_expected, **kwargs):
            requests.append((method, url))
            if url == f"{upload_youtube.API}/channels":
                body = {"items": [{"id": upload_youtube.CHANNEL}]}
            elif method == "POST" and url.endswith("/videos"):
                self.assertEqual(kwargs["json"]["status"]["privacyStatus"], "private")
                return SimpleNamespace(headers={"Location": session_url})
            elif url == session_url:
                if kwargs["data"] == b"":
                    return SimpleNamespace(status_code=308, headers={})
                return SimpleNamespace(status_code=200, json=lambda: {"id": "test-id"})
            elif url.endswith("/thumbnails/set"):
                if requests.count((method, url)) == 1:
                    raise ValueError("Simulated thumbnail failure")
                body = {}
            else:
                self.assertEqual(url, f"{upload_youtube.API}/videos")
                body = {"items": [{"snippet": {"channelId": upload_youtube.CHANNEL},
                                  "status": {"privacyStatus": "private", "uploadStatus": "processed"},
                                  "processingDetails": {"processingStatus": "succeeded"}}]}
            return SimpleNamespace(json=lambda: body)

        def run_stage(command, _log):
            if Path(command[1]).name == "krea.py":
                prompt = Path(command[2]).read_text(encoding="utf-8")
                resolution = command[command.index("--resolution") + 1] if "--resolution" in command else "720p"
                thumbnail_renders.append((command[command.index("--seed") + 1], prompt))
                Image.new("RGB", video_pipeline.krea.RESOLUTIONS[resolution]).save(command[3])
                return
            if command[1:3] == ["-m", "video_assembly.collection"]:
                preset = command[-1]
                collection_renders.append(preset.parent)
                collection.render(video_pipeline.read_json(preset), preset.parent)
                return
            self.assertEqual(Path(command[1]).name, "upload_youtube.py")
            self.assertIn("--non-interactive", command)
            with patch.object(sys, "argv", command[1:]):
                try:
                    upload_youtube.main()
                except SystemExit as error:
                    raise subprocess.CalledProcessError(error.code, command) from error

        def write_story(folder, *_args, **_kwargs):
            video_pipeline.write(folder / "story.txt", "The Observatory\n\nAll was quiet.")

        def packaging(_folder, name, *_args, **_kwargs):
            if name == "thumbnail-scene-plan":
                return {"location": "a quiet Hogwarts observatory",
                        "cue": "A glow traces the rim of a brass telescope."}
            if name == "thumbnail-visual-check":
                decision = "retry" if len(thumbnail_reviews) < 2 else "pass"
                thumbnail_reviews.append(decision)
                return {"decision": decision, "notes": "Fixture visual check."}
            return {"opening": "Welcome.", "synopsis": "A quiet night."}

        with (
            patch.multiple(video_pipeline, RUNS=runs, ROOT=root, COLLECTION_BACKGROUND=core,
                           MUSIC_TRACK=music, run_command=run_stage),
            patch.object(video_pipeline, "create_voice", side_effect=write_voice) as voice,
            patch.object(create_transcript, "draft_with_continuity", side_effect=write_story) as writer,
            patch.object(collection_packaging, "packaging_fields", side_effect=packaging),
            patch.object(video_pipeline.branding, "thumbnail_style", return_value=video_pipeline.branding.SLEEPING_CAST),
            patch.object(collection, "SIZE", "320:180"),
            patch.multiple(extend_sleep_music, RUNS=runs, MUSIC_TRACK=music),
            patch.object(extend_sleep_music, "prepare_extension",
                         side_effect=lambda folder, source, _seconds: prepare_extension(folder, source, 16)),
            patch.object(upload_youtube, "RUNS", runs),
            patch.object(upload_youtube, "connect", return_value=nullcontext(None)),
            patch.object(upload_youtube, "request", side_effect=youtube_request),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            video_pipeline.main(["produce", "wizard", "--brief", "A quiet observatory", "--transcript-only"])
            episode = next(runs.iterdir())
            self.assertEqual(video_pipeline.read_json(episode / "status.json")["state"], "draft")
            video_pipeline.main(["prepare-video", "test-video", episode.name, "--story-count", "1"])
            production = runs / "test-video"
            status = production / "status.json"
            prepared = video_pipeline.read_json(status)
            self.assertEqual(prepared["state"], "awaiting_thumbnail")
            self.assertTrue(Path(prepared["thumbnail_prompt"]).is_file())
            self.assertIn("a quiet Hogwarts observatory", Path(prepared["thumbnail_prompt"]).read_text())
            candidate = Path(prepared["thumbnail_candidate"])
            self.assertTrue(candidate.is_file())
            self.assertEqual(prepared["thumbnail_visual_review"], "pass")
            self.assertFalse(candidate.with_name("thumbnail.jpg").exists())
            video_pipeline.main(["resume", production.name])
            self.assertEqual([seed for seed, _ in thumbnail_renders], ["42", "137", "42"])
            report = video_pipeline.read_json(candidate.with_name("thumbnail-review.json"))
            self.assertEqual([attempt["decision"] for attempt in report], ["retry", "retry", "pass"])
            self.assertEqual(report[-1]["framing"], "overhead")
            self.assertIn("seen from just above a cushion", thumbnail_renders[-1][1])
            self.assertTrue(all((candidate.parent / attempt["image"]).is_file() for attempt in report))
            scene = root / "variant.json"
            video_pipeline.write_json(scene, {
                "franchise": "Harry Potter", "location": "the Astronomy Tower",
                "scene": "A brass telescope stands by the window.",
            })
            video_pipeline.main(["generate-thumbnail", production.name, "--seed", "137", "--scene-file", str(scene),
                                 "--steps", "12", "--resolution", "864p"])
            self.assertEqual([seed for seed, _ in thumbnail_renders], ["42", "137", "42", "137"])
            self.assertIn("the Astronomy Tower", thumbnail_renders[-1][1])
            settings = video_pipeline.read_json(candidate.with_name("thumbnail-generation.json"))
            self.assertEqual((settings["seed"], settings["steps"], settings["resolution"]), (137, 12, "864p"))
            self.assertEqual(settings["candidate_sha256"], video_pipeline.sha256(candidate))
            with Image.open(candidate.with_name("thumbnail-phone.jpg")) as phone:
                self.assertEqual(phone.size, (320, 180))
            voice.assert_not_called()
            self.assertEqual(requests, [])

            with patch.object(subprocess, "Popen") as launch:
                video_pipeline.main(["start-video", production.name, str(root / "thumbnail.png"),
                                     "--visibility", "private", "--background"])
            self.assertEqual(launch.call_args.args[0][-2:], ["resume", production.name])
            self.assertEqual(video_pipeline.read_json(status)["state"], "queued")
            voice.assert_not_called()

            with self.assertRaises(SystemExit) as error:
                video_pipeline.main(["resume", production.name])
            self.assertEqual(error.exception.code, 1)
            self.assertEqual(video_pipeline.read_json(status)["phase"], "uploading")
            video_pipeline.main(["resume", production.name])
            result = video_pipeline.read_json(status)
            self.assertEqual(result["state"], "complete")
            self.assertEqual(result["youtube_url"], "https://youtu.be/test-id")
            self.assertAlmostEqual(video_info(Path(result["video"]))["duration"], 16, places=1)
            self.assertTrue(video_pipeline.read_json(Path(result["upload_receipt"]))["thumbnail_set"])
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(voice.call_count, 2)
            self.assertEqual(len(collection_renders), 1)
            self.assertEqual(requests.count(("POST", f"{upload_youtube.UPLOAD}/videos")), 1)
            video_pipeline.main(["resume", production.name])
            self.assertEqual(requests.count(("POST", f"{upload_youtube.UPLOAD}/thumbnails/set")), 2)


if __name__ == "__main__":
    unittest.main()
