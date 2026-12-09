# Sleepy Storykeeper

Turn bedtime-story briefs into narrated sleep videos with a looping campfire background, a welcome, timed chapters, and an optional music-only ending.

![Sleepy Storykeeper banner](sleepy-storykeeper-banner.png)

## Setup

Follow the [installation guide](docs/installation.md). Run the commands below in PowerShell from the repository root. Generation uses the signed-in Codex CLI for GPT writing and the separate Qwen environment with an NVIDIA CUDA GPU for narration.

## Run the pipeline

To prepare the stories and thumbnail first, then run narration, assembly, and YouTube upload in one background job, follow [Prepare and publish a video](docs/pipeline.md#prepare-and-publish-a-video).

1. **Create each episode.** Choose `fae` or `wizard`, start the background worker, and note the run ID. Review the transcript and narration at `review`.

```powershell
.venv\Scripts\python create_episode.py fae --brief "A lamplighter repairs the last light on a quiet bridge" --minutes 30 --background
.venv\Scripts\python video_pipeline.py status RUN_ID
```

2. **Assemble the collection.** Pass eight reviewed episode IDs in playback order. At `awaiting_thumbnail`, review the welcome script and generate and attach the collection’s single thumbnail. The thumbnail prompt uses a large sleep-focused hook and visibly sleeping characters.

```powershell
.venv\Scripts\python combine.py COLLECTION_NAME ID_1 ID_2 ID_3 ID_4 ID_5 ID_6 ID_7 ID_8 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME
.venv\Scripts\python video_pipeline.py set-collection-thumbnail COLLECTION_NAME path/to/thumbnail.jpg --headline "CAN'T SLEEP?"
.venv\Scripts\python video_pipeline.py resume COLLECTION_NAME
```

3. **Extend and check the upload.** When assembly is complete, append sleep music to reach eight hours. Once the extension is complete, check the output and verify the YouTube channel.

```powershell
.venv\Scripts\python extend_sleep_music.py COLLECTION_NAME --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME-8h
.venv\Scripts\python upload_youtube.py COLLECTION_NAME-8h --dry-run
.venv\Scripts\python upload_youtube.py COLLECTION_NAME-8h --check
```

The upload package is in `outputs/pipeline/COLLECTION_NAME-8h/`. For Google OAuth setup, upload visibility, and upload recovery, see the [YouTube instructions](docs/pipeline.md#upload-to-youtube).

## Project guides

- [Pipeline guide](docs/pipeline.md) covers category settings, story and thumbnail prompts, assembly, and recovery.
- [Voice guide](voice/README.md) covers restoring Fine-tuned Bookkeeper V1 with Git LFS, rendering at its default 90% pace, and fine-tuning a new voice.
- [Local RIFE loop renderer](loop_interpolation/README.md) covers extracting spritesheets, stabilizing scenes, and exporting cyclic MP4s on a Vulkan GPU.
- [Local ambience compositor](ambience/README.md) covers combining real footage with still backgrounds, lighting, and loop export.

Run the Python test suite with:

```powershell
.venv\Scripts\python -m unittest discover
```
