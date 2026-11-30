# Video pipeline

Run the scripts from the repository root using the CPU environment described in [installation](installation.md).

Create new reusable voice clones with [the fine-tuning workflow](../voice/README.md#clone-a-voice-by-fine-tuning). It produces a voice profile that you can select for standalone narration or in a category config.

## Create an episode

```powershell
.venv\Scripts\python create_episode.py wizard --brief "A forbidden observatory opens after the rain" --background
.venv\Scripts\python video_pipeline.py status RUN_ID
```

[`create_episode.py`](../create_episode.py) snapshots the category and produces one story's script, narration, and illustration. It uses the same functions as the standalone transcript and voice scripts. Pass `--version` or `--minutes` for an episode-specific override. Options such as the model, voice, and pace live in the scripts and category config.

| Step | Script or tool | Input and output |
| --- | --- | --- |
| Write the transcript | [`create_transcript.py`](../create_transcript.py) | GPT receives the snapshotted category prompt, story brief, and calculated word target through the [one-shot template](../prompts/video-pipeline/story-one-shot.txt). Categories that use segments also use the [outline](../prompts/video-pipeline/story-outline.txt) and [segment](../prompts/video-pipeline/story-segment.txt) templates. Saves `story.txt`. |
| Render narration | [`create_voice.py`](../create_voice.py) | Qwen renders the prepared transcript with the category's selected voice profile. Saves `narration.wav`. Concurrent episode runs take turns using the local GPU. |
| Plan artwork | `video_pipeline.py` | The [story art prompt](../prompts/video-pipeline/story-art.txt) receives the transcript and category direction. Saves `story-art-prompt.txt`. |
| Generate artwork | Built-in ImageGen | Use `story-art-prompt.txt` to generate the text-free illustration shown during narration. |

Each Codex job saves the populated model input as `JOB-input.txt` and its invocation in `JOB.log`. At `awaiting_artwork`, attach the illustration to save it as `story-art.png`, then resume:

```powershell
.venv\Scripts\python video_pipeline.py set-episode-art RUN_ID ILLUSTRATION
.venv\Scripts\python video_pipeline.py resume RUN_ID
```

At `review`, the episode's assets are ready for collection assembly. To run the transcript and voice stages separately:

```powershell
.venv\Scripts\python create_transcript.py OUTPUT_FOLDER --brief "A forbidden observatory opens after the rain"
.venv\Scripts\python create_voice.py OUTPUT_FOLDER/story.txt --out OUTPUT_FOLDER/narration.wav
```

The transcript script accepts `--prompt`, `--minutes`, and `--words-per-minute`. New stories use Bookkeeper V2 by default. A category can pin another voice, and the standalone voice script accepts `--profile` or `--profile-file` to select a speaker.

## Combine episodes into a video

Each new video uses eight distinct sleep-story episodes by default. Create and review the eight episodes, then pass their IDs in playback order.

```powershell
.venv\Scripts\python combine.py COLLECTION_NAME EPISODE_ID_1 EPISODE_ID_2 EPISODE_ID_3 EPISODE_ID_4 EPISODE_ID_5 EPISODE_ID_6 EPISODE_ID_7 EPISODE_ID_8 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME
```

[`combine.py`](../combine.py) checks the episode count, verifies each story, narration WAV, and text-free illustration against the review hashes, and plans one thumbnail for the whole video. For a requested count other than eight, pass `--story-count` with that count and supply the matching number of IDs.

The run folder contains `welcome.txt` by the time it reaches `awaiting_thumbnail`. The [welcome template](../prompts/video-pipeline/collection-welcome.txt) greets the listener, gives them a moment to get comfortable, introduces the story world for that collection, and invites them to drift off. You can edit `welcome.txt` before the welcome WAV is rendered. Separate spoken beats with blank lines.

At `awaiting_thumbnail`, use ImageGen with the first episode's illustration as the reference and the collection's `thumbnail-prompt.txt` for direction. Check the exact hook and genre label, the oversized ivory and yellow type, and legibility at phone size after the 16:9 crop. Attach the result and resume:

```powershell
.venv\Scripts\python video_pipeline.py set-collection-thumbnail COLLECTION_NAME FINISHED_THUMBNAIL
.venv\Scripts\python video_pipeline.py resume COLLECTION_NAME
```

If the approved image uses different wording, include `--headline "EXACT HOOK"` when attaching it so the video copy uses the wording on the image. New video titles include the collection's genre label, such as **Harry Potter Sleep Stories** or **ACOTAR-Inspired Sleep Stories**.

Assembly renders the collection welcome once with the first episode's voice profile, adding 1.25 seconds of silence at blank lines. [The collection renderer](../video_assembly/collection.py) fades the welcome in two seconds after playback starts, crossfading from the core clip's audio. The renderer slows the [core intro](../assets/core-intro.mp4) picture so it plays for ten seconds before a one-second crossfade into the first illustration. The first story begins after the opening picture transition and at least two seconds after the welcome ends. After each story, the current image holds for five seconds before the next illustration and narration start together. The [ambient bed](../assets/music/deep-relaxation.mp3) continues through the narration gaps. Download Kevin MacLeod’s “Deep Relaxation” to that path. FFmpeg repeats it from the beginning at the end of each pass, and the description credits the track under CC BY 4.0.

The [collection copy prompt](../prompts/video-pipeline/collection-copy.txt) receives the finished thumbnail and ordered story list. The package contains `final.mp4`, `thumbnail.jpg`, `title.txt`, `final-description.txt`, and a render manifest. The description uses the render's measured runtime and chapter times.

## Extend the finished video with sleep music

After the collection finishes, use [`extend_sleep_music.py`](../extend_sleep_music.py) to append music to a target total runtime. The default is eight hours of combined narration and music. The script holds the last story illustration during the music and adds a **Sleep music** chapter. The export goes into a folder with the target duration as a suffix, such as `outputs/pipeline/COLLECTION_NAME-4h`.

```powershell
.venv\Scripts\python extend_sleep_music.py COLLECTION_NAME --hours 4 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME-4h
```

## Upload to YouTube

Enable YouTube Data API v3 in Google Cloud and create a Desktop app OAuth client. Download its JSON to `.youtube/client.json`. If the OAuth app is in testing, add the Google account that manages the channel as a test user. On first use, sign in and select SleepyStoryKeeper. The script saves its OAuth token in the ignored `.youtube` directory. [Google's upload setup guide](https://developers.google.com/youtube/data/guides/uploading_a_video)

```powershell
.venv\Scripts\python -m pip install -r requirements-youtube.txt
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --dry-run
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --check
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --visibility public
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --status
```

`--dry-run` checks the finished package offline. `--check` also signs in if needed and verifies the selected YouTube channel. Both modes leave YouTube unchanged. To choose a different thumbnail in either mode or during upload, pass `--thumbnail PATH_TO_JPG`.

The script uploads a completed collection's MP4, title and description, including its chapter timestamps, then attaches the custom thumbnail. New uploads default to private. The script checks the authorized channel before uploading. Use `--channel-id` for a different channel and `--made-for-kids` only for a collection made for kids.

An upload receipt in the export folder records the resumable transfer and then the resulting video ID. Rerun the same command after an interruption or thumbnail failure. If YouTube reports that a session is unavailable, check Studio before clearing the receipt and starting over. Keep the receipt local because it contains the upload session URL until the transfer completes. For videos already uploaded through Studio, running the script would create another upload.

## Check or recover a run

Use `video_pipeline.py status RUN_ID` to read the current state. If it fails, inspect the run folder's logs, fix the reported cause, and run `video_pipeline.py resume RUN_ID`. The worker reuses completed inputs. The `.running` file contains its PID. If interrupted, confirm the PID has exited before removing a stale marker.

The original `video_pipeline.py` onboarding and single-episode export commands remain available for legacy runs. `VIDEO_CODEX` and `VIDEO_VOICE_PYTHON` override the executables used by the scripts.
