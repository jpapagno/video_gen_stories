# Video pipeline

Run the scripts from the repository root using the CPU environment described in [installation](installation.md).

Create new reusable voice clones with [the fine-tuning workflow](../voice/README.md#clone-a-voice-by-fine-tuning). It produces a voice profile that you can select for standalone narration or in a category config.

## Prepare and publish a video

Use this workflow when the user authorizes an upload and specifies its YouTube visibility. Verify the saved OAuth token with the [upload check](#upload-to-youtube) before launching the worker.

1. Create each story with `create_episode.py --transcript-only --background`. Wait for `draft`, then review each run's `story.txt`.
2. Run `prepare-video` with the episode IDs in playback order. At `awaiting_thumbnail`, use the reported `thumbnail_prompt` to generate the thumbnail. Check its crop and exact hook, and review the welcome at the reported path.
3. Run `start-video` with the finished image and the authorized visibility. This prepares the YouTube copy before starting the worker. Pass `--headline` if the hook on the image differs from the planned copy.
4. Track the named production run with `status`. The worker renders any outstanding narration, assembles the video, adds sleep music to reach the target runtime as needed, and uploads the finished package with its thumbnail. At `complete`, the status gives the local MP4 path, YouTube URL, and upload receipt. YouTube may still be processing the upload.

```powershell
.venv\Scripts\python create_episode.py wizard --brief "A forbidden observatory opens after the rain" --transcript-only --background
.venv\Scripts\python video_pipeline.py prepare-video COLLECTION_NAME ID_1 ID_2 ID_3 ID_4 ID_5 ID_6 ID_7 ID_8
.venv\Scripts\python video_pipeline.py start-video COLLECTION_NAME path/to/thumbnail.jpg --visibility private --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME
```

Use `prepare-video --story-count N` for a different number of stories or `--hours N` for a different target runtime. If the worker fails, check the reported phase and logs, then run `video_pipeline.py resume COLLECTION_NAME`. Resume reuses finished assets and the uploader's saved receipt. If OAuth needs to be renewed, authorize it interactively before resuming.

## Choose a category and voice

The [fae category](../categories/fae/v1/category.json) writes original ACOTAR-inspired bedtime stories. The [wizard category](../categories/wizard/v2/category.json) writes original Hogwarts bedtime stories. Both prompts keep one viewpoint and a clear task, with scene changes and details that a listener can follow aloud. Each run snapshots its category so you can reproduce its settings.

**Fine-tuned Bookkeeper V1** is the default for episode and standalone narration. Restore the model with the [voice guide](../voice/README.md#another-voice). It uses 60-word narration chunks and a pitch-preserving tempo of 0.90×. An explicit category or CLI voice selection takes precedence. The first episode's saved profile also controls the collection welcome.

### Middle-earth

Select `lotr` for original Lord of the Rings bedtime stories. Use `wizard` for Harry Potter. The [Middle-earth category](../categories/lotr/v1/category.json) uses the same 30-minute target and narration settings as Hogwarts.

```powershell
.venv\Scripts\python create_episode.py lotr --brief "Bilbo and Frodo mend the window-seat quilt at Bag End" --background
```

Create eight distinct episodes and combine the reviewed IDs. At `awaiting_thumbnail`, generate the thumbnail from the saved prompt and use `video_pipeline.py preview COLLECTION_NAME` to review the mix and first story before rendering the collection. The preview uses the normal intro, welcome, mixer, resolution, frame rate and encoder. It includes up to 30 seconds of the first story and saves `preview.mp4`. After checking it, attach the thumbnail, resume the collection and extend it to eight hours. The themed package includes YouTube tags in `packaging.json`.

For another franchise, add a category version with its own story prompt and `franchise` settings. These settings supply the world for the welcome, the audience and genre for packaging, thumbnail lettering, hashtags, tags and background loop. Use matching franchise settings across a collection. Use the [ambience compositor](../ambience/README.md#configure-a-new-scene) with the configured scene and background prompt to build the loop.

```powershell
.venv\Scripts\python ambience/render.py ambience/shire.json assets/scenes/shire/hearth-loop.mp4 --fps 24
```

## Create an episode

```powershell
.venv\Scripts\python create_episode.py wizard --brief "A forbidden observatory opens after the rain" --background
.venv\Scripts\python video_pipeline.py status RUN_ID
```

[`create_episode.py`](../create_episode.py) snapshots the category, writes the story and renders the narration. Pass `--version` or `--minutes` to select a category version or set a duration target. The measured audio duration is available at `review`.

| Step | Script or tool | Input and output |
| --- | --- | --- |
| Write the transcript | [`create_transcript.py`](../create_transcript.py) | The default fae and wizard presets use a short [outline](../prompts/video-pipeline/continuity-outline.txt) and roughly one [drafting pass](../prompts/video-pipeline/continuity-part.txt) per ten target minutes. Each pass gets the outline, a continuity note, and the end of the previous part. For a 30-minute episode, the target is three parts at about 1,600 words each. Completed drafts are saved for resume. The assembled narration script is `story.txt`. |
| Render narration | [`create_voice.py`](../create_voice.py) | Qwen renders the prepared transcript with the category's selected voice profile. Saves `narration.wav`. Concurrent episode runs take turns using the local GPU. |

Each Codex job saves the populated model input as `JOB-input.txt` and its invocation in `JOB.log`.

At `review`, the episode's assets are ready for collection assembly. To run the transcript and voice stages separately:

```powershell
.venv\Scripts\python create_transcript.py OUTPUT_FOLDER --brief "A forbidden observatory opens after the rain"
.venv\Scripts\python create_voice.py OUTPUT_FOLDER/story.txt --out OUTPUT_FOLDER/narration.wav
```

The standalone transcript script uses the same outline and drafting passes, with `--prompt`, `--minutes`, and `--words-per-minute` available. The writer is GPT-6.2 Sol on medium reasoning via Codex. The standalone voice script accepts `--profile` or `--profile-file` to select another voice.

## Combine episodes into a video

Each new video uses eight distinct sleep-story episodes by default. Create and review the eight episodes, then pass their IDs in playback order.

```powershell
.venv\Scripts\python combine.py COLLECTION_NAME EPISODE_ID_1 EPISODE_ID_2 EPISODE_ID_3 EPISODE_ID_4 EPISODE_ID_5 EPISODE_ID_6 EPISODE_ID_7 EPISODE_ID_8 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME
```

[`combine.py`](../combine.py) checks the episode count, verifies each story and narration WAV against the review hashes, and plans one thumbnail for the whole video. For a requested count other than eight, pass `--story-count` with that count and supply the matching number of IDs.

The run folder contains `welcome.txt` by the time it reaches `awaiting_thumbnail`. The [welcome template](../prompts/video-pipeline/collection-welcome.txt) greets the listener, gives them a moment to get comfortable, introduces the story world, invites them to subscribe and suggest future stories, and announces the first story by title before narration begins. You can edit `welcome.txt` before the welcome WAV is rendered. Separate spoken beats with blank lines.

At `awaiting_thumbnail`, use ImageGen with the collection's `thumbnail-prompt.txt`. The shared style uses a heavy condensed block serif, with ivory **CAN’T** above oversized golden-yellow **SLEEP?** for the preferred hook. The smaller cream genre label sits below. Put two visibly sleeping characters on the right, with large faces, clearly closed eyes, and warm light against cool night colors. Check the exact text and legibility at phone size after the 16:9 crop. A suitable existing thumbnail can be attached through the same command.

```powershell
.venv\Scripts\python video_pipeline.py set-collection-thumbnail COLLECTION_NAME FINISHED_THUMBNAIL
.venv\Scripts\python video_pipeline.py resume COLLECTION_NAME
```

If the approved image uses different wording, include `--headline "EXACT HOOK"` when attaching it so the video copy uses the wording on the image. New video titles include the collection's genre label, such as **Harry Potter Sleep Stories** or **ACOTAR-Inspired Sleep Stories**.

Assembly renders the collection welcome once with the first episode's voice profile, adding 1.25 seconds of silence at blank lines. [The collection renderer](../video_assembly/collection.py) fades the welcome in two seconds after playback starts, crossfading from the core clip's audio. The renderer slows the [core intro](../assets/core-intro.mp4) picture so it plays for ten seconds before a one-second crossfade into the shared [campfire loop](../assets/scenes/hogwarts/campfire-loop.mp4). The first story begins after the opening picture transition and at least two seconds after the welcome ends. The campfire plays continuously through the stories and the five-second narration gaps. The [ambient bed](../assets/music/deep-relaxation.mp3) continues through the narration gaps. Download Kevin MacLeod’s “Deep Relaxation” to that path. FFmpeg repeats it from the beginning at the end of each pass, and the description credits the track under CC BY 4.0.

The [collection copy prompt](../prompts/video-pipeline/collection-copy.txt) receives the finished thumbnail and ordered story list. The package contains `final.mp4`, `thumbnail.jpg`, `title.txt`, `final-description.txt`, and a render manifest. The description uses the render's measured runtime and chapter times.

## Extend the finished video with sleep music

After the collection finishes, use [`extend_sleep_music.py`](../extend_sleep_music.py) to append music to a target total runtime. The default is eight hours of combined narration and music. The script continues the campfire loop from the phase where narration ends and adds a **Sleep music** chapter. Older collections with per-story artwork keep their final illustration. The export goes into a folder with the target duration as a suffix, such as `outputs/pipeline/COLLECTION_NAME-4h`.

Titles use the actual episode count and franchise. The extension adds the measured music-only duration, rounded down to whole hours, for example **8 Original HARRY POTTER Sleep Stories | 4 hours+ Sleep Music**.

```powershell
.venv\Scripts\python extend_sleep_music.py COLLECTION_NAME --hours 4 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME-4h
```

## Upload to YouTube

Enable YouTube Data API v3 in the same Google Cloud project as your **Desktop app** OAuth client. Download its JSON to `.youtube/client.json`. If the OAuth app is in Testing, add the Google account that manages the channel under **Google Auth Platform → Audience → Test users**. On first use, sign in and select SleepyStoryKeeper. The script saves its OAuth token in the ignored `.youtube` directory. External apps in Testing require reauthorization after seven days. [Google's upload setup guide](https://developers.google.com/youtube/data/guides/uploading_a_video) · [Token expiration rules](https://developers.google.com/identity/protocols/oauth2#expiration)

```powershell
.venv\Scripts\python -m pip install -r requirements-youtube.txt
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --dry-run
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --check
.venv\Scripts\python upload_youtube.py COLLECTION_NAME
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --status
.venv\Scripts\python upload_youtube.py COLLECTION_NAME --set-visibility public
```

`--dry-run` checks the finished package offline. `--check` also signs in if needed and verifies the selected YouTube channel. Both modes leave YouTube unchanged. To choose a different thumbnail in either mode or during upload, pass `--thumbnail PATH_TO_JPG`.

The script uploads a completed collection's MP4, title and description, including its chapter timestamps, then attaches the custom thumbnail. New uploads default to public. Use `--visibility private` or `--visibility unlisted` to override that default. The script checks the authorized channel before uploading. Use `--channel-id` for a different channel and `--made-for-kids` only for a collection made for kids.

Use `--set-visibility` to change the visibility of the video recorded in the upload receipt. This command uses a separate OAuth token in `.youtube/token-manage.json` and opens a Google consent screen on first use.

An upload receipt in the export folder records the resumable transfer and then the resulting video ID. Rerun the same command after an interruption or thumbnail failure. If YouTube reports that a session is unavailable, check Studio before clearing the receipt and starting over. Keep the receipt local because it contains the upload session URL until the transfer completes. For videos already uploaded through Studio, running the script would create another upload.

## Check or recover a run

Use `video_pipeline.py status RUN_ID` to read the current state. If it fails, inspect the run folder's logs, fix the reported cause, and run `video_pipeline.py resume RUN_ID`. The worker reuses completed inputs. The `.running` file contains its PID. If interrupted, confirm the PID has exited before removing a stale marker.

Use `status` to inspect saved historical runs. `VIDEO_CODEX` and `VIDEO_VOICE_PYTHON` override the executables used by the scripts.
