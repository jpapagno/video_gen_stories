"""Stage the reusable Cozy Burrow shots and independent audio layers for Remotion."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

import imageio_ffmpeg
import numpy as np
from PIL import Image
from scipy.io import wavfile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from animation.cozy_burrow_intro import ART, FPS, SIZE, write_wav
from animation.cozy_burrow_v3 import LivingBurrow, guitar_bed, room_audio


SHOTS = (
    ("entrance", 0, 144), ("approach", 144, 275), ("record", 275, 366),
    ("chair", 366, 518), ("cubs", 518, 771), ("page", 771, 988), ("reveal", 988, 1032),
)
VIDEO_OPTIONS = ["-an", "-c:v", "libx264", "-threads", "4", "-preset", "fast", "-crf", "16",
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart"]


def stage_shots(ffmpeg, master, target):
    for name, start, end in SHOTS:
        destination = str(target / f"{name}.mp4")
        if name != "page":
            subprocess.run([*ffmpeg, "-i", str(master), "-vf",
                            f"trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS",
                            *VIDEO_OPTIONS, destination], check=True)
        else:
            scene = LivingBurrow()
            scene.book_text = Image.new("RGBA", SIZE)
            scene.illustration = Image.new("RGBA", scene.illustration.size)
            with subprocess.Popen([*ffmpeg, "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "1280x720",
                                   "-r", str(FPS), "-i", "-", *VIDEO_OPTIONS, destination],
                                  stdin=subprocess.PIPE) as process:
                for frame in range(start, end):
                    process.stdin.write(scene.turn_page(frame / FPS).convert("RGB").tobytes())
                process.stdin.close()
                if process.wait():
                    raise RuntimeError("Could not export the editable page plate")
        print(f"Staged {name}: {end-start} frames", flush=True)


def stage_voice(source, target):
    rate, audio = wavfile.read(source)
    if audio.ndim == 1:
        # Dual mono preserves the original narration level in the stereo mix.
        audio = np.column_stack((audio, audio))
    wavfile.write(target, rate, audio)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", type=Path, default=ROOT / "outputs/cozy-burrow/v3/cozy-burrow-intro-v3.mp4")
    parser.add_argument("--welcome", type=Path, default=ROOT / "outputs/cozy-burrow/v2/welcome.wav")
    parser.add_argument("--chapter", type=Path, default=ROOT / "outputs/cozy-burrow/v3/chapter-one.wav")
    parser.add_argument("--out", type=Path, default=ROOT / "remotion/public/cozy-burrow")
    args = parser.parse_args()
    for media in (args.master, args.welcome, args.chapter):
        if not media.is_file():
            parser.error(f"Source file doesn't exist: {media}")
    count, _ = imageio_ffmpeg.count_frames_and_secs(str(args.master))
    if count != SHOTS[-1][2]:
        parser.error(f"Expected the 1032-frame opening master, got {count} frames")
    args.out.mkdir(parents=True, exist_ok=True)
    ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    stage_shots(ffmpeg, args.master, args.out)
    stage_voice(args.welcome, args.out / "welcome.wav")
    stage_voice(args.chapter, args.out / "chapter-one.wav")
    shutil.copyfile(ART / "story.png", args.out / "story.png")
    write_wav(args.out / "guitar.wav", guitar_bed())
    room, (needle, paper) = room_audio()
    for name, audio in (("room", room), ("needle", needle), ("paper", paper)):
        write_wav(args.out / f"{name}.wav", np.column_stack((audio, audio)))
    print(f"Ready for Studio: {args.out}", flush=True)


if __name__ == "__main__":
    main()
