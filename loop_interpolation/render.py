"""Render and evaluate a cyclic RIFE interpolation on a local Vulkan GPU."""

import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageSequence


def rgb(image):
    rgba = image.convert("RGBA")
    return Image.alpha_composite(Image.new("RGBA", rgba.size, "black"), rgba).convert("RGB")


def read_frames(args):
    if args.input.is_dir():
        paths = sorted(
            (p for p in args.input.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}),
            key=lambda p: [int(s) if s.isdigit() else s.lower() for s in re.split(r"(\d+)", p.name)],
        )
        frames = []
        for path in paths:
            with Image.open(path) as image:
                frames.append(rgb(ImageOps.exif_transpose(image)))
        return frames
    with Image.open(args.input) as image:
        if getattr(image, "is_animated", False):
            return [rgb(frame) for frame in ImageSequence.Iterator(image)]
        left, top, right, bottom = args.trim
        gap_x, gap_y = args.gap
        width, extra_x = divmod(image.width - left - right - gap_x * (args.columns - 1), args.columns)
        height, extra_y = divmod(image.height - top - bottom - gap_y * (args.rows - 1), args.rows)
        if extra_x or extra_y or min(width, height) <= 0:
            raise ValueError("Sheet dimensions do not divide evenly after trim and gap.")
        return [
            rgb(image.crop((x, y, x + width, y + height)))
            for row in range(args.rows)
            for col in range(args.columns)
            for x, y in [(left + col * (width + gap_x), top + row * (height + gap_y))]
        ]


