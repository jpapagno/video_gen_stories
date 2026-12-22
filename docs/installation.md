# Installation

## Requirements

Use Windows PowerShell, Python 3.13, Git, and enough disk space for model files plus generated audio and video. Standard production uses local Muse, Qwen and Krea. Follow the [production setup](../README.md#one-time-setup) for the Muse and Krea paths. Narration requires a CUDA-capable NVIDIA GPU and a compatible driver. Install Git LFS to fetch the bundled Fine-tuned Bookkeeper V1 adapter. The signed-in Codex CLI applies only to legacy writing and packaging commands.

Clone this repository using its GitHub **Code** URL, then `cd` into the cloned folder. Run all following commands there. No environment activation is necessary.

## CPU tools

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements-production.txt
.venv\Scripts\python -c "from faster_whisper.utils import download_model; download_model('base.en')"
.venv\Scripts\python -m story_creator.prepare --help
.venv\Scripts\python -m voice profile
```

`requirements-production.txt` installs the image, audio, local transcription and FFmpeg wrapper dependencies. `imageio-ffmpeg` supplies FFmpeg. Download `base.en` once per rendering machine. Subtitle generation uses the cached model offline.

## Voice inference environment

```powershell
py -3.13 -m venv .venv-qwen
.venv-qwen\Scripts\python -m pip install --upgrade pip
.venv-qwen\Scripts\python -m pip install torch==2.11.0 torchaudio==2.11.0 --index-url https://download.pytorch.org/whl/cu130
.venv-qwen\Scripts\python -m pip install -r voice/requirements-qwen.txt
.venv-qwen\Scripts\python -c "import torch; print(torch.__version__); print('CUDA available:', torch.cuda.is_available())"
```

These are the project's saved CUDA 13.0 package versions. If wheels or your driver are incompatible, consult the [official PyTorch installer](https://pytorch.org/get-started/locally/) before choosing a different build. `CUDA available: False` means the full narration runner cannot run in that environment; check the interpreter and GPU driver before rendering.

Download the official [Qwen3-TTS 1.7B Base cloning model](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base):

```powershell
.venv\Scripts\python -m voice download
```

The downloader resolves the current `main` revision, saves it under `media/qwen/Base`, and records the revision in `download-manifest.json`. It resumes partial tensor downloads and verifies published SHA-256 hashes. Inference uses local files.

To use **Fine-tuned Bookkeeper V1**, follow the [pinned Base download and adapter restore commands](../voice/README.md#another-voice). This profile uses the repaired epoch-2 checkpoint and reads at 90% of its generated pace with pitch preserved. For a new speaker, follow [Clone a voice by fine-tuning](../voice/README.md#clone-a-voice-by-fine-tuning).

## Collection media and YouTube

Save [Kevin MacLeod’s “Deep Relaxation” MP3](https://incompetech.com/music/royalty-free/mp3-royaltyfree/Deep%20Relaxation.mp3) at `assets/music/deep-relaxation.mp3` for collection assembly and the music-only ending. The repository includes the core intro at `assets/core-intro.mp4`. The [pipeline guide](pipeline.md#combine-episodes-into-a-video) explains where to attach the collection thumbnail. The campfire loop is included in the repository.

Install `requirements-youtube.txt` into `.venv` if you want to upload through the script. Follow the [Google OAuth setup and channel check](pipeline.md#upload-to-youtube) before the first upload.

Once setup is complete, use the [one-command production workflow](pipeline.md#run-the-full-pipeline) to generate, render, and publish a collection.

## Troubleshooting

- Missing module: run the matching install command with the same environment's Python used to run the module.
- Missing `media/qwen/Base`: finish the explicit model download before inference.
- Out of GPU memory. Close other GPU applications or try `--batch-size 1 --decoder-device cpu`. Generation still runs on CUDA.
- Existing output: choose a new filename. Use a new run ID when starting fresh.
