# Video pipeline agent instructions

For onboarding, production, review, assembly, or recovery, use the [pipeline guide](docs/pipeline.md) and run `video_pipeline.py` from the repository root with `.venv\Scripts\python`.

For a new video, produce eight distinct sleep-story episodes per video by default. Use a different story count when the user requests it. The eight-hour runtime target includes the music tail and is separate from the story count.

1. **Produce.** Run `create_episode.py` with the category and the user's brief. Start with `--background`. Pass the version and target minutes when specified. Use `create_transcript.py` or `create_voice.py` for a standalone transcript or narration task.
2. **Audition.** Use the legacy `onboard` command when an audition is requested. Supply the draft config, category, version, and brief, and start with `--background`.
3. **Track.** Capture the run ID and folder. Use built-in ImageGen with `story-art-prompt.txt` to make the text-free illustration. At `awaiting_artwork`, attach it with `set-episode-art` and resume the run. At `review`, report the folder, asset names, and measured audio duration. On failure, inspect the logs, fix recoverable causes, and resume the same run.
4. **Combine.** Pass the eight reviewed episode IDs to `combine.py` in playback order. Pass `--story-count` with the requested count if the user specifies a different number. Start with `--background` and track the export by name. At `awaiting_thumbnail`, use built-in ImageGen with the first story's illustration as the reference and the collection's `thumbnail-prompt.txt`. Check the exact wording, attach it with `set-collection-thumbnail`, and resume. For a production-only request, leave the episode at `review`. Report the final video, thumbnail, title, and description paths after confirming `complete`.
5. **Extend.** Run `extend_sleep_music.py COLLECTION_NAME --background` after a collection under eight hours completes. Track `COLLECTION_NAME-8h` with the pipeline's status command. Report the extended export after it reaches `complete`.

## Review animation changes

Before handing back an animation change, run the relevant interaction tests, render the changed sequence, and visually inspect the rendered transitions and object contacts. Check consecutive frames around any reported issue, including near-side occlusion, paw placement, and weight shifts. Fix failures and repeat the render and review before calling the change finished. The Cozy Burrow chair review commands are in [the Remotion guide](remotion/README.md).
