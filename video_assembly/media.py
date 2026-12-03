"""Inspect an encoded video with the bundled FFmpeg binary."""
import imageio_ffmpeg


def video_info(path):
    reader = imageio_ffmpeg.read_frames(str(path), pix_fmt="rgb24")
    try:
        info = next(reader)
        return {k: info.get(k) for k in ("size", "fps", "duration", "codec", "audio_codec")}
    finally:
        reader.close()
