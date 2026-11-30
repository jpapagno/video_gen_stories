"""Measure the active speech level used by the Bookkeeper finish."""
import argparse

import numpy as np
from faster_whisper.vad import VadOptions, get_speech_timestamps
from scipy.io import wavfile
from scipy.signal import resample_poly


def active_rms_dbfs(path):
    rate, pcm = wavfile.read(path)
    if rate != 24000 or pcm.ndim != 1 or pcm.dtype != np.int16 or pcm.size == 0:
        raise ValueError("Expected a nonempty 24 kHz mono PCM16 WAV")
    audio = pcm.astype(np.float32) / 32768
    spans = get_speech_timestamps(resample_poly(audio, 2, 3),
                                  VadOptions(min_silence_duration_ms=160, speech_pad_ms=40))
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(audio, (0, max(0, 1024 - len(audio)))),
                                                       1024)[::240]
    centers = (np.arange(len(frames)) * 240 + 512) / rate
    active = np.zeros(len(frames), dtype=bool)
    for span in spans:
        start = np.searchsorted(centers, span["start"] / 16000)
        end = np.searchsorted(centers, span["end"] / 16000, side="right")
        active[start:end] = True
    if not active.any():
        active[:] = True
    power = [np.var(frames[i:i + 4096][active[i:i + 4096]], axis=1)
             for i in range(0, len(frames), 4096)]
    return float(10 * np.log10(max(1e-10, np.mean(np.concatenate(power)))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav")
    print(active_rms_dbfs(parser.parse_args().wav))
