# Sleepy Story Keeper branding preview

**Title** Tomorrow Can Wait | Fall Asleep with Harry Potter Stories

**Theme** Comfort · **Hook** Rest Your Weary Mind · **Seed** 42

![1280 × 720 Harry Potter thumbnail proof](thumbnail_preview.png)

The artwork depicts Ron Weasley and Hermione Granger with the mantel clock in the mending room at twelve Grimmauld Place. ImageGen rejected the new sleeping-character request. This proof reuses the original story illustration, where Ron and Hermione are awake. The thumbnail verifies the hook, franchise label, branding badge, and placement. [Original artwork](thumbnail_artwork.png) · [Original artwork prompt](thumbnail_prompt.txt) · [Rejected request](thumbnail_attempted_prompt.txt) · [Current production prompt](thumbnail_production_prompt.txt)

![2560 × 1440 Sleepy Story Keeper banner](channel_banner.png)

Pillow rendered the reusable banner over the project’s existing Shire fireplace artwork. The name and tagline fit inside the central 1546 × 423 area. [Banner design brief](channel_banner_prompt.txt) · [Overlay configuration](channel_banner_overlay.json)

## Spoken intro and story opening

> If you’re tired in that way that makes even small things feel heavy, you can leave them where they are. Make yourself a warm corner under the covers. The night can hold everything else for a little while. We’ll spend that while in the mending room at twelve Grimmauld Place, where there’s a familiar place to sit and an evening moving at its own pace.

The 55-second sample uses Fine-tuned Bookkeeper V1 and the production audio finishing settings. The intro is about 27 seconds and the opening of *The Clock in the Mending Room* is about 26 seconds, with a short pause between them. Qwen rendered on CPU while the GPU was occupied. FFmpeg decoded both media files successfully. [Listen to the MP3](intro_preview.mp3) · [Watch the fireplace preview](fireplace_preview.mp4) · [Read the complete preview script](intro_preview.txt)

## Libraries and verification

- [20 complete spoken intros](all_intros.md) and [25 thumbnail hooks and 20 title templates](metadata_library.md), exported from the production library.
- [Seeded metadata examples from three franchises](sample_metadata.md) and [the preview manifest](preview_manifest.json).
- The script chooses and persists the metadata, drafts through the existing Codex writer, caches artwork and narration, builds thumbnails with Pillow, and hands eight stories to the existing collection and sleep-music renderers. The uploader records history after it confirms publication with the thumbnail.
- All 27 tests passed, including seeded selection, recent-history rotation, required cast data, provider caching, manifest replay, thumbnail dimensions and overlay drawing, and preview history isolation. Visual review confirmed the text and layout and found the characters awake in the imported artwork. Full production, a paid image provider and a live upload were outside this preview run.

## Reproduce

From the repository root, replay the saved preview:

```powershell
.venv\Scripts\python video_pipeline.py branded --resume artifacts/branding_upgrade
```

Render again in a separate folder with the same seed and the existing story and artwork:

```powershell
.venv\Scripts\python video_pipeline.py branded --franchise harry_potter --seed 42 --preview --story outputs/pipeline/wizard-22680b225e4e/story.txt --artwork artifacts/branding_upgrade/thumbnail_artwork.png --artwork-prompt artifacts/branding_upgrade/thumbnail_prompt.txt --inset-artwork --preview-cpu --video-preview --output artifacts/branding_upgrade-rebuild
```

New runs use the published history at launch. Replay uses the selections already saved in the manifest. Generation through the chat ImageGen tool remains a manual import path. A configured CLI image provider enables unattended artwork generation. [Pipeline commands](../../docs/pipeline.md#scripted-branded-production)
