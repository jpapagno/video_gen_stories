# Local ambience compositor

This project composites real footage onto a fixed image using Python, OpenCV and FFmpeg. It runs on the local machine. The shipped scene uses a single flame-free castle landscape and one real fire clip. The desktop editor and CLI share the same render engine.

## Install and open

From the repository root, install OpenCV and Pillow into the existing environment. If pip is missing, run `.venv\Scripts\python -m ensurepip` first. The editor uses Tkinter from the standard Windows Python distribution.

```powershell
.venv\Scripts\python -m pip install opencv-python-headless Pillow
.venv\Scripts\python ambience/editor.py ambience/hogwarts.json
```

Use an FFmpeg build with NVIDIA NVENC, found on PATH or in the portable `outputs/loop-tools` installation. You can pass `--ffmpeg PATH` to either launcher. Select CPU in the editor or pass `--cpu` to export with libx264. OpenCV runs the local frame processing on the CPU while NVENC encodes on the GPU.

Click the preview at the base of the fire, then fine-tune placement and scale with the sliders. Toggle layers to compare changes, use Play loop to pause or resume, and save your configuration as JSON. Edit scene settings lets you change asset paths, mask polygons, and the timing and strength of the lake and cloud effects. The Export MP4 dialog supports 1080p and 4K and also saves a three-repeat preview.

## Batch export

```powershell
.venv\Scripts\python ambience/render.py ambience/hogwarts.json outputs/ambience/hogwarts-campfire.mp4 --repeats 3
.venv\Scripts\python ambience/render.py ambience/hogwarts.json outputs/ambience/campfire-4k.mp4 --size 3840 2160
```

The default export is 1920 × 1080, 30 FPS and H.264/yuv420p. Use `--sample START SECONDS` for short iterations, including a test across the join with `--sample 28 4`. Leave out `--sample` to get the configured loop duration. The video is silent.

## Configure a new scene

1. Duplicate `hogwarts.json` and change the background and footage paths. Paths resolve relative to the scene file. The background is center-cropped to the output aspect ratio. Use static images near the target resolution when possible.
2. Choose locked-off footage with dark surroundings and enough recording on either side of the desired cut. Set `duration` and `crossfade` in seconds. Remove the optional `start` field to search for the closest overlap by spatial appearance and average brightness. The tail fades into the source frames immediately before the new loop starts.
3. Set normalized fire position and width, rotation in degrees, perspective taper, color temperature, and the luma threshold and softness. Feathering gradually reduces the footage contribution at the frame edges. Screen works well for luminous elements. Add is brighter and alpha preserves darker material, which can reveal dark smoke or other source detail.
4. Place lighting masks over surfaces that face the fire. Polygon points are normalized to the frame. Brightness and color follow the keyed footage, scaled by material brightness and distance from the fire.
5. If needed, set the water polygon to cover only the lake. The circular displacement phase deforms the reflections already in the still. Set the cloud polygon over diffuse wisps away from foreground silhouettes. Cloud motion comes from displacing a low-pass version of the plate so fine stars remain visible. Both effects wind through integer cycles. Disable either layer for scenes without the corresponding surface.

## Sources and reference

Pexels clip 5592479, *A Bonfire Burning Against Black Background* by 8 K Lover of aerials and photography, was downloaded from the creator's listing on 2026-12-02. FFprobe measured the downloaded clip at 3840 × 2160, 24 FPS and 37.5 seconds. The other candidate runs 17 seconds. Inspection showed a locked viewpoint and black surroundings, with some flames touching the source frame edges. [Selected clip](https://www.pexels.com/video/a-bonfire-burning-against-black-background-5592479/) · [Shorter alternative](https://www.pexels.com/video/a-campfire-with-flames-and-logs-in-the-dark-18573685/)

Pexels allows commercial edits and explicitly permits incorporating its footage into your own YouTube video. Attribution is optional. Its license covers the stock clip. [Pexels License](https://www.pexels.com/license/) · [Commercial use guidance](https://help.pexels.com/hc/en-us/articles/360042295214-Can-I-use-the-photos-and-videos-for-a-commercial-project) · [Pexels YouTube guidance](https://help.pexels.com/hc/en-us/articles/360042827333-Can-I-upload-Pexels-images-and-videos-to-YouTube)

The flame-free background came from built-in ImageGen. Its [prompt](background-prompt.txt) is stored with the scene. The engine uses existing [OpenCV geometric transforms](https://docs.opencv.org/4.x/da/d54/group__imgproc__transform.html) and [FFmpeg blend and fade concepts](https://ffmpeg.org/ffmpeg-filters.html) with scene-driven masks and a custom loop selector.
