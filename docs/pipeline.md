# Video pipeline

Run the scripts from the repository root using the CPU environment described in [installation](installation.md).

## Run the full pipeline

After [production setup](../README.md#one-time-setup), run this command in PowerShell from the repository root.

```powershell
.venv\Scripts\python.exe run_pipeline.py
```

It writes roughly four hours of original Hogwarts After Dark stories with local Muse, narrates them with Qwen, and generates a thumbnail with local Krea. After the last story, music and the campfire loop continue for two to four more hours. Each run chooses a random whole-minute end time within that range and keeps that choice on resume. The pipeline renders ten companion Shorts after the long export, uploads the long video first, then publishes the Shorts with their thumbnails and creator comments. The report captures the long video's current processing status.

The spoken welcome invites listeners to subscribe and announces the first story by title. Both autonomous modes save the script as `welcome.txt` and use the welcome’s measured audio duration to time the first chapter.

New one-command production runs rotate through the [scenic thumbnail prompts](../config/production_thumbnail_scenes.json). The desktop shares the rotation between its local videos and the covers it makes for laptop handoff. Krea renders a single prominent subject on the right and leaves the left clear for the gold Hogwarts After Dark lettering. Production checks left-side brightness and right-side contrast and detail. On Windows it also uses local OCR to flag stray lettering behind the overlay. A failed candidate triggers another seed at 864p. If four candidates fail, the run stops at the thumbnail stage and saves its attempts in `thumbnail-plan.json`. Resume to try new seeds for the same scene. In-progress runs can reuse previously rendered covers.

Video titles rotate through the 100 editable hooks in [production_titles.txt](../config/production_titles.txt), with the first story's complete title as the centerpiece. Each machine prefers unused hooks, then the least recently used hook that fits within 100 characters. For especially long story names, the optional ending is dropped or a shorter hook is selected. The chosen title is saved in the run manifest so resuming does not change it. Hogwarts After Dark remains the thumbnail design, not a fixed video title prefix.

The run folder under `outputs/pipeline/production-*/` contains `final.mp4`, `captions.ass`, `captions.srt`, `thumbnail.jpg`, `manifest.json`, and `report.json`. The report includes the YouTube URL after a successful upload. Add `--no-publish` to produce the package locally, `--check` to verify dependencies and YouTube access, or `--smoke-test` for a short test without an upload. If a run fails, check its manifest and logs, fix the reported issue, and use `--resume RUN_ID` to continue with the saved settings and upload receipt. See [commands and recovery](../README.md#commands-and-recovery) for examples.

Run `.venv\Scripts\python.exe run_pipeline.py --resume` to continue the latest unfinished production run. To add missing Shorts to a finished production run, pass its ID with `--resume RUN_ID`. Resume reuses the validated long export and any saved upload receipts. The saved publishing mode controls whether it uploads the Shorts and posts their comments.

### Companion Shorts

Production renders ten vertical Shorts, each with a spoken opening followed by a 24- to 42-second excerpt. It samples separate narration windows and checks sentence boundaries against the saved script when available. The question fades as the story starts. When the story WAV is available, both voices play over one continuous music track. Older exports with only the finished audio mix use a short crossfade into the excerpt. The opening frame doubles as the custom thumbnail.

The intro and story both get the same automatic top-centered Segoe UI Semibold captions and soft halo used in the main video. Each Short has its own SRT and ASS beside the captioned MP4. Spoken openings, titles, descriptions, and creator comments each draw from 10,000 combinations assembled from editable [hook](../config/shorts_hooks.txt), [title](../config/shorts_titles.txt), [description](../config/shorts_descriptions.txt), and [secondary phrase](../config/shorts_copy.json) banks. Choices stay fixed when a run resumes.

Hogwarts Shorts use a [native portrait scene](../assets/scenes/hogwarts/shorts-campfire-portrait.png) with the flames from the landscape campfire loop composited over the foreground logs. The [original transparent Hogwarts After Dark lettering](../branding/thumbnail-references/hogwarts-after-dark-lettering-8h.png) stays in the upper left from the first frame through the end. The plate was made in ImageGen using this prompt.

> Create a native portrait 9:16 background plate for a soothing fantasy bedtime video. Photorealistic cinematic blue hour, Gothic wizarding castle across a still lake, a few warmly lit windows, mountain silhouettes, starry ink-blue sky. A complete low stone campfire ring and a few dark split logs on the shore, as the foreground anchor, warmly lit as if by a small unseen fire. The fire ring center must be horizontally centered at 49 percent from left and 79 percent from top, approximately 39 percent of frame width, with clear ground below it to the bottom. Show the complete stone ring and a complete well-framed castle in the upper right, both comfortably inside the vertical canvas. Leave the middle 30 to 64 percent vertically low contrast, mostly lake and dusk gradients, for later on-screen typesetting. No fire flames above the logs, no smoke, no flying sparks; the real animated flames will be composited in separately and need space above the logs. Quiet dark bedtime ambience, muted indigo and warm ember tones. No people, no text, no markings, no borders.

Preview three locally from any finished collection.

```powershell
.venv\Scripts\python.exe -m video_assembly.shorts COLLECTION_NAME
```

Use `--count 10` for a full preview batch or `--seed N --output PATH` to sample a fresh set. Preview output defaults to `shorts-preview-with-captions/` in the export folder. Production uses `shorts/`, including for `--no-publish` runs. The publishing machine needs Qwen, faster-whisper, and a local [`base.en` model cache](../voice/README.md). A smoke test skips Shorts.

After the parent upload, each Short gets its own resumable receipt and the full collection URL near the top of its description. The uploader waits for processing, applies the thumbnail, and posts one creator comment containing the same URL on public and unlisted adult-audience uploads. The comments permission uses `.youtube/token-manage.json` by default. Set `VIDEO_YOUTUBE_COMMENTS_TOKEN` to use another token file. The publisher records Short URLs and comment IDs in `shorts/published.json`. Resume a partial batch with the same command. To give viewers a clickable link in the Shorts player, set the full collection as the Related Video in YouTube Studio. [YouTube’s link guidance](https://support.google.com/youtube/answer/13748639) · [Related Video instructions](https://support.google.com/youtube/answer/14075157)

### Local subtitles

Production runs faster-whisper offline on the clean welcome and story WAVs. FFmpeg burns top-centered white Segoe UI Semibold with a faint halo and short fades into `final.mp4`. The music-only ending stays clear of text and uses the reusable encoded campfire loop after the next loop boundary. Resume reuses completed transcriptions and assembly checkpoints. Cache `base.en` once on each rendering machine during [installation](installation.md#cpu-tools).

The subtitle prototype can preview a different look using an earlier clean export.

```powershell
$run = 'outputs/pipeline/production-RUN_ID'
.venv\Scripts\python.exe scripts/subtitle_prototype.py $run outputs/subtitles/preview --start 45 --seconds 60 --burn-in
.venv\Scripts\python.exe scripts/subtitle_prototype.py $run outputs/subtitles/full --mkv
```

Set `--start` to a story's `start_seconds` in the run's `final.json` to preview its opening. `--burn-in` produces an MP4 with visible captions. `--mkv` copies the video and audio and adds a selectable ASS track. Omit both flags to generate the sidecar files alone. Use `--from-srt` with a previous export's SRT and the same video interval to apply the style again without retranscribing.

## Desktop and laptop Git handoff

Use a separate **private** Git repository, empty or initialized with a `main` branch. Both machines need push access. Set `VIDEO_HANDOFF_REPO` to that repository’s Git URL in each PowerShell session. Install Muse and Krea on the desktop. On the laptop, set up the production and Qwen environments, Bookkeeper voice, intro, background loop, and music. Set up [YouTube authorization](#upload-to-youtube) on the laptop for publishing.

```powershell
# Desktop
$env:VIDEO_HANDOFF_ROLE = 'desktop'
.venv\Scripts\python.exe run_pipeline.py

# Laptop
$env:VIDEO_HANDOFF_ROLE = 'worker'
.venv\Scripts\python.exe run_pipeline.py

# Either machine
.venv\Scripts\python.exe run_pipeline.py --handoff status
```

To make the bare command default to a role for this checkout, run `git config --local video.handoffrepo QUEUE_URL` and `git config --local video.handoffrole desktop` on the desktop. Use `worker` on the laptop. Environment variables take precedence over these settings, and `--handoff desktop`, `--handoff worker`, and `--handoff standalone` override the role for one invocation. Use `--handoff refill` to stock Git only. Existing commands with `--resume`, `--check`, `--smoke-test`, or `--duration-minutes` still operate on the standalone pipeline. Keep a stable laptop hostname or set `VIDEO_HANDOFF_WORKER` to a unique name so the same laptop can recover its claim.

Both roles check Git on startup and keep running until you press **Ctrl+C**. Add `--once` to complete one desktop refill-and-video cycle, one laptop batch, or one refill-only pass. An idle laptop or refill-only process polls Git every 45 seconds. Run one production pipeline at a time under each Windows account.

- The desktop refills Git to 32 available drafts and four thumbnails in `harry-potter/thumbnails-iconic/`. Once the queue is full, it generates fresh local stories and artwork for its own video. It saves the export under `outputs/pipeline/production-*/` and checks Git again after completing the video. Use `--no-publish` for local desktop exports. Update both checkouts for the new cover queue. Existing claims still recover their originally assigned covers.
- The laptop takes the oldest eight drafts and the oldest thumbnail. One Git commit adds a receipt under `harry-potter/claims/` and removes those inputs from the active queue. Git history retains the claimed inputs for recovery. Other story types can have their own queue folders when their production settings are added.
- Both machines use the same [Bookkeeper renderer](../voice/README.md#benchmark-inference) with batch size 1, GPU audio decoding, and a CUDA-graph predictor that checks sample parity against stock Qwen. A worker can finish an existing CPU-decoder cache. The laptop assembles exactly eight stories and adds the same randomized music-only ending after the measured narration. After the public upload is verified, the receipt records the video URL, narration durations, and music-only duration. Use `--no-publish` for a local render that still consumes the eight drafts.
- Press **Ctrl+C** once to pause. On restart, the desktop checks the queue, then resumes its unfinished local video with the saved settings. The laptop resumes its existing claim with the same worker identity and publication mode. Keep the local run folders until work completes so the pipeline can reuse narration, render checkpoints where available, and the upload receipt. Raw audio, video, models, and OAuth credentials stay on the machine that uses them.

## Scripted branded production

`video_pipeline.py branded` selects a theme, thumbnail hook, title, and spoken intro before drafting. It takes eight configured 30-minute briefs through the existing Codex writer, Bookkeeper narration, franchise background, collection renderer, and eight-hour music extension. It writes the package locally unless you pass `--upload-visibility`. Upload uses the configured Sleepy Story Keeper YouTube OAuth channel and requires existing non-interactive authorization.

```powershell
.venv\Scripts\python video_pipeline.py branded --franchise harry_potter --seed 42
.venv\Scripts\python video_pipeline.py branded --resume RUN_ID
.venv\Scripts\python video_pipeline.py branded --resume RUN_ID --regenerate thumbnail --artwork LETTER_FREE_ART.png --artwork-prompt ORIGINAL_PROMPT.txt
```

New branded runs generate letter-free artwork with [local Krea 2 Turbo](#local-thumbnail-generation). To choose a different provider, pass `--artwork-provider PATH_TO_PROVIDER_JSON`. The JSON sets `model`, `attempts` (1–3), `timeout_seconds`, and an `argv` array with absolute executable and script paths and stand-alone `{prompt}` and `{output}` arguments. The subprocess reads the saved prompt and writes artwork to the supplied output path. To use existing artwork, pass `--artwork` with the original `--artwork-prompt`.

```powershell
.venv\Scripts\python video_pipeline.py branded --franchise harry_potter --seed 42 --preview --story PATH_TO_STORY_TXT --artwork LETTER_FREE_ART.png --artwork-prompt ORIGINAL_PROMPT.txt --video-preview --output artifacts/my-preview
.venv\Scripts\python video_pipeline.py branded --banner --output artifacts/my-banner
```

Preview uses the source episode's voice profile when available and reads only the full intro and a sentence-bounded excerpt. Use `--preview-cpu` when the narration GPU is occupied. The seeded selections, prompts, model settings, cache records and validation results are in the manifest. Resume accepts a run ID or a path. Thumbnail regeneration of a completed run refreshes local media. If a video is already on YouTube, update its thumbnail there separately.

Edit [content.json](../branding/content.json) to add hooks, title templates and complete intros with stable IDs. The selector prefers themes used least in the last eight publications and rotates their fields away from recent picks. [franchises.json](../branding/franchises.json) holds the official name, actual setting, named cast and distinct briefs. Drafts must mention both configured leads. Hogwarts runs use the [Hogwarts After Dark thumbnail style](#local-thumbnail-generation) with a rotating subheading. Other franchises use the sleeping-cast design. Published history records a video after YouTube confirms a public or unlisted upload with its thumbnail. Preview leaves history alone.

The legacy manual production commands below remain available for existing runs.

Create new reusable voice clones with [the fine-tuning workflow](../voice/README.md#clone-a-voice-by-fine-tuning). It produces a voice profile that you can select for standalone narration or in a category config.

## Prepare and publish a video

Use this workflow when the user authorizes an upload and specifies its YouTube visibility. Verify the saved OAuth token with the [upload check](#upload-to-youtube) before launching the worker.

1. Create each story with `create_episode.py --transcript-only --background`. Wait for `draft`, then review each run's `story.txt`.
2. Run `prepare-video` with the episode IDs in playback order. It uses the [reviewed local Krea workflow](#local-thumbnail-generation) by default. At `awaiting_thumbnail`, check `thumbnail_visual_review` and review the reported phone preview for crop and exact wording. Review the welcome at the reported path.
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

Create eight distinct episodes and combine the reviewed IDs. At `awaiting_thumbnail`, review the Krea thumbnail candidate and use `video_pipeline.py preview COLLECTION_NAME` to review the mix and first story before rendering the collection. The preview uses the normal intro, welcome, mixer, resolution, frame rate and encoder. It includes up to 30 seconds of the first story and saves `preview.mp4`. After checking it, attach the thumbnail, resume the collection and extend it to eight hours. The themed package includes YouTube tags in `packaging.json`.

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

This eight-hour assembly workflow targets eight distinct 30-minute sleep stories, then adds sleep music to reach eight hours total. Create and review at least eight stories, then pass their IDs in playback order. For a standalone story, stop at `review`.

```powershell
.venv\Scripts\python combine.py COLLECTION_NAME EPISODE_ID_1 EPISODE_ID_2 EPISODE_ID_3 EPISODE_ID_4 EPISODE_ID_5 EPISODE_ID_6 EPISODE_ID_7 EPISODE_ID_8 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME
```

[`combine.py`](../combine.py) enforces the eight-story minimum, verifies each story and narration WAV against the review hashes, and plans one thumbnail for the whole video. For a larger collection, pass `--story-count` with that count and supply the matching number of IDs.

The run folder contains `welcome.txt` by the time it reaches `awaiting_thumbnail`. The [welcome template](../prompts/video-pipeline/collection-welcome.txt) greets the listener, gives them a moment to get comfortable, introduces the story world, invites them to subscribe and suggest future stories, and announces the first story by title before narration begins. You can edit `welcome.txt` before the welcome WAV is rendered. Separate spoken beats with blank lines.

At `awaiting_thumbnail`, open `thumbnail-phone.jpg` and check the scene, crop, and wording. Hogwarts collections use the scenic Hogwarts After Dark design. Other collections use the sleeping-cast design. Attach the reviewed candidate or another suitable image.

```powershell
.venv\Scripts\python video_pipeline.py set-collection-thumbnail COLLECTION_NAME outputs/pipeline/COLLECTION_NAME/thumbnail-candidate.jpg
.venv\Scripts\python video_pipeline.py resume COLLECTION_NAME
```

If the approved image uses different wording, include `--headline "EXACT HOOK"` when attaching it so the video copy uses the wording on the image. New video titles include the collection's genre label, such as **Harry Potter Sleep Stories** or **ACOTAR-Inspired Sleep Stories**.

Assembly renders the collection welcome once with the first episode's voice profile, adding 1.25 seconds of silence at blank lines. [The collection renderer](../video_assembly/collection.py) fades the welcome in two seconds after playback starts, crossfading from the core clip's audio. The renderer slows the [core intro](../assets/core-intro.mp4) picture so it plays for ten seconds before a one-second crossfade into the shared [campfire loop](../assets/scenes/hogwarts/campfire-loop.mp4). The first story begins after the opening picture transition and at least two seconds after the welcome ends. The campfire plays continuously through the stories and the five-second narration gaps. The [ambient bed](../assets/music/deep-relaxation.mp3) continues through the narration gaps. Download Kevin MacLeod’s “Deep Relaxation” to that path. FFmpeg repeats it from the beginning at the end of each pass, and the description credits the track under CC BY 4.0.

The [collection copy prompt](../prompts/video-pipeline/collection-copy.txt) receives the finished thumbnail and ordered story list. The package contains `final.mp4`, `thumbnail.jpg`, `title.txt`, `final-description.txt`, and a render manifest. The description uses the render's measured runtime and chapter times.

## Local thumbnail generation

Use `video_pipeline.py generate-thumbnail` with a run ID to replace a candidate, or `--output` to make a standalone thumbnail. New Hogwarts runs and standalone thumbnails default to **Hogwarts After Dark**. The compositor uses [the transparent lettering from the published thumbnail](../branding/thumbnail-references/hogwarts-after-dark-lettering-8h.png), including the original gold title and flourishes. The preset reuses the extracted subheading and footer when their wording matches. Custom subheadings and footers use the configured serif. The [artwork prompt](../prompts/video-pipeline/hogwarts-after-dark.txt) keeps moonlit architecture and amber windows on the right with open space for the lettering.

### Thumbnail queue

```powershell
.venv\Scripts\python video_pipeline.py thumbnails get JOB_ID
.venv\Scripts\python video_pipeline.py thumbnails status
.venv\Scripts\python video_pipeline.py thumbnails fill --count 10
```

`get` gives a job the oldest unused cover and prints JSON with its finished thumbnail, phone preview, letter-free artwork, and prompt. When the queue is empty, `get` creates and assigns a new cover with local Krea. Use the same job ID on retries to receive the same cover. `status` shows the queue without assigning anything. `fill` brings unused inventory up to the requested count and adds only the missing covers. The bank keeps both images and reservations in `outputs/pipeline/thumbnail-bank`.

Automatic Hogwarts collection and branded production runs reserve from the same queue and apply their selected subheading to the saved background. The finished bank thumbnails show **8+ Hours • Soft Voice** for eight-hour videos. Use the letter-free artwork when a video needs a different caption or duration. `generate-thumbnail` remains available for a custom scene, seed, or imported image.

### Custom thumbnail

```powershell
.venv\Scripts\python video_pipeline.py generate-thumbnail RUN_ID --seed 137
.venv\Scripts\python video_pipeline.py generate-thumbnail --output outputs/pipeline/snow-bridge-cover --scene "The snow-covered bridge and glowing Hogwarts gatehouse from across the ravine" --hook "Stories to Fall Asleep To" --details "8+ Hours • Soft Voice"
.venv\Scripts\python video_pipeline.py generate-thumbnail RUN_ID --background path/to/letter-free-art.png
```

Use `--seed` for another framing and `--scene` for a new location or viewpoint. A standalone seed also picks a starting scene when you omit `--scene`. To use a scene made in regular ChatGPT, ask for a letter-free 16:9 image with the strongest details on the right and supply it with `--background`. Imported backgrounds use the same compositor and can be reused with new text. Use `--details` for the gold line and supply the verified duration if you include one.

The command writes `thumbnail-candidate.jpg` at 1280 × 720, `thumbnail-phone.jpg` at 320 × 180, `thumbnail-artwork.png`, and `thumbnail-generation.json` with the artwork source, overlay, and hashes. Krea runs also save the exact model prompt and sampling settings. At phone size, check that all lines read clearly and the main silhouette is recognizable. Attach the candidate with `set-collection-thumbnail`, or pass it to `start-video`. If you changed the subheading, pass its wording as `--headline` at attachment. If Krea fails, see `thumbnail-generation.log` and use `--background` with a reviewed image.

### Sleeping-cast reference

Use `--style sleeping-cast` to recall the [original design](../branding/thumbnail-references/sleeping-cast.jpg) on a Hogwarts run. Its gold franchise name and rotating hook sit beside two characters with visibly closed eyes. The original room and overhead artwork templates remain in `prompts/video-pipeline`. Collections planned for this style save a scene distilled from the first story brief. Their automated review tries room seeds 42 and 137, then the overhead view with seed 42. It records its decisions in `thumbnail-review.json` and keeps the candidates in `thumbnail-review-samples/`. Previously planned runs use their saved style and prompt.

### Advanced Krea controls

| Control | What it changes |
| --- | --- |
| `--scene-file` | Supply a JSON object with `franchise`, `location`, `scene`, and optionally a `characters` object mapping names to visual descriptions and `framing` set to `room` or `overhead`. Start with the saved scene JSON to change the location, completed object, cast, or viewpoint. |
| `--prompt-file` | Send an exact artwork prompt to Krea. Use this to change camera distance, head support, face direction, lighting, or how much setting appears. |
| `--seed` | Change the initial noise for another composition from the same prompt. Keep the seed fixed when comparing prompt edits. |
| `--steps` | Change denoising iterations. The Turbo default is eight, with Euler, simple scheduling, and CFG 1. |
| `--resolution` | Change the Krea canvas at 16:9. The final JPEG remains 1280 × 720. Available sizes are `720p`, `864p`, and `1152p`. |

The compositor reads the palette, fonts, lettering width, and left-edge shading from [brand settings](../branding/brand.json). Krea receives the artwork description verbatim. ComfyUI also offers prompt enhancement, style LoRAs, and a separate image-style reference workflow for style exploration. [Krea prompting guide](https://github.com/krea-ai/krea-2/blob/main/docs/prompting.md) · [ComfyUI workflow reference](https://docs.comfy.org/tutorials/image/krea/krea-2)

An example scene file for a retake follows.

```json
{
  "franchise": "Harry Potter",
  "location": "a sheltered stone alcove on the covered bridge at Hogwarts",
  "scene": "An amber paper lantern hangs beneath a Gothic arch. Blue mist shows through the arch.",
  "characters": {
    "Ron Weasley": "ginger hair and freckles",
    "Hermione Granger": "wavy brown hair"
  }
}
```

```powershell
.venv\Scripts\python video_pipeline.py generate-thumbnail RUN_ID --style sleeping-cast --seed 137 --scene-file MY_SCENE.json
.venv\Scripts\python video_pipeline.py generate-thumbnail RUN_ID --seed 42 --prompt-file ARTWORK.txt --steps 8 --resolution 864p
```

The local installation is under `outputs/pipeline/ideogram46`. Set `VIDEO_KREA_HOME` for a different installation. If ComfyUI fails to stream the model weights through its host buffer, the renderer retries once with dynamic VRAM disabled. The installation needs a `runtime` Python environment with CUDA PyTorch and ComfyUI's dependencies, and a `ComfyUI` checkout with Krea 2 support. Use the [ComfyUI Krea 2 weights](https://huggingface.co/Comfy-Org/Krea-2) in the corresponding `ComfyUI/models` subdirectories.

- `diffusion_models/krea2_turbo_fp8_scaled.safetensors`
- `text_encoders/qwen3vl_4b_fp8_scaled.safetensors`
- `vae/qwen_image_vae.safetensors`

### Sleeping-cast research

The December 12, 2026 study checked public YouTube Data API statistics and current thumbnails for 11 Harry Potter sleep videos and four adjacent long-form sleep stories. It viewed them at 320 × 180. The sample included several close, same-channel comparisons and covered five Harry Potter channels. Current thumbnails and lifetime views can reflect different points in a video's life.

- **Make the world recognizable fast.** The Sleepy Shack’s three spring 2025 thumbnails all use large gold Harry Potter lettering and warm storybook interiors. *The Golden Trio* had 499k views, *The House Elves* had 215k, and *A Day at Hogwarts* had 108k. The trio thumbnail groups the cast around one glowing table. The others anchor the scene with a sleeping elf or a staircase. The similar branding across the three helps isolate a design convention, while their different subjects and reach limit any claim about what drove clicks. [Golden Trio](https://www.youtube.com/watch?v=EJ1x-KeBcuw) · [House Elves](https://www.youtube.com/watch?v=XP1bjG8cmTo) · [A Day at Hogwarts](https://www.youtube.com/watch?v=DqE40ZHyF7E)
- **Use one scenic cue with a strong silhouette.** Sleepy Cat’s sleeper train led the reviewed Harry Potter examples at 1.20M views and used the train and viaduct as its main scene. Snooze with Sam’s 478k-view five-hour story puts a castle on the skyline. Good Knights Sleep’s 337k-view four-story video uses a prominent castle and a clear *Bedtime Stories* label. Sleeping faces are the Sleepy Story Keeper design preference. A train, stone arch, or lamp can still carry the place cue. [Sleeper train](https://www.youtube.com/watch?v=o7ZSs0Ux0aM) · [Five-hour story](https://www.youtube.com/watch?v=9rqP0x3oV_I) · [Four Hogwarts tales](https://www.youtube.com/watch?v=Ay9nxw1vuXo)
- **Keep the warmth focused.** Get Sleepy’s *Rainy Day Bakery* had 5.74M views and uses two warm windows in a dark blue facade. Its four-hour fairytale collection had 4.34M with a clear castle and a short title. Good Knights Sleep also has two eight-hour Sherlock examples with a similar face-and-type treatment at 949k and 57k views. Public reach supports these as design references. A fixed-title Studio thumbnail test measures watch-time share for this channel. [Rainy Day Bakery](https://www.youtube.com/watch?v=C9np6f1PgMY) · [Four-hour fairytales](https://www.youtube.com/watch?v=kGz5Y_RFr7Y) · [Sherlock examples](https://www.youtube.com/watch?v=bMlRyCUcntQ) · [Victorian London](https://www.youtube.com/watch?v=nJAH6mfHfb0) · [YouTube Studio A/B testing](https://support.google.com/youtube/answer/16391400?hl=en)

### Sleeping-cast Krea trials

The first 30 local renders compared the previous full-brief prompt, static close and medium compositions, two additional approaches to pose and framing, and sampling changes. The three trial settings were the covered bridge, library window seat, and greenhouse. Review used the full-size image to confirm two sleeping faces and the phone preview to confirm that the scene cue and branding were legible.

The full-brief baseline missed the sleeping pose in all three cases. The static close and medium recipes each produced two acceptable sleeping scenes. Both drew open eyes on the bridge. Three curated room-view prompts produced sleeping scenes at seed 42, with smaller faces than the tighter shots. The bridge still needed a stronger fallback when its scene description came from the automatic planner. Of three further camera tests on that scene, the overhead pillow view showed both sleepers with their eyes shut and the lanterns still visible. On the tighter prompt, 12 steps or a larger canvas preserved the open-eye problem. The default stays at eight steps and 720p, with a viewpoint change built into the retry path.

The standard pipeline produced review-passing covers for the Moon-Glass library, the Astronomy Tower, and the covered bridge. On the bridge, the reviewer rejected both room-view seeds because the faces read as looking down. The overhead retry passed with both heads visibly supported and the lanterns still recognizable at 320 × 180.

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
