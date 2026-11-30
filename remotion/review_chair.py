"""Check the rendered chair shot and produce a contact sheet for visual review."""
import argparse
import math
from pathlib import Path
import subprocess

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--frames", type=int, default=120)
    args = parser.parse_args()
    frames = imageio_ffmpeg.read_frames(str(args.video), pix_fmt="rgb24")
    info = next(frames)
    if info["size"] != (1280, 720) or info["fps"] != 24:
        raise ValueError(f"Unexpected render size or frame rate: {info}")
    changes = []
    selections = []
    previous = None
    for index, raw in enumerate(frames):
        image = Image.frombytes("RGB", info["size"], raw)
        sample = np.asarray(image.resize((320, 180)), dtype=np.int16)
        if previous is not None:
            changes.append(float(np.abs(sample - previous).mean()))
        previous = sample
        if index % 3 == 0 or index == args.frames - 1:
            selections.append((index, image.crop((375, 115, 1205, 610)).resize((280, 167))))

    count = len(changes) + 1 if previous is not None else 0
    if count != args.frames:
        raise ValueError(f"Expected {args.frames} frames, found {count}")
    largest = int(np.argmax(changes)) + 1
    if max(changes) > 5:
        raise ValueError(f"Possible camera or pose discontinuity at frame {largest}: {max(changes):.2f}")

    columns = 5
    cell_width, cell_height = 280, 187
    board = Image.new("RGB", (cell_width * columns, cell_height * math.ceil(len(selections) / columns)), "#241811")
    draw = ImageDraw.Draw(board)
    for index, (number, frame) in enumerate(selections):
        x, y = index % columns * cell_width, index // columns * cell_height
        board.paste(frame, (x, y + 20))
        draw.text((x + 7, y + 3), f"{number:03d}   {number / 24:.2f}s", fill="#ffe1b1")
    sheet = args.video.with_name(f"{args.video.stem}-review.jpg")
    board.save(sheet, quality=93)

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    audio = subprocess.check_output([ffmpeg, "-nostdin", "-v", "error", "-i", str(args.video), "-map", "0:a:0",
                                     "-f", "s16le", "-"])
    peak = int(np.abs(np.frombuffer(audio, dtype="<i2").astype(np.int32)).max())
    if peak == 0 or peak >= 32767:
        raise ValueError(f"Silent or clipping audio: peak {peak}")
    print(f"Decoded {count} frames. Largest camera or pose change {max(changes):.2f} at frame {largest}.")
    print(f"Review the paw plants, torso, and chair arm in {sheet}")


if __name__ == "__main__":
    main()
