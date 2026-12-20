# Sleepy Storykeeper

Turn bedtime-story briefs into narrated sleep videos with a looping campfire background, a welcome, timed chapters, and an optional music-only ending.

![Sleepy Storykeeper banner](sleepy-storykeeper-banner.png)

## Autonomous production

After the one-time setup below, run this command from the repository root in PowerShell.

```powershell
.venv\Scripts\python.exe run_pipeline.py
```

The command drafts and narrates roughly four hours of stories, generates the thumbnail, and renders the collection with the channel’s intro and campfire loop. It adds two to four hours of music alone and picks a random whole-minute end time within that range before uploading publicly to Sleepy Story Keeper. Routine production uses local model inference and requires zero Codex sessions, ChatGPT interactions, or cloud LLM requests.

For a desktop and laptop setup, [use the private Git handoff](docs/pipeline.md#desktop-and-laptop-git-handoff). The desktop refills Git, makes its own video from fresh local stories and artwork, then repeats. The laptop claims eight drafts and a thumbnail from Git for each video. Press **Ctrl+C** to pause and run the same command to resume.

```mermaid
flowchart LR
    A[Local Muse outline] --> B[Prose, continuity review and scene checkpoints]
    B --> C[Local Qwen narration]
    C --> D{Measured runtime in range?}
    D -->|Need more narration| A
    D -->|Ready| E[FFmpeg render and chapters]
    K[Local Krea and dark castle lettering] --> E
    E --> F[Media checks]
    F --> G[YouTube publish and verify]
```

### One-time setup

1. Before downloading the models, check free GPU memory with `nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv`. The default Muse model needs about 13.2 GiB of free VRAM under the pipeline's full GPU offload check. The reference hardware is an RTX 5080 with 16 GiB VRAM. Keep at least 24 GiB free on the output drive for a four-hour run, in addition to local model storage. Use the [installation guide](docs/installation.md) for Python 3.13, Git LFS, the NVIDIA driver, the production and Qwen environments, and the voice and channel media. The production command bundles FFmpeg through `imageio-ffmpeg`.
2. Install the [Windows x64 Vulkan build of llama.cpp b13358](https://github.com/ggml-org/llama.cpp/releases/tag/b13358). Extract the whole archive to `$env:LOCALAPPDATA\MuseGlimmerBenchmark\vulkan-ranged-b13358` so `llama-server.exe` and its DLLs sit together. Download the default weights into the Hugging Face cache with `.venv\Scripts\hf.exe download unsloth/Muse-Glimmer-30B-GGUF Muse-Glimmer-30B-UD-IQ3_XXS.gguf`. The runner supports `VIDEO_MUSE_SERVER` and `VIDEO_MUSE_WEIGHTS` for other locations. The explicit Gemma fallback accepts `VIDEO_GEMMA_SERVER` and `VIDEO_GEMMA_WEIGHTS`. [Production defaults](config/production.json)
3. Point `VIDEO_KREA_HOME` at the local Krea installation with `ComfyUI` and its `runtime` virtual environment. Its three weights are `krea2_turbo_fp8_scaled.safetensors` under `models/diffusion_models`, `qwen3vl_4b_fp8_scaled.safetensors` under `models/text_encoders`, and `qwen_image_vae.safetensors` under `models/vae`. Production starts ComfyUI on loopback in offline mode. It uses the approved After Dark prompt, lettering reference, and eight-step 1280×720 workflow.
4. Follow the [YouTube setup](docs/pipeline.md#upload-to-youtube) to configure the OAuth client. The routine command uses the saved token in `.youtube/token.json`, or the path in `VIDEO_YOUTUBE_TOKEN`, and opens browser sign-in when authorization is needed. Keep credentials and upload receipts out of source control.
5. Run a dependency check and a smoke test before production. The smoke test generates one two-scene story, renders it, and checks the configured YouTube account without uploading.

### Commands and recovery

```powershell
.venv\Scripts\python.exe run_pipeline.py --check
.venv\Scripts\python.exe run_pipeline.py --smoke-test
.venv\Scripts\python.exe run_pipeline.py --no-publish
.venv\Scripts\python.exe run_pipeline.py --duration-minutes 30 --no-publish
.venv\Scripts\python.exe run_pipeline.py --resume
.venv\Scripts\python.exe run_pipeline.py --resume production-YYYYMMDD-HHMMSS-ID
.venv\Scripts\python.exe run_pipeline.py --model gemma --no-publish
```

Set `VIDEO_VOICE_PYTHON` if the Qwen interpreter is outside `.venv-qwen`. Default duration, scene limits and inference settings are in [config/production.json](config/production.json). Muse uses temperature 0.72, top-p 0.95, min-p 0.05, 8,192 context tokens, and a separate 220-token reasoning allowance.

For unattended recurring production, run the same command from Windows Task Scheduler with the repository as its working directory and the production Python interpreter. This machine's **Sleepy Story Keeper Production** task runs Wednesdays at 4 AM Eastern in the signed-in Windows session. It resumes the latest incomplete standard run before starting a new one.

Every run has a folder under `outputs/pipeline/production-*`. It contains the configuration snapshot, manifest and report, numbered story folders with scene state and editorial attempts, audio, source art and final thumbnail, render logs, final video, metadata and chapters. A publishing run also keeps a resumable upload receipt. Use the manifest to identify the failed stage and resume the same run after resolving it. If YouTube reports an expired upload session, check Studio for the existing upload before attempting a new one.

The terminal and `stories-and-narration.log` show scene and story completion times, reused checkpoints, narration chunk counts, and finished audio durations. The terminal and manifest also show how long each pipeline stage took.

Publishing runs verify the configured channel before generation and open a resumable upload session when the finished export is ready. If the saved token is missing or Google rejects its refresh grant, preflight opens Google sign-in in your browser. Select the Sleepy Story Keeper channel to save the new authorization and continue the same run. Preflight stops the run if channel verification fails. When resuming a run with a saved upload session or video ID, preflight checks the channel and the publication stage uses the existing receipt. Run `--check` to verify local dependencies and the configured YouTube channel. The run completes once YouTube accepts the video and thumbnail and confirms the public visibility and metadata. YouTube processing continues independently, and the report records its status at handoff.

Scene and editorial retries are bounded. The continuity review combines deterministic checks for repeated passages, structure, length and state checkpoint validity with a local model review grounded in quoted prose. Review can miss semantic errors. The duration gate uses the measured narration and assembly timeline and stops publication outside the configured tolerance. Muse, Qwen and ComfyUI share the GPU sequentially. Close GPU-intensive applications if preflight reports insufficient VRAM.

Routine generation uses local files and no paid inference services. Normal costs are electricity, disk space and internet bandwidth. Google OAuth and the YouTube Data API are the external production dependencies and use the existing project quota. One-time setup may require downloading model weights and dependencies.

## Individual episodes and legacy tools

To prepare the stories and thumbnail first, then run narration, assembly, and YouTube upload in one background job, follow [Prepare and publish a video](docs/pipeline.md#prepare-and-publish-a-video).

The eight-hour assembly workflow uses at least eight distinct stories with a 30-minute target each, then adds sleep music to reach eight hours total.

1. **Create each episode.** Choose `fae` or `wizard`, start the background worker, and note the run ID. Review the transcript and narration at `review`.

```powershell
.venv\Scripts\python create_episode.py fae --brief "A lamplighter repairs the last light on a quiet bridge" --minutes 30 --background
.venv\Scripts\python video_pipeline.py status RUN_ID
```

2. **Assemble the collection.** Pass eight reviewed episode IDs in playback order. At `awaiting_thumbnail`, review the welcome script and the phone-size thumbnail. Hogwarts uses the [Hogwarts After Dark design](docs/pipeline.md#local-thumbnail-generation). Local Krea 2 Turbo makes the background, and the pipeline adds the gold lettering.

```powershell
.venv\Scripts\python combine.py COLLECTION_NAME ID_1 ID_2 ID_3 ID_4 ID_5 ID_6 ID_7 ID_8 --background
.venv\Scripts\python video_pipeline.py status COLLECTION_NAME
.venv\Scripts\python video_pipeline.py set-collection-thumbnail COLLECTION_NAME outputs/pipeline/COLLECTION_NAME/thumbnail-candidate.jpg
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
