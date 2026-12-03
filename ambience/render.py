"""Locally composite real footage onto a static ambience scene."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import cv2
import numpy as np


def smooth(low, high, values):
    fraction = np.clip((values - low) / (high - low), 0, 1)
    return fraction * fraction * (3 - 2 * fraction)


def read_config(path):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    for name in ("background", "footage"):
        config[name] = str((path.parent / config[name]).resolve())
    return config


def mask(width, height, points, feather):
    matte = np.zeros((height, width), np.uint8)
    vertices = np.round(np.asarray(points) * [width, height]).astype(np.int32)
    cv2.fillPoly(matte, [vertices], 255)
    if feather:
        matte = cv2.GaussianBlur(matte, (0, 0), max(0.5, feather * width))
    return matte.astype(np.float32) / 255


class FireSource:
    def __init__(self, path, seconds, crossfade, start=None):
        if not math.isfinite(seconds) or not math.isfinite(crossfade) or not 0 < crossfade < seconds:
            raise ValueError("Use a positive crossfade shorter than the loop.")
        capture = cv2.VideoCapture(path, cv2.CAP_FFMPEG)
        if not capture.isOpened():
            raise ValueError(f"Cannot open footage: {path}")
        self.fps = capture.get(cv2.CAP_PROP_FPS)
        self.frames = []
        try:
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                self.frames.append(cv2.resize(frame, (640, round(frame.shape[0] * 640 / frame.shape[1])),
                                              interpolation=cv2.INTER_AREA))
        finally:
            capture.release()
        fade = max(2, round(crossfade * self.fps))
        length = round(seconds * self.fps)
        if not 0 < fade < length:
            raise ValueError("Crossfade must be shorter than the loop.")
        last = len(self.frames) - length - 1
        if last < fade:
            raise ValueError("Footage must cover the loop and crossfade duration.")
        if start is None:
            features = np.array([cv2.resize(frame, (24, 14), interpolation=cv2.INTER_AREA)
                                 for frame in self.frames], dtype=np.float32)
            positions = range(fade, last + 1)
            def score(offset):
                a = features[offset - fade:offset]
                b = features[offset + length - fade:offset + length]
                return float(np.abs(a - b).mean() + abs(a.mean() - b.mean()))
            self.start = min(positions, key=score)
            print(f"Source start {self.start / self.fps:.3f}s, overlap score {score(self.start):.2f}", flush=True)
        else:
            self.start = round(start * self.fps)
            if not fade <= self.start <= last:
                raise ValueError("Configured start leaves too little head or tail footage.")
        self.fade = fade / self.fps
        self.seconds = seconds

    def frame_at(self, time):
        def sample(position):
            index = int(position)
            amount = position - index
            return cv2.addWeighted(self.frames[index], 1 - amount, self.frames[index + 1], amount, 0)
        primary = sample(self.start + time * self.fps)
        if time < self.seconds - self.fade:
            return primary
        overlap = time - self.seconds + self.fade
        secondary = sample(self.start + (time - self.seconds) * self.fps)
        weight = 0.5 - 0.5 * math.cos(math.pi * overlap / self.fade)
        return cv2.addWeighted(primary, 1 - weight, secondary, weight, 0)


class Scene:
    def __init__(self, config, size, source):
        self.config, self.size, self.source = config, size, source
        width, height = size
        image = cv2.imread(config["background"])
        if image is None:
            raise ValueError("Cannot open the background image.")
        ih, iw = image.shape[:2]
        ratio = min(iw / width, ih / height)
        crop_w, crop_h = round(width * ratio), round(height * ratio)
        x, y = (iw - crop_w) // 2, (ih - crop_h) // 2
        self.background = cv2.resize(image[y:y+crop_h, x:x+crop_w], size, interpolation=cv2.INTER_LANCZOS4)
        fire = config["fire"]
        src_h, src_w = source.frames[0].shape[:2]
        fw = fire["scale"] * width
        fh = fw * src_h / src_w
        center = np.array([fire["x"] * width, fire["y"] * height])
        skew = fire.get("perspective", 0)
        corners = np.array([[-fw/2*(1-skew), -fh], [fw/2*(1-skew), -fh],
                            [fw/2, 0], [-fw/2, 0]], dtype=np.float32)
        angle = math.radians(fire["rotation"])
        corners = corners @ np.array([[math.cos(angle), math.sin(angle)],
                                       [-math.sin(angle), math.cos(angle)]], dtype=np.float32) + center
        lo = np.maximum(np.floor(corners.min(axis=0)).astype(int), 0)
        hi = np.minimum(np.ceil(corners.max(axis=0)).astype(int) + 1, size)
        self.fire_slice = np.s_[lo[1]:hi[1], lo[0]:hi[0]]
        self.fire_size = tuple(int(value) for value in hi - lo)
        self.transform = cv2.getPerspectiveTransform(
            np.float32([[0, 0], [src_w-1, 0], [src_w-1, src_h-1], [0, src_h-1]]),
            np.float32(corners - lo))
        edge = fire["feather"]
        yy, xx = np.mgrid[:src_h, :src_w].astype(np.float32)
        self.edge = (smooth(0, max(1, src_w*edge), np.minimum(xx, src_w-1-xx))
                     * smooth(0, max(1, src_h*edge*2), yy)
                     * smooth(0, max(1, src_h*edge), src_h-1-yy))[..., None]
        light = config["light"]
        self.lighting = None
        if light["enabled"] and light["strength"]:
            xx, yy = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
            radius = light["radius"] * width
            distance = ((xx-center[0])/radius)**2 + ((yy-center[1])/(radius*0.58))**2
            weight = np.exp(-distance * 2.6) * mask(width, height, light["mask"], 0.006)
            ys, xs = np.where(weight > 0.001)
            if len(xs):
                self.light_slice = np.s_[ys.min():ys.max()+1, xs.min():xs.max()+1]
                values = self.background[self.light_slice].astype(np.float32)
                material = np.sqrt(values / 255)
                self.lighting = (material * weight[self.light_slice][..., None] * light["strength"])
        self.effects = []
        self.cloud_plate = None
        for name in ("water", "clouds"):
            layer = config.get(name, {})
            if not layer.get("enabled"):
                continue
            if name == "clouds":
                self.cloud_plate = cv2.GaussianBlur(self.background, (0, 0), max(1, width / 540))
            weight = mask(width, height, layer["mask"], layer.get("feather", 0.008))
            ys, xs = np.where(weight > 0.003)
            if len(xs):
                area = np.s_[ys.min():ys.max()+1, xs.min():xs.max()+1]
                px, py = np.meshgrid(np.arange(xs.min(), xs.max()+1, dtype=np.float32),
                                     np.arange(ys.min(), ys.max()+1, dtype=np.float32))
                self.effects.append((name, layer["strength"], area, weight[area][..., None], px, py))

    def keyed(self, frame):
        fire = self.config["fire"]
        original = frame.astype(np.float32) / 255
        luma = original @ np.float32([0.0722, 0.7152, 0.2126])
        threshold = fire["threshold"]
        opacity = smooth(threshold, threshold + fire["softness"], luma)[..., None]
        temperature = fire["temperature"]
        balance = np.float32([1 - temperature * 0.45, 1 - temperature * 0.1, 1 + temperature * 0.35])
        gained = np.clip(np.maximum(0, original - threshold * 0.48) * balance * fire["brightness"], 0, 1)
        emission = gained * opacity * self.edge
        return emission, opacity * self.edge

    def frame(self, time):
        fire = self.config["fire"]
        canvas = self.background.copy()
        phase = math.tau * time / self.source.seconds
        for name, strength, area, weight, x, y in self.effects:
            scale = self.size[0] / 1920
            amplitude = strength * scale
            plate = self.background
            if name == "water":
                u, v = x / scale, y / scale
                dx = amplitude * (np.sin(v * 0.11 + phase * 4)
                                  + 0.45 * np.sin(u * 0.021 + v * 0.19 - phase * 7))
                dy = amplitude * 0.17 * np.sin(v * 0.15 + u * 0.014 - phase * 3)
            else:
                plate = self.cloud_plate
                dx = np.full_like(x, amplitude * np.sin(phase))
                dy = np.full_like(y, amplitude * 0.14 * (np.cos(phase) - 1))
            shifted = cv2.remap(plate, x + dx, y + dy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            change = (shifted.astype(np.float32) - plate[area]) * weight
            canvas[area] = np.clip(np.rint(canvas[area] + change), 0, 255)
        if not fire["enabled"]:
            return canvas
        emission, opacity = self.keyed(self.source.frame_at(time))
        if self.lighting is not None:
            glow = emission.mean(axis=(0, 1))
            glow = np.minimum(glow * 12, 1.25) * np.float32([0.66, 0.91, 1.0])
            region = canvas[self.light_slice]
            canvas[self.light_slice] = np.clip(region + 255 * self.lighting * glow, 0, 255)
        if min(self.fire_size) <= 0:
            return canvas
        patch = canvas[self.fire_slice].astype(np.float32) / 255
        emitted = cv2.warpPerspective(emission, self.transform, self.fire_size)
        mode = fire["blend"]
        if mode == "screen":
            combined = patch + (1 - patch) * emitted
        elif mode == "add":
            combined = patch + emitted
        elif mode == "alpha":
            matte = cv2.warpPerspective(opacity, self.transform, self.fire_size)[..., None]
            combined = patch * (1 - matte) + emitted
        else:
            raise ValueError(f"Unknown blend mode: {mode}")
        canvas[self.fire_slice] = np.rint(np.clip(combined, 0, 1) * 255).astype(np.uint8)
        return canvas


def ffmpeg_path(explicit=None):
    candidates = sorted(Path("outputs/loop-tools").glob("ffmpeg/**/ffmpeg.exe"))
    found = explicit or shutil.which("ffmpeg") or (candidates[0] if candidates else None)
    if not found:
        raise ValueError("Install FFmpeg or pass --ffmpeg.")
    return Path(found).resolve()


def encode(config, output, size, fps, ffmpeg, repeats=1, sample=None, cpu=False):
    width, height = size
    duration = config["duration"]
    if min(size) < 2 or any(value % 2 for value in size) or min(fps, repeats) < 1:
        raise ValueError("Use positive FPS and repeats and even output dimensions.")
    count = round((sample[1] if sample else duration) * fps)
    if count < 1 or not output.suffix.lower() == ".mp4":
        raise ValueError("Choose a positive render duration and an MP4 output.")
    preview = output.with_name(output.stem + "-repeat.mp4")
    if any(p.resolve() in {Path(config["background"]).resolve(), Path(config["footage"]).resolve()}
           for p in (output, preview)):
        raise ValueError("Output must differ from input assets.")
    source = FireSource(config["footage"], duration, config["crossfade"], config.get("start"))
    scene = Scene(config, size, source)
    output.parent.mkdir(parents=True, exist_ok=True)
    codec = ["-c:v", "libx264", "-crf", "17", "-preset", "fast"] if cpu else [
        "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "constqp", "-qp", "12",
        "-g", str(count), "-no-scenecut", "1"]
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        video = Path(temporary) / "render.mp4"
        command = [str(ffmpeg), "-v", "error", "-f", "rawvideo", "-pixel_format", "bgr24",
                   "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "-",
                   *codec, "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(video)]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as process:
            try:
                for index in range(count):
                    time = ((sample[0] if sample else 0) + index / fps) % duration
                    process.stdin.write(scene.frame(time).tobytes())
                    if index % (fps * 5) == 0:
                        print(f"Frame {index + 1}/{count}", flush=True)
                process.stdin.close()
            except BaseException:
                process.kill()
                raise
            if process.wait():
                raise RuntimeError("FFmpeg encoding failed. Use --cpu if NVIDIA NVENC is unavailable.")
        if repeats > 1:
            repeated = Path(temporary) / "repeat.mp4"
            subprocess.run([str(ffmpeg), "-v", "error", "-stream_loop", str(repeats - 1), "-i", str(video),
                            "-c", "copy", "-movflags", "+faststart", str(repeated)], check=True)
            os.replace(repeated, preview)
        os.replace(video, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", nargs=2, type=int, default=[1920, 1080])
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--sample", type=float, nargs=2, metavar=("START", "SECONDS"))
    parser.add_argument("--ffmpeg")
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    try:
        encode(read_config(args.scene), args.output, tuple(args.size), args.fps,
               ffmpeg_path(args.ffmpeg), args.repeats, args.sample, args.cpu)
    except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
