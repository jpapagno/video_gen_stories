import io
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
import wave

import imageio_ffmpeg
from PIL import Image

import collection_packaging
import create_transcript
import extend_sleep_music
import run_pipeline
import upload_youtube
import video_pipeline
from video_assembly import collection
from video_assembly.media import video_info


class YouTubePreflightTest(unittest.TestCase):
    def test_publication_finishes_while_youtube_is_processing(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            run_pipeline.write_json(folder / "youtube-upload.json", {
                "video_id": "video-1", "thumbnail_set": True,
            })
            run_pipeline.write_json(folder / "packaging.json", {"tags": ["sleep"]})
            run_pipeline.write(folder / "title.txt", "Night stories")
            run_pipeline.write(folder / "final-description.txt", "A bedtime collection.")
            remote = {"privacyStatus": "public", "uploadStatus": "uploaded", "processingStatus": "processing",
                      "snippet": {"title": "Night stories", "description": "A bedtime collection.",
                                  "tags": ["sleep"]}}
            report = {}
            with (patch.object(upload_youtube, "upload", return_value=remote) as upload,
                  patch.object(run_pipeline.time, "sleep") as sleep):
                run_pipeline.publish(folder, report)
            upload.assert_called_once()
            sleep.assert_not_called()
            self.assertEqual(report["publication"]["processing"], "processing")
            self.assertEqual(report["publication"]["url"], "https://youtu.be/video-1")

    def test_rejected_refresh_opens_browser_and_replaces_token_after_channel_check(self):
        from google.auth.exceptions import RefreshError

        with TemporaryDirectory() as directory:
            root = Path(directory)
            client = root / ".youtube/client.json"
            token = root / ".youtube/token.json"
            client.parent.mkdir()
            client.write_text('{"installed": {"client_id": "test"}}', encoding="utf-8")
            token.write_text('{"refresh_token": "old"}', encoding="utf-8")
            old = Mock(valid=False)
            denied = RefreshError("invalid_grant", {"error": "invalid_grant"})
            old.refresh.side_effect = denied
            new = Mock(refresh_token="new")
            new.to_json.return_value = '{"refresh_token": "new"}'
            flow = Mock()
            flow.run_local_server.return_value = new
            expired_session = MagicMock()
            expired_session.__enter__.return_value = expired_session
            expired_session.request.side_effect = denied
            session = MagicMock()
            session.__enter__.return_value = session
            response = Mock(status_code=200)
            response.json.return_value = {"items": [{"id": upload_youtube.CHANNEL}]}

            def channel_request(*args, **kwargs):
                if session.request.call_count == 1:
                    self.assertIn('"old"', token.read_text(encoding="utf-8"))
                return response

            session.request.side_effect = channel_request

            def authorized_session(credentials):
                return session if credentials is new else expired_session

            with (
                patch.object(run_pipeline, "ROOT", root),
                patch.object(run_pipeline, "os", SimpleNamespace(getenv=Mock(return_value=str(token)))),
                patch("google.oauth2.credentials.Credentials.from_authorized_user_file", return_value=old),
                patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file", return_value=flow),
                patch("google.auth.transport.requests.AuthorizedSession", side_effect=authorized_session) as authorize,
                patch.object(upload_youtube, "check_upload_access") as check_upload,
            ):
                self.assertEqual(run_pipeline.check_youtube_publication(),
                                 "Expected channel and resumable upload verified")

            old.refresh.assert_called_once()
            flow.run_local_server.assert_called_once_with(port=0, open_browser=True, prompt="select_account consent")
            authorize.assert_called_once_with(new)
            check_upload.assert_called_once_with(session)
            self.assertIn('"new"', token.read_text(encoding="utf-8"))


class VideoProductionTest(unittest.TestCase):
    def test_restored_welcome_updates_audio_and_mix_before_export(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "category").mkdir()
            (folder / "assembly-checkpoints").mkdir()
            script = folder / "welcome.txt"
            welcome = folder / "welcome.wav"
            mix = folder / "assembly-checkpoints" / "mix.m4a"
            run_pipeline.write(script, "Our first story begins.")
            welcome.write_bytes(b"previous welcome")
            mix.write_bytes(b"previous mix")

            def synthesize(text, output, **options):
                self.assertEqual(text, script)
                self.assertEqual(options["paragraph_pause"], 1.25)
                if not output.exists():
                    output.write_bytes(b"restored welcome")
                return 40

            with (patch.object(run_pipeline, "create_voice", side_effect=synthesize),
                  patch.object(run_pipeline, "validate_narration"),
                  patch.object(run_pipeline, "video_info", return_value={"duration": 7})):
                opening = run_pipeline.render_welcome(
                    folder, {}, {"title": "The Night Watch of the Seventh Stair"}, story_count=8)
                self.assertEqual(opening, 44)
                rendered = run_pipeline.read(script)
                self.assertIn("If you enjoy these quiet evenings, subscribe for more sleep stories.", rendered)
                self.assertTrue(rendered.endswith("Our first story is The Night Watch of the Seventh Stair."))
                self.assertEqual(welcome.read_bytes(), b"restored welcome")
                self.assertFalse(mix.exists())
                self.assertEqual((folder / "welcome.previous.wav").read_bytes(), b"previous welcome")
                self.assertEqual(mix.with_suffix(".previous.m4a").read_bytes(), b"previous mix")

                (folder / "final.mp4").touch()
                run_pipeline.render_welcome(folder, {}, {"title": "A different title"}, story_count=8)
                self.assertEqual(run_pipeline.read(script), rendered)

    def test_collection_resumes_mux_from_finished_assembly_components(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            core = folder / "intro.mp4"
            background = folder / "campfire.mp4"
            voice = folder / "voice.wav"
            music = folder / "music.wav"
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=24",
                            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4",
                            "-c:v", "libx264", "-c:a", "aac", str(core)], check=True)
            subprocess.run([ffmpeg, "-v", "error", "-i", str(core), "-an", "-c:v", "copy", str(background)],
                           check=True)
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=sample_rate=48000",
                            "-t", "2", str(music)], check=True)
            with wave.open(str(voice), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\0" * 2 * 48000 * 2)
            config = {
                "resumable": True, "core_intro": str(core), "welcome": str(voice),
                "music": str(music), "background_video": str(background),
                "sleep_music_seed": 1, "sleep_music_range_minutes": [1, 3],
                "stories": [{"title": "First", "run_id": "story-01", "audio": str(voice)},
                            {"title": "Second", "run_id": "story-02", "audio": str(voice)}],
            }
            execute = subprocess.run

            def interrupt_mux(command, **kwargs):
                if str(command[-1]).endswith("final.partial.mp4"):
                    raise KeyboardInterrupt
                return execute(command, **kwargs)

            with patch.object(collection, "SIZE", "320:180"):
                with patch.object(collection.subprocess, "run", side_effect=interrupt_mux):
                    with self.assertRaises(KeyboardInterrupt):
                        collection.render(config, folder)
                parts = [folder / "assembly-checkpoints" / name for name in ("intro.mp4", "loop.mp4", "mix.m4a")]
                timestamps = [part.stat().st_mtime_ns for part in parts]
                output = collection.render(config, folder)
            self.assertEqual([part.stat().st_mtime_ns for part in parts], timestamps)
            self.assertAlmostEqual(video_info(output)["duration"], 120, delta=.25)
            self.assertEqual(video_info(output)["audio_codec"], "aac")
            manifest = run_pipeline.read_json(folder / "final.json")
            self.assertEqual(manifest["chapters"][-1], {"title": "Sleep music", "start_seconds": 20})
            self.assertEqual(manifest["sleep_music_seconds"], 100)
            tail_audio = subprocess.check_output([ffmpeg, "-v", "error", "-ss", "100", "-i", str(output),
                                                  "-t", "1", "-map", "0:a:0", "-f", "s16le", "-"])
            self.assertTrue(any(tail_audio))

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
