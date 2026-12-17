# Voice

Production narration supports fixed-reference profiles and fine-tuned profiles made with local Qwen3-TTS 1.7B. Use the fine-tuning workflow below when creating a new reusable voice.

## Clone a voice by fine-tuning

Use a single-speaker English recording and a short, clean reference clip of the same speaker. Set up the CPU and Qwen environments and download Qwen Base as described in [installation](../docs/installation.md). Cache the English Whisper model and install the Qwen training helpers once:

```powershell
.venv\Scripts\python -c "from faster_whisper.utils import download_model; print(download_model('base.en'))"
git clone https://github.com/QwenLM/Qwen3-TTS.git media/qwen/finetune-upstream
git -C media/qwen/finetune-upstream checkout 022e286b98fbec7e1e916cb940cdf532cd9f488e
```

Start a new clone from the repository root. The reference can be an excerpt of the source. An optional `--captions` path takes YouTube JSON3 captions with word timestamps. Without captions, local Whisper supplies the timings and transcript. Use `--audition` with an unseen script to check a specific delivery, and `--finish-profile bookkeeper-v2` if you want the same EQ and level settings as the Bookkeeper audition.

```powershell
.venv\Scripts\python fine_tune_voice.py start quiet-narrator-v1 narrator.wav --reference reference.wav --background
.venv\Scripts\python fine_tune_voice.py status quiet-narrator-v1
```

The command segments the recording near quiet boundaries, cross-checks clip text with Whisper, and holds out source clips for validation. It encodes the audio with Qwen's 12 Hz tokenizer, then trains a rank-16 adapter for two epochs at `2e-5`. Training uses batch size two, four-step gradient accumulation, and the aligned codec targets used for **Fine-tuned Bookkeeper V1**. The original Bookkeeper run used 395 training clips and 16 holdouts. To repeat that split, pass the original source and its JSON3 captions with `--holdout-minute 12 --holdout-minute 30 --holdout-minute 48 --holdout-minute 66`.

At `review`, the run folder contains `audition.wav`, a Whisper transcript check, the training losses under `training-1/`, and a reusable `profile.json`. Listen to the audition before selecting the profile for production. The audition and subsequent renders use serial 60-word chunks and the saved checkpoint. A transcript check measures intelligibility. Use the recording to judge the speaker match and delivery.

```powershell
.venv\Scripts\python create_voice.py story.txt --profile-file outputs/voice/finetunes/quiet-narrator-v1/profile.json --out narration.wav
```

To use it in new episodes, set the category's `voice` to the path to that profile relative to the category config. If a run fails, check the logs and run `.venv\Scripts\python fine_tune_voice.py resume quiet-narrator-v1 --background`. The command reuses finished stages. An interrupted training attempt with saved epochs is kept on disk and a new attempt starts from Base. Keep the run folder for future renders because the profile points to its checkpoint.

## Render narration

Use [the pipeline guide](../docs/pipeline.md) to create narrated episodes and assemble a collection.

From the project root after following [installation](../docs/installation.md):

```powershell
# Explicit download on a fresh installation; already installed on this laptop.
.venv\Scripts\python -m voice download

# Inspect the active default speaker; no GPU/model load.
.venv\Scripts\python -m voice profile

# Validate input/profile, then listen to a preview before a full render.
.venv\Scripts\python -m voice narrate episodes/my-episode/fixed-story.txt --out outputs/voice/my-preview.wav --plan-only
.venv-qwen\Scripts\python -m voice narrate episodes/my-episode/fixed-story.txt --out outputs/voice/my-preview.wav --preview-chunks 2
.venv-qwen\Scripts\python -m voice narrate episodes/my-episode/fixed-story.txt --out outputs/voice/my-episode.wav
```

**Fine-tuned Bookkeeper V1** is the default. Select an explicit profile with `--profile`. The historical `wizard` profile uses the synthetic V2 low-rounded reference in `assets/voices/wizard/reference.wav`.

Text preparation belongs to `story_creator`; pass its fixed story. Narration does not rewrite or expand text.

## Identity, settings and resuming

`speaker.py` verifies the reference before inference. It creates the speaker-conditioning prompt once, saves its tensors locally, and reuses that prompt on subsequent runs. Saved prompts are keyed by profile/reference and model fingerprints, and loaded as tensor/dictionary data with `weights_only=True`. Changed reference bytes cause a clear error, rather than silently selecting another speaker.

`narrate.py` calls Qwen's `generate_voice_clone` for fixed references and `generate_custom_voice` for fine-tuned checkpoints. Fixed-reference profiles default to 90-word chunks and batch size two. Fine-tuned profiles made by this workflow use 60-word chunks and batch size one. CUDA decodes the speech tokens by default. Chunks are joined with 0.6-second gaps. If a chunk hits the token cap, narration retries that chunk in shorter segments with the same voice settings and keeps previously cached audio.

