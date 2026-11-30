"""Animate the elder's reaching paw over the fixed book in the reading still."""

import argparse
import subprocess
from pathlib import Path

import numpy as np
from imageio_ffmpeg import get_ffmpeg_exe
from PIL import Image, ImageOps
from scipy.ndimage import map_coordinates

from animation.storytime_page_turn import FPS, SIZE, smooth


def render(source, output):
    still = np.asarray(
        ImageOps.fit(Image.open(source).convert("RGB"), SIZE, Image.Resampling.LANCZOS)
    )
    left, top, right, bottom = 330, 122, 477, 208
    y, x = np.mgrid[top:bottom, left:right].astype(float)
    # Taper the displacement through the sleeve and lock pixels on the book edge.
    reach = np.exp(-((x - 429) / 40) ** 2 - ((y - 166) / 27) ** 2)
    def page_edge(column):
        return 169 - (column - 448) * 0.30

    above_page = page_edge(x) - y
    reach *= np.clip(above_page / 11, 0, 1)
    reach *= np.clip((x - left) / 12, 0, 1) * np.clip((right - 1 - x) / 12, 0, 1)
    reach *= np.clip((y - top) / 9, 0, 1) * np.clip((bottom - 1 - y) / 9, 0, 1)
    fingers = reach * np.exp(-((x - 444) / 9) ** 2 - ((y - 172) / 9) ** 2)

    command = [
        get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "rawvideo",
        "-pix_fmt", "rgb24", "-s", f"{SIZE[0]}x{SIZE[1]}", "-r", str(FPS),
        "-i", "-", "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(output),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        frame = still.copy()
        for index in range(10 * FPS):
            time = index / FPS
            contact = smooth((time - 2.0) / 1.45) * (1 - smooth((time - 4.35) / 1.65))
            pinch = smooth((time - 3.2) / 0.35) * (1 - smooth((time - 4.25) / 0.35))
            offset = 1 - contact
            sample_x = x + 8 * offset * reach - 1.5 * pinch * fingers
            sample_y = y + 7 * offset * reach - 1.4 * pinch * fingers
            sample_y = np.where(
                above_page > 0, np.minimum(sample_y, page_edge(sample_x) - 0.5), y
            )
            for channel in range(3):
                frame[top:bottom, left:right, channel] = map_coordinates(
                    still[:, :, channel], [sample_y, sample_x], order=1, mode="nearest"
                )
            encoder.stdin.write(frame.tobytes())
        encoder.stdin.close()
        if encoder.wait():
            raise RuntimeError("FFmpeg could not encode the reading preview")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.source, args.output)
