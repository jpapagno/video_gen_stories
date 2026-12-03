# Local RIFE loop renderer

This workflow turns a static spritesheet, an animated GIF or WebP, or a directory of frames into a silent H.264 MP4 loop. It uses Python for extraction, compositing and validation, RIFE v4.6 for interpolation, and FFmpeg and FFprobe for export and verification.

## Installation

- Use the repository's Python virtual environment. If needed, install the Python dependencies with `.venv\Scripts\python -m pip install Pillow numpy`.
- Install [RIFE NCNN Vulkan](https://github.com/nihui/rife-ncnn-vulkan/releases/tag/20221029) and keep its bundled `rife-v4.6` directory alongside the executable or pass `--model`.
- Install [FFmpeg and FFprobe](https://www.gyan.dev/ffmpeg/builds/) and keep their binaries together or pass `--ffprobe` explicitly.
- Install a graphics driver with Vulkan support. Select the GPU index with `--gpu`. The first interpolation prints the Vulkan device list. The RTX 5080 on the production machine is device 0.

Put the executables on PATH or pass `--rife` and `--ffmpeg` with their paths. This machine's portable tools are under `outputs/loop-tools`.

## Render

Run from the repository root.

```powershell
$rife = (Get-ChildItem outputs/loop-tools/rife -Recurse -Filter rife-ncnn-vulkan.exe).FullName
$ffmpeg = (Get-ChildItem outputs/loop-tools/ffmpeg -Recurse -Filter ffmpeg.exe).FullName
.venv\Scripts\python loop_interpolation/render.py "C:\Users\jpapa\Downloads\Moonlit Castle Campfire Loop.gif" `
  --rife $rife --ffmpeg $ffmpeg --gpu 0 --fps 30 --duration 5 --resolution 822 458 `
  --config loop_interpolation/moonlit-castle.json --temporal-tta `
  --output outputs/moonlit-castle/moonlit-castle.mp4
```

- Static sheets use `--rows` and `--columns` and are read left to right, top to bottom. Use `--trim LEFT TOP RIGHT BOTTOM` for margins and `--gap X Y` for uniform separator widths in pixels. Tile dimensions must divide evenly.
- Animated files use decoded frame order. Directories use natural filename order. The renderer spaces source frames evenly around the cycle, including clips with mixed source delay metadata.
- FPS times duration must equal an integer frame count. RIFE v4.6 evaluates the corresponding fraction between neighboring source frames, including the last and first. Each output timestamp is sampled once. Resolution must be even. The renderer fits the source aspect ratio inside the requested canvas with padding when needed. Without a resolution it rounds source dimensions up to even values.
- For scene stabilization, optionally pass a JSON file modeled on `moonlit-castle.json`. The zero-based `reference` frame supplies stationary pixels. Draw `motion` polygons around moving areas at source resolution, then use `hold` polygons for stationary objects inside them. `feather` softens mask edges in pixels. Optional `regions` rectangles use left, top, right, bottom coordinates for review metrics. Use `--temporal-tta` for two-direction RIFE inference at additional GPU cost.

## Review and iterate

Open the six-repeat preview and concentrate on each five-second join. Use the contact sheet to inspect the last two and first two interpolated frames, as well as representative interior frames. Compare with a baseline made using `--no-stabilize` and a different output filename. Check the stationary regions and compare cloud, fire and water motion for morphing or frozen edges. Adjust polygons and feathering, then rerun.

Each render writes a JSON report with FFprobe validation for both MP4s, exact duplicate counts before encoding, and cyclic frame-to-frame RGB and brightness changes. Values report the boundary, median, 95th percentile and maximum. Boundary metrics include the final frame stepping to frame zero. Region metrics and visual review help distinguish residual source motion from mask or interpolation artifacts.

The root [project README](../README.md) covers the separate bedtime-story production pipeline.
