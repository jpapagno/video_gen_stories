# Video pipeline agent instructions

For production, review, assembly, or recovery, use the [pipeline guide](docs/pipeline.md) and run `video_pipeline.py` from the repository root with `.venv\Scripts\python`.

When the user authorizes both production and YouTube upload, follow [Prepare and publish a video](docs/pipeline.md#prepare-and-publish-a-video). Finish the drafts and thumbnail before starting the worker. Track the production run until it reports `complete` with the local video path and YouTube URL.

For a new video, produce eight distinct sleep-story episodes per video by default. Use a different story count when the user requests it. The eight-hour runtime target includes the music tail and is separate from the story count.

1. **Produce.** Run `create_episode.py` with the category and the user's brief. Start with `--background`. Pass the version and target minutes when specified. Use `create_transcript.py` or `create_voice.py` for a standalone transcript or narration task.
2. **Audition.** For a narration audition, use `create_transcript.py --minutes 1` with the brief, then render the result with `create_voice.py`.
3. **Track.** Capture the run ID and folder. Episode production writes the transcript and renders narration. At `review`, report the folder, asset names, and measured audio duration. On failure, inspect the logs, fix recoverable causes, and resume the same run.
4. **Combine.** Pass the eight reviewed episode IDs to `combine.py` in playback order. Pass `--story-count` with the requested count if the user specifies a different number. Start with `--background` and track the export by name. At `awaiting_thumbnail`, use built-in ImageGen with the collection's `thumbnail-prompt.txt`. The thumbnail is the only generated image. Check the exact wording, attach it with `set-collection-thumbnail`, and resume. For a production-only request, leave the episode at `review`. Report the final video, thumbnail, title, and description paths after confirming `complete`. The core intro crossfades into the shared [campfire loop](assets/scenes/hogwarts/campfire-loop.mp4), which plays through every story and the music tail.
5. **Extend.** Run `extend_sleep_music.py COLLECTION_NAME --background` after a collection under eight hours completes. Track `COLLECTION_NAME-8h` with the pipeline's status command. Report the extended export after it reaches `complete`.
