# Changelog

## 2026-12-03

- Added a Lord of the Rings category with an original Middle-earth story prompt, Bag End image prompt and scene, and configurable welcome, thumbnail and YouTube metadata. Use `create_episode.py lotr` with a new Middle-earth brief and combine eight reviewed episodes.
- Reused the Bookkeeper voice, narration processing, intro, licensed music bed, FFmpeg encoding and eight-hour extension. The Shire scene uses the real Hogwarts fire source with scene-specific placement, reflected light and a masked cloud loop.
- Added `video_pipeline.py preview COLLECTION_NAME` to review the normal render before starting the long export.

## 2026-12-02

- Added a standalone Python renderer for animated image files, row-major spritesheets, and naturally ordered frame directories. Static sheets accept explicit border and grid spacing. Tested row-major extraction, separator removal, identical tile sizes, and natural filename ordering with a small generated sheet and frame directory.
- Checked the local Python environment and tool paths. Reused installed Pillow and NumPy, and installed portable RIFE NCNN Vulkan 20221029 and FFmpeg/FFprobe 9.1. RIFE device 0 was the NVIDIA GeForce RTX 5080.
- Inspected the supplied source and found a 411 × 229 GIF with 16 decoded frames and uniform 310 ms frame delays. The last-to-first RGB change was 9.04 on an 8-bit scale, versus a median of 6.18 across all source transitions. The source already contained complete frames and required no grid crop. It was read in place.
- Added uniform cyclic sampling with RIFE v4.6 at the fractional timestamps, including the last-to-first pair. Temporal test-time augmentation uses both time directions for prediction without reversing playback or duplicating the loop endpoint.
- Added a raw interpolation baseline and a scene-specific compositing pass. The compositing holds the castle, moon, prominent stars, tree, and rocks from the first frame and keeps motion in feathered areas around the fire, embers, clouds, and reflections. The fixed regions address background flicker visible in the source. The mask uses coordinates from this scene and needs to be adapted for other compositions.
- Added six-repeat previews by stream copy, decoded frame counts and exact stream duration checks using FFprobe, cyclic motion and luminance metrics, duplicate detection, and review sheets.
- Fixed a validation bug where a command-line resolution was compared as a list against FFprobe's size tuple. A separate five-frame smoke render verified the default even canvas and two-repeat export.

### Moonlit Castle evaluation

Compared the raw and stabilized renders using the frame review sheets and cyclic frame metrics. RGB steps below are mean absolute per-channel changes on an 8-bit scale.

| Metric | Raw RIFE | Stabilized RIFE |
| --- | ---: | ---: |
| Last-to-first RGB step | 0.558 | 0.292 |
| Median RGB step | 0.573 | 0.339 |
| Median castle RGB step | 0.394 | 0.0003 |
| Median moon RGB step | 0.588 | 0.0025 |
| Median foreground RGB step | 0.432 | 0 |
| Median fire RGB step | 2.525 | 2.519 |
| Median cloud RGB step | 0.843 | 0.842 |
| Median water RGB step | 0.362 | 0.322 |

The stabilized pass retained the flame and cloud movement in the sampled frames, with some reduction in water motion near the hold boundary. The loop boundary's brightness step was 0.013 on the same 8-bit scale, below the final loop's median of 0.051. Selected the stabilized pass.

FFprobe confirmed 822 × 458, H.264, yuv420p, 30 FPS, 150 frames and exactly 5 seconds. The stream-copied preview measured 900 frames and exactly 30 seconds. FFmpeg decoded-frame checksums confirmed 150 unique frames, six identical repetitions in the preview, and consecutive presentation timestamps in both files. The source file's SHA-256 stayed unchanged.

The output is a 2× upscale of the source. GIF palette banding and small changes in cloud shape remain visible, and the stabilization softens motion at some mask edges. The sampled review and frame metrics assess this five-second cycle. Over eight hours the same fire and cloud motion will repeat every five seconds.

## 2026-12-02 · Real footage ambience compositor

- Replaced the animation approach for the new scene with real stock fire from Pexels clip 5592479. Verified the download at 3840 × 2160, 24 FPS and 37.5 seconds. Documented the clip's license and the 17-second alternative in the [ambience guide](ambience/README.md).
- Created a flame-free 1672 × 941 still with built-in ImageGen. The low viewpoint, logs and foreground stone ring provide a matching place for the footage. Saved the prompt and scene separately from the engine.
- Rendered initial screen, additive and alpha trials. The initial screen composite had a cold, unlit foreground. Add looked harsher and alpha brought out dark source details. Kept screen, raised the key threshold, aligned the base against the logs and introduced feathering to handle flames touching the source boundaries. Saved the initial and lit videos plus matching blend comparison stills.
- Added masked, distance-based environmental lighting from the keyed frame's intensity and color. Reduced the final strength from 1.35 to 1.05 after the lit pass made the stones too bright in strong frames.
- Searched for matching 0.8-second overlaps and selected a source start at 5.583 seconds. A raised-cosine mix blends the tail into footage just before the start. The fire-only join sample measured a 2.67 mean absolute RGB step in the fire region, compared with a 2.96 95th-percentile step within that sample. Saved the join sample and contact sheet.
- After reviewing the fire composite, enabled masked periodic water displacement and low-frequency cloud movement. Moon and castle reflections bend with the lake. Static geometry is copied from the same plate for every render.
- Added a local Tk editor with click positioning, fire and light controls, layer switches, playback, JSON configuration save and MP4 export. A Tk smoke test loaded the scene, rendered a preview frame, and applied position and layer changes. A six-frame 4K smoke export verified H.264, yuv420p and 30 FPS.
- Compared NVENC variable bitrate against constant QP 12 with one GOP per loop. The decoded castle-region mean RGB step at the repeat boundary dropped from 0.663 to 0.035 on an 8-bit scale. The final fire-region join measured 2.74, compared with a 2.47 95th-percentile frame step. The join luma change was 0.032, below the 0.073 95th percentile. Kept the constant-QP render. Within the repeat, the decoded 30-second frame reproduced the initial frame at the review resolution.
- FFprobe verified the final 1920 × 1080 H.264/yuv420p MP4 at 30 FPS, 900 decoded frames and exactly 30 seconds. It also verified the 2700-frame, 90-second preview.
- Remaining limitations include slight flame overlap during the dissolve, cloud motion localized to the scene mask, and an upscale from the generated background's native resolution. Fire lighting uses 2D masks and falloff, so it does not model moving shadows or occluded surfaces in depth.

### Shared background for story collections

- Promoted the approved 30-second campfire render to `assets/scenes/hogwarts/campfire-loop.mp4` and made it the default for all new collections.
- Episode review now covers the transcript and narration. The collection thumbnail is the only image-generation step, and its prompt takes the first story's brief and genre as the setting reference.
- Assembly crossfades from the existing intro into a single continuous background stream across all stories. The music extension inherits the loop phase at the end of narration. Existing assembly presets with per-story illustrations can still render.
