"""Composite a single paper turn into the Cozy Burrow storytime preview."""

import argparse
import math
import subprocess
from pathlib import Path

import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter


SIZE = (768, 432)
FPS = 24
FRAME_BYTES = math.prod(SIZE) * 3
SPINE = ((342, 153), (358, 246))
RIGHT = ((436, 128), (463, 231))
LEFT = ((246, 145), (253, 249))


def mix(first, second, amount):
    return tuple(a + (b - a) * amount for a, b in zip(first, second))


def smooth(value):
    value = max(0, min(1, value))
    return value * value * (3 - 2 * value)


def paper_layer(front, back, progress):
    """Project narrow strips from the spine out to the moving page edge."""
    angle = math.pi * progress
    direction = math.cos(angle)
    lift = math.sin(angle)
    edge = RIGHT if direction >= 0 else LEFT
    texture = front if direction >= 0 else back
    layer = Image.new("RGBA", SIZE)
    strips = 32

    def point(row, u):
        x, y = mix(SPINE[row], edge[row], abs(direction) * u)
        curl = math.sin(math.pi * u / 2) * lift
        return x + 10 * curl, y - (33 if row == 0 else 13) * curl

    for strip in range(strips):
        u0, u1 = strip / strips, (strip + 1) / strips
        quad = (point(0, u0), point(0, u1), point(1, u1), point(1, u0))
        x0, y0 = map(math.floor, map(min, zip(*quad)))
        x1, y1 = map(math.ceil, map(max, zip(*quad)))
        if x1 <= x0 or y1 <= y0:
            continue
        width = texture.width
        band = texture.crop((round(u0 * width), 0, round(u1 * width), texture.height))
        if direction < 0:
            band = band.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            quad = (quad[1], quad[0], quad[3], quad[2])
        # Invert the projective map for Pillow's output-to-input sampler.
        matrix, targets = [], []
        for (x, y), (u, v) in zip(quad, ((0, 0), (band.width, 0), (band.width, band.height), (0, band.height))):
            x, y = x - x0, y - y0
            matrix.extend(((x, y, 1, 0, 0, 0, -u * x, -u * y), (0, 0, 0, x, y, 1, -v * x, -v * y)))
            targets.extend((u, v))
        try:
            coefficients = np.linalg.solve(matrix, targets)
        except np.linalg.LinAlgError:
            continue
        patch = band.transform(
            (x1 - x0, y1 - y0), Image.Transform.PERSPECTIVE, coefficients,
            Image.Resampling.BICUBIC,
        )
        layer.alpha_composite(patch, (x0, y0))
    return layer


def render(source, output):
    ffmpeg = get_ffmpeg_exe()
    decoded = subprocess.check_output(
        [ffmpeg, "-loglevel", "error", "-i", str(source), "-vf", "scale=768:432", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    )
    frames = [
        Image.frombytes("RGB", SIZE, decoded[i : i + FRAME_BYTES])
        for i in range(0, len(decoded), FRAME_BYTES)
    ]
    still = frames[0].convert("RGBA")
    front = still.transform(
        (128, 128), Image.Transform.QUAD,
        (*SPINE[0], *SPINE[1], *RIGHT[1], *RIGHT[0]), Image.Resampling.BICUBIC,
    )
    back = still.transform(
        (128, 128), Image.Transform.QUAD,
        (*SPINE[0], *SPINE[1], *LEFT[1], *LEFT[0]), Image.Resampling.BICUBIC,
    )
    back = ImageEnhance.Color(back.transpose(Image.Transpose.FLIP_LEFT_RIGHT)).enhance(0.62)
    back = Image.blend(back, Image.new("RGBA", back.size, "#d7b98c"), 0.17)

    book_mask = Image.new("L", SIZE)
    ImageDraw.Draw(book_mask).polygon(
        [(162, 197), (211, 196), (217, 127), (322, 102), (375, 88),
         (450, 91), (485, 157), (490, 247), (454, 268), (226, 272), (165, 255)],
        fill=255,
    )
    book_mask = book_mask.filter(ImageFilter.GaussianBlur(8))
    paw_mask = Image.new("L", SIZE)
    ImageDraw.Draw(paw_mask).polygon(
        [(365, 119), (371, 110), (389, 102), (418, 99), (430, 104),
         (438, 115), (438, 128), (431, 135), (423, 134), (415, 127), (389, 127), (381, 132)],
        fill=255,
    )
    ImageDraw.Draw(paw_mask).polygon(
        [(204, 210), (223, 213), (241, 221), (258, 227), (273, 234),
         (274, 243), (268, 250), (250, 254), (228, 252), (209, 244)],
        fill=255,
    )
    paw_mask = paw_mask.filter(ImageFilter.GaussianBlur(1))

    command = [
        ffmpeg, "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", "768x432", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
        "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for index, frame in enumerate(frames):
            time = index / FPS
            progress = 0.53 * smooth((time - 2.1) / 2.4) + 0.47 * smooth((time - 4.5) / 1.3)
            scene = Image.composite(still, frame.convert("RGBA"), book_mask)
            if progress > 0:
                scene.alpha_composite(paper_layer(front, back, progress))
                scene.paste(still, (0, 0), paw_mask)
            encoder.stdin.write(scene.convert("RGB").tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("FFmpeg could not encode the page-turn preview")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.source, args.output)