def run(command):
    result = subprocess.run([str(arg) for arg in command], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{command[0]} exited {result.returncode}: {result.stderr}")
    return result


def mask_from_config(size, config):
    mask = Image.new("L", size)
    for key, value in [("motion", 255), ("hold", 0)]:
        drawing = ImageDraw.Draw(mask)
        for polygon in config.get(key, []):
            drawing.polygon([tuple(point) for point in polygon], fill=value)
    return mask.filter(ImageFilter.GaussianBlur(config.get("feather", 0)))


def tool(name, override):
    path = override or shutil.which(name)
    if not path:
        raise ValueError(f"Executable {name} was not found. See --help for its path option.")
    return Path(path).resolve()


def verify(ffprobe, path, size, fps, count):
    result = run([ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
                  "-show_streams", "-of", "json", path])
    stream, = json.loads(result.stdout)["streams"]
    keys = ["codec_name", "pix_fmt", "width", "height", "avg_frame_rate", "nb_read_frames", "duration_ts", "time_base"]
    data = {key: stream[key] for key in keys}
    if ((data["codec_name"], data["pix_fmt"]) != ("h264", "yuv420p")
            or (data["width"], data["height"]) != size
            or Fraction(data["avg_frame_rate"]) != fps
            or int(data["nb_read_frames"]) != count
            or int(data["duration_ts"]) * Fraction(data["time_base"]) != Fraction(count, fps)):
        raise RuntimeError(f"FFprobe verification failed for {path}: {data}")
    return data


def statistics(values):
    return {"boundary": float(values[-1]), "median": float(np.median(values)),
            "p95": float(np.percentile(values, 95)), "maximum": float(np.max(values))}


def evaluate(frames, mask, regions):
    weights = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    held = np.asarray(mask) == 0 if mask is not None else None
    series = {"rgb_step": [], "brightness_step": []}
    if held is not None and held.any():
        series["held_region_step"] = []
    for name in regions:
        series[name + "_step"] = []
    hashes = set()
    previous = np.asarray(frames[0], dtype=np.int16)
    for frame in [*frames[1:], frames[0]]:
        pixels = np.asarray(frame, dtype=np.int16)
        hashes.add(hashlib.sha256(frame.tobytes()).digest())
        delta = pixels - previous
        absolute = np.abs(delta)
        series["rgb_step"].append(absolute.mean())
        series["brightness_step"].append(abs(delta.mean(axis=(0, 1)) @ weights))
        if "held_region_step" in series:
            series["held_region_step"].append(absolute[held].mean())
        for name, (left, top, right, bottom) in regions.items():
            series[name + "_step"].append(absolute[top:bottom, left:right].mean())
        previous = pixels
    return {**{name: statistics(steps) for name, steps in series.items()},
            "exact_duplicates": len(frames) - len(hashes)}


def render(args):
    frames = read_frames(args)
    if len(frames) < 2 or len({frame.size for frame in frames}) != 1:
        raise ValueError("At least two equally sized source frames are required.")
    count = args.fps * args.duration
    if count.denominator != 1 or count < 2:
        raise ValueError("FPS times duration must be an integer of at least two.")
    count = int(count)
    size = tuple(args.resolution) if args.resolution else tuple((dimension + 1) // 2 * 2 for dimension in frames[0].size)
    if min(size) < 2 or any(dimension % 2 for dimension in size):
        raise ValueError("Output dimensions must be positive even integers for yuv420p.")
    config = json.loads(args.config.read_text()) if args.config else {}
    mask = mask_from_config(frames[0].size, config) if "motion" in config else None
    reference = frames[config.get("reference", 0)]
    rife = tool("rife-ncnn-vulkan", args.rife)
    ffmpeg = tool("ffmpeg", args.ffmpeg)
    ffprobe = tool("ffprobe", args.ffprobe or shutil.which("ffprobe") or ffmpeg.with_name("ffprobe" + ffmpeg.suffix))
    model = (args.model or rife.parent / "rife-v4.6").resolve()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    preview = args.output.with_name(args.output.stem + "-preview.mp4")
    report = args.output.with_suffix(".json")
    review = args.output.with_name(args.output.stem + "-review.png")
    for path in (args.output, preview, report, review):
        if path.resolve() == args.input.resolve() or (
            args.input.is_dir() and path.resolve().is_relative_to(args.input.resolve())
        ):
            raise ValueError("Place all output files outside the input source.")
    rendered = []
    gpu_log = None
    with tempfile.TemporaryDirectory(prefix="rife-loop-") as temp:
        folder = Path(temp)
        source = []
        for index, frame in enumerate(frames):
            path = folder / f"source-{index:06}.png"
            frame.save(path)
            source.append(path)
        for index in range(count):
            left, numerator = divmod(index * len(frames), count)
            right = (left + 1) % len(frames)
            path = folder / f"frame-{index:06}.png"
            if numerator:
                result = run([rife, "-0", source[left], "-1", source[right], "-o", path,
                              "-m", model, "-g", args.gpu, "-s", f"{numerator / count:.9f}",
                              *(["-z"] if args.temporal_tta else [])])
                if gpu_log is None:
                    gpu_log = result.stderr.strip()
                    print(gpu_log, flush=True)
                with Image.open(path) as interpolated:
                    frame = interpolated.convert("RGB")
            else:
                frame = frames[left]
            if mask is not None and not args.no_stabilize:
                frame = Image.composite(frame, reference, mask)
            rendered.append(frame)
            ImageOps.pad(frame, size, method=Image.Resampling.LANCZOS).save(path)
            if index % 30 == 0:
                print(f"Rendered frame {index + 1}/{count}", flush=True)
        final_temp = folder / "loop.mp4"
        preview_temp = folder / "preview.mp4"
        run([ffmpeg, "-v", "error", "-framerate", str(args.fps), "-i", folder / "frame-%06d.png",
             "-c:v", "libx264", "-crf", "15", "-preset", "slow", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", final_temp])
        run([ffmpeg, "-v", "error", "-stream_loop", str(args.repeats - 1), "-i", final_temp,
             "-map", "0:v:0", "-c", "copy", "-movflags", "+faststart", preview_temp])
        metrics = {
            "source_frames": len(frames), "source_size": frames[0].size, "gpu_log": gpu_log,
            "source": evaluate(frames, mask, config.get("regions", {})),
            "render": evaluate(rendered, mask, config.get("regions", {})),
            "final_probe": verify(ffprobe, final_temp, size, args.fps, count),
            "preview_probe": verify(ffprobe, preview_temp, size, args.fps, count * args.repeats),
        }
        shutil.copyfile(final_temp, args.output)
        shutil.copyfile(preview_temp, preview)
    report.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    indices = [int(fraction * count) % count for fraction in (0.5, 0.625, 0.75, 0.875)]
    indices += [count - 2, count - 1, 0, 1]
    width, height = frames[0].size
    sheet = Image.new("RGB", (width * 4, (height + 18) * 2))
    drawing = ImageDraw.Draw(sheet)
    for tile, index in enumerate(indices):
        x, y = tile % 4 * width, tile // 4 * (height + 18)
        sheet.paste(rendered[index], (x, y))
        drawing.text((x + 4, y + height), f"Frame {index} / {count - 1}", fill="white")
    sheet.save(review)
    print(f"Verified {args.output} and {preview}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=4)
    parser.add_argument("--columns", type=int, default=4)
    parser.add_argument("--trim", type=int, nargs=4, default=(0, 0, 0, 0), metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    parser.add_argument("--gap", type=int, nargs=2, default=(0, 0), metavar=("X", "Y"))
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--duration", type=Fraction, default=Fraction(5))
    parser.add_argument("--resolution", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"))
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--rife", type=Path)
    parser.add_argument("--ffmpeg", type=Path)
    parser.add_argument("--ffprobe", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--no-stabilize", action="store_true")
    parser.add_argument("--temporal-tta", action="store_true")
    args = parser.parse_args()
    if (min(args.rows, args.columns, args.fps, args.repeats) < 1
            or args.gpu < 0 or min(*args.trim, *args.gap) < 0
            or args.output.suffix.lower() != ".mp4"):
        parser.error("Use positive grid, FPS and repeat values, nonnegative GPU, trims and gaps, and an MP4 output.")
    try:
        render(args)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
