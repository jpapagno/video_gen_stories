# Video pipeline agent instructions

For a standard four-hour collection, run `.venv\Scripts\python.exe run_pipeline.py` from the repository root. The command drafts through local Muse, renders the existing production format, and publishes to the configured YouTube channel. It writes a manifest and report under `outputs/pipeline/production-*/`. Use its `--resume`, `--smoke-test`, and `--no-publish` options as needed.

The instructions below cover the individual episode, legacy collection, and recovery tools.

For production, review, assembly, or recovery, use the [pipeline guide](docs/pipeline.md) and run `video_pipeline.py` from the repository root with `.venv\Scripts\python`.

For a Hogwarts After Dark thumbnail, use `video_pipeline.py thumbnails get JOB_ID` with a stable job ID. It returns the oldest unused cover or generates one locally when the queue is empty. Use `thumbnails status` to inspect the queue without claiming a cover.

When the user authorizes both production and YouTube upload, follow [Prepare and publish a video](docs/pipeline.md#prepare-and-publish-a-video). Finish the drafts and thumbnail before starting the worker. Track the production run until it reports `complete` with the local video path and YouTube URL.

For a new video, produce at least eight distinct sleep stories. Automatic production creates eight stories with a 30-minute target each, then adds sleep music to reach eight hours total. Use a larger story count when requested. A request for a complete episode with a video export or upload uses this full workflow. A standalone story, transcript, or narration request can stop at its own deliverable.

1. **Produce.** Run `create_episode.py` once per story with the category and a distinct brief. For automatic video production, pass `--minutes 30 --background` for each story. Pass the version when specified. Use `create_transcript.py` or `create_voice.py` for a standalone transcript or narration task.
2. **Audition.** For a narration audition, use `create_transcript.py --minutes 1` with the brief, then render the result with `create_voice.py`.
3. **Track.** Capture the run ID and folder. Episode production writes the transcript and renders narration. At `review`, report the folder, asset names, and measured audio duration. On failure, inspect the logs, fix recoverable causes, and resume the same run.
4. **Combine.** Pass the reviewed episode IDs to `combine.py` in playback order. Use `--story-count` for a collection larger than eight. Start with `--background` and track the export by name. At `awaiting_thumbnail`, review the candidate at phone size, attach it with `set-collection-thumbnail`, and resume. The [thumbnail workflow](docs/pipeline.md#local-thumbnail-generation) uses Hogwarts After Dark for new Hogwarts collections and keeps the sleeping-cast style available. Use `video_pipeline.py generate-thumbnail RUN_ID --seed SEED` for another local Krea render or `--background IMAGE` for existing letter-free artwork. For a standalone story request, leave the story at `review`. Report the final video, thumbnail, title, and description paths after confirming `complete`. The core intro crossfades into the shared [campfire loop](assets/scenes/hogwarts/campfire-loop.mp4), which plays through every story and the music tail.
5. **Extend.** Run `extend_sleep_music.py COLLECTION_NAME --background` after a collection under eight hours completes. Track `COLLECTION_NAME-8h` with the pipeline's status command. Report the extended export after it reaches `complete`.
6. **Upload when requested.** Verify the destination channel with `upload_youtube.py --check`. For an upload on completion, wait for the eight-hour export to reach `complete`, then run `upload_youtube.py` on that export. Use the upload receipt and `--status` to confirm the thumbnail, video ID, visibility, and YouTube processing.