The `fixed-speaker-v2` recipe includes the batch size and decoder device, along with the model fingerprint, reference, text, and sampling settings. A batch with missing audio is regenerated in its original order, and completed chunk files are reused. The default command also resumes an existing serial CPU-decoder cache if no GPU cache exists. Both `voice narrate` and `create_voice.py` accept `--batch-size 1 --decoder-device cpu` to use the original recipe explicitly or reduce GPU memory use. Use a new filename for a different take when final audio already exists. The final JSON receipt records the exact recipe and chunk cache.

For batch-one Bookkeeper runs with CUDA inference and CUDA audio decoding, the shared renderer checks the CUDA-graph predictor against stock Qwen on the first uncached passage in each narration process. It reuses the stock samples for that passage and enables graph replay for the rest when the samples match exactly. Unsupported stacks, failed graph execution, or a mismatch use the stock predictor. Desktop, laptop and standalone production call this same renderer.

### Benchmark inference

Pause a production voice worker on the same machine before benchmarking. The benchmark uses the existing GPU lock and saves a new local folder under `outputs/pipeline/voice-benchmarks/` with timings, GPU memory, output hashes and finished comparison WAVs.

```powershell
.venv-qwen\Scripts\python.exe -m voice.benchmark --suite desktop
```

The default `core` suite covers stock GPU decoding, stock CPU decoding, the fixed predictor loop and CUDA graphs. The `desktop` suite adds batching, CPU thread count, cuDNN attention priority, TF32 and static-cache experiments. Each mode uses the same bundled original passages and voice profile. The [initial desktop benchmark](../artifacts/narration-decoder-benchmark.md) used production passages.

Add `--limit 2` to reproduce the [two-passage desktop comparison](../artifacts/narration-decoder-desktop.json). Repeat `--mode` to select comparisons, or supply `--profile` and `--text` to test another saved model and transcript. Stock GPU runs first for codec-token and PCM comparisons. Keep the same passages and profile across machines. Compare each candidate with the stock reference on its own machine. To add another strategy, define its mode in [benchmark.py](benchmark.py) and share model loading, sampling, and output verification with the existing comparisons.

A fixed speaker reference substantially reduces identity drift; it does not guarantee identical accent strength, expression, pronunciation or pace in every passage. Listen to previews and review joins before publication.

## Another voice

The saved [Fine-tuned Bookkeeper V1 profile](profiles/fine_tuned_bookkeeper_v1.json) uses the repaired epoch-2 checkpoint, the Bookkeeper V2 EQ and level settings, and a pitch-preserving tempo of 0.90×.

On a fresh checkout, fetch the saved adapter with Git LFS, download the matching Qwen Base revision, and restore the merged model. The restore command checks the adapter and merged model checksums.

```powershell
git lfs pull --include="assets/voices/fine-tuned-bookkeeper-v1/adapter-epoch-2.safetensors"
.venv\Scripts\python -m voice.download --revision fd4b254389122332181a7c3db7f27e918eec64e3
.venv-qwen\Scripts\python -m voice.restore_bookkeeper
```

Use `--profile bookkeeper-v1` for **Bookkeeper V1**, the voice matched to the narrator around 10:00 in *The Borrowed Book*. Its [profile](profiles/bookkeeper-v1.json) pins the reference audio, seed, and EQ.

Use `--profile bookkeeper-v2` for **Bookkeeper V2**. It reuses the V1 reference and seed, with the [approved finish](profiles/bookkeeper-v2.json) that reduces louder reads and limits sharp peaks.

Use `--profile wizard-v2` for **Wizard V2**, the adjusted Sleepy Shack clone. Its [profile](profiles/wizard-v2.json) pins the reference WAV, transcript, sampling settings, and finishing recipe. The voice keeps its generated word timing, adds 550 ms where a sentence break can be aligned to a quiet gap, and uses a +1.2 dB boost at 2.8 kHz with a −2.25 dB high shelf at 5 kHz.

On a new machine, install the CPU production requirements and cache the pinned word-alignment model once before rendering Wizard V2. The render itself runs offline.

```powershell
.venv\Scripts\python -c "from faster_whisper.utils import download_model; download_model('Systran/faster-whisper-base.en', revision='3d3d5dee26484f91867d81cb899cfcf72b96be6c')"
```

## Check background progress

```powershell
.venv\Scripts\python -m voice.status --out outputs/voice/my-episode.wav
.venv\Scripts\python -u -m voice.status --out outputs/voice/my-episode.wav --watch
```

A background launch should save matching `.pid`, `.stdout.log` and `.stderr.log` companion files. Watch mode logs locally each hour and stops on completion/failure; it sends no chat notification. It requires the machine to stay awake.

## Verification

```powershell
.venv\Scripts\python -m unittest voice.test_speaker voice.test_status story_creator.test_prepare
```

See the [pipeline guide](../docs/pipeline.md) for story production and collection assembly.
