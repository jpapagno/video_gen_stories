"""Align local narration to timed captions and render the approved subtitle style."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from difflib import SequenceMatcher
import re
import subprocess
import textwrap
import wave
from pathlib import Path

import numpy as np

from pipeline_io import read_json, write, write_json


MODEL = "base.en"
ASS_FILTER = "ass=captions.ass"
CAPTION_CRF = "16"
LANDSCAPE_LINE_WIDTH = 42


def require_local_model():
    from faster_whisper.utils import download_model
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        return download_model(MODEL, local_files_only=True)
    except LocalEntryNotFoundError as error:
        raise FileNotFoundError(
            'Local subtitle model missing. Cache it once with .venv\\Scripts\\python.exe -c '
            '"from faster_whisper.utils import download_model; download_model(\'base.en\')"'
        ) from error


def load_model(workers):
    from faster_whisper import WhisperModel

    return WhisperModel(require_local_model(), device="cpu", compute_type="int8", cpu_threads=4,
                        num_workers=workers, local_files_only=True)


def check_dependencies(ffmpeg):
    require_local_model()
    filters = subprocess.check_output([ffmpeg, "-hide_banner", "-filters"], text=True, timeout=15)
    if not re.search(r"^\s*\S+\s+ass\s", filters, re.MULTILINE):
        raise RuntimeError("Production subtitles require an FFmpeg build with the libass filter")


def script_path(path):
    if path.name == "narration.wav" and path.with_name("story.txt").is_file():
        return path.with_name("story.txt")
    return path.with_suffix(".txt")


def reference_script(path):
    reference = script_path(path)
    if not reference.is_file():
        return ""
    script = reference.read_text(encoding="utf-8-sig").strip()
    return (script.partition("\n\n")[2] or script) if reference.name == "story.txt" else script


def input_signature(path):
    stat = path.stat()
    return [str(path.resolve()), stat.st_size, stat.st_mtime_ns]


def build(ffmpeg, folder, tracks, duration, *, intro_until=0):
    """Reuse completed track transcription across assembly retries."""
    cache = folder / "subtitle-checkpoints"
    cache.mkdir(exist_ok=True)
    completed = {}
    pending = []
    for index, (source, offset, length) in enumerate(tracks):
        if offset >= duration:
            break
        source = Path(source)
        script = script_path(source)
        length = min(length, duration - offset)
        signature = [2, MODEL, input_signature(source), input_signature(script) if script.is_file() else None, length]
        checkpoint = cache / f"track-{index:02}.json"
        saved = read_json(checkpoint) if checkpoint.is_file() else {}
        if saved.get("inputs") == signature:
            completed[index] = saved["cues"]
        else:
            pending.append((index, source, length, signature, checkpoint))

    if pending:
        workers = min(3, len(pending))
        model = load_model(workers)

        def transcribe(item):
            index, source, length, signature, checkpoint = item
            cues = transcribe_track(model, ffmpeg, source, 0, 0, length)
            if not cues:
                raise ValueError(f"Local transcription found no captions in {source}")
            write_json(checkpoint, {"inputs": signature, "cues": cues})
            return index, cues

        with ThreadPoolExecutor(max_workers=workers) as pool:
            completed.update(pool.map(transcribe, pending))

    raw = sorted((start + offset, end + offset, text)
                 for index, (_, offset, _) in enumerate(tracks)
                 for start, end, text in completed.get(index, ()))
    cues = list(format_cues(raw, duration))
    if not cues:
        raise ValueError("The collection has no timed subtitles")
    write_srt(folder / "captions.srt", cues)
    write_styled_captions(folder / "captions.ass", cues, intro_until=intro_until)
    return {"srt": "captions.srt", "ass": "captions.ass", "cue_count": len(cues), "burned_in": True}


def read_audio(ffmpeg, path, start, duration):
    audio = subprocess.check_output([
        ffmpeg, "-v", "error", "-ss", str(start), "-i", str(path), "-t", str(duration),
        "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
    ])
    return np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768


def normalize(text):
    return re.sub(r"[^\w]", "", text.casefold())


def match_script(words, script):
    """Restore script spelling and punctuation where the audio supplies timing anchors."""
    reference = script.split()
    heard = [normalize(word.word) for word in words]
    expected = [normalize(word) for word in reference]
    alignment = SequenceMatcher(None, heard, expected, autojunk=False).get_opcodes()
    for index, (kind, start, end, first, last) in enumerate(alignment):
        if kind == "equal":
            for position, text in zip(range(start, end), reference[first:last], strict=True):
                words[position] = replace(words[position], word=text)
        if kind != "replace" or not 0 < index < len(alignment) - 1:
            continue
        before, after = alignment[index - 1], alignment[index + 1]
        before_count = before[2] - before[1]
        after_count = after[2] - after[1]
        if min(before_count, after_count) < 1 or before_count + after_count < 4:
            continue
        if end - start == last - first == 1 and SequenceMatcher(None, heard[start], expected[first]).ratio() >= 0.5:
            words[start] = replace(words[start], word=reference[first])
        elif last - first == 1 and "".join(heard[start:end]) == expected[first]:
            words[start] = replace(words[start], word=reference[first], end=words[end - 1].end)
            for position in range(start + 1, end):
                words[position] = replace(words[position], word="")
    return [word for word in words if word.word.strip()]


def split_phrase(phrase):
    while len(phrase) > 1:
        text = " ".join(item.word.strip() for item in phrase)
        if len(text) <= 78 and phrase[-1].end - phrase[0].start <= 6.8:
            break
        candidates = []
        for index in range(1, len(phrase)):
            left = " ".join(word.word.strip() for word in phrase[:index])
            if len(left) > 78 or phrase[index - 1].end - phrase[0].start > 6.8:
                break
            previous = phrase[index - 1].word.strip()
            following = phrase[index].word.strip().casefold()
            score = min(len(left), len(text) - len(left))
            if previous.endswith((",", ";", ":")):
                score += 20
            if following in {"and", "but", "with", "into", "while", "before", "after"}:
                score += 8
            if previous.casefold() in {"a", "an", "the", "of", "to", "her", "his", "its"}:
                score -= 20
            candidates.append((score, index))
        _, cut = max(candidates, default=(0, 1))
        yield phrase[:cut]
        phrase = phrase[cut:]
    if phrase:
        yield phrase


def group_words(words):
    phrase = []
    for word in words:
        if phrase:
            previous = phrase[-1]
            ending = previous.word.strip().rstrip("\"”’)")
            sentence_ended = ending.endswith((".", "?", "!")) and ending not in {"Dr.", "Mr.", "Mrs.", "Ms."}
            if sentence_ended or word.start - previous.end >= 0.65:
                yield from split_phrase(phrase)
                phrase = []
        phrase.append(word)
    yield from split_phrase(phrase)


def transcribe_track(model, ffmpeg, path, offset, start, duration):
    with wave.open(str(path), "rb") as wav:
        track_duration = wav.getnframes() / wav.getframerate()
    begin = max(0, start - offset)
    end = min(track_duration, start + duration - offset)
    if begin >= end:
        return []
    shift = offset + begin - start
    return [(first + shift, last + shift, text)
            for first, last, text in transcribe_excerpt(model, ffmpeg, path, begin, end - begin,
                                                       reference_script(path))]


def recognize(model, ffmpeg, path, start, duration, *, prompt=None):
    audio = read_audio(ffmpeg, path, start, duration)
    segments, _ = model.transcribe(audio, language="en", word_timestamps=True,
                                   vad_filter=True, condition_on_previous_text=False,
                                   initial_prompt=prompt)
    return [word for segment in segments for word in segment.words]


def transcribe_excerpt(model, ffmpeg, path, start, duration, script=""):
    print(f"Transcribing {path.parent.name}/{path.name} at {start:.2f}s", flush=True)
    words = recognize(model, ffmpeg, path, start, duration)
    words = match_script(words, script)
    cues = [(phrase[0].start, phrase[-1].end, " ".join(word.word.strip() for word in phrase))
            for phrase in group_words(words)]
    print(f"Finished {path.parent.name}/{path.name} ({len(cues)} cues)", flush=True)
    return cues


def timestamp(seconds, precision, separator):
    units = round(max(0, seconds) * precision)
    whole, fraction = divmod(units, precision)
    minutes, second = divmod(whole, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02}:{minute:02}:{second:02}{separator}{fraction:0{len(str(precision)) - 1}}"


def write_styled_captions(path, cues, *, intro_until=0, portrait=False):
    width, height, side, top = (1080, 1920, 110, 294) if portrait else (1920, 1080, 190, 94)
    ass = [textwrap.dedent(f"""\
        [Script Info]
        ScriptType: v4.00+
        PlayResX: {width}
        PlayResY: {height}
        ScaledBorderAndShadow: yes
        WrapStyle: 2

        [V4+ Styles]
        Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
        Style: Sleep,Segoe UI Semibold,62,&H00FFFFFF,&H00FFFFFF,&H780E111A,&HFF000000,0,0,0,0,100,100,0.3,0,1,1.7,0,8,{side},{side},{top},1
        Style: Halo,Segoe UI Semibold,62,&HFFFFFFFF,&HFFFFFFFF,&HB4FFF9F1,&HFF000000,0,0,0,0,100,100,0.3,0,1,3.0,0,8,{side},{side},{top},1

        [Events]
        Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text""")]
    for start, end, lines in cues:
        fade_in = min(240, round((end - start) * 250))
        fade_out = min(320, round((end - start) * 300))
        if not portrait:
            lines = wrap_caption(" ".join(lines), LANDSCAPE_LINE_WIDTH)
        styled = r"\N".join(line.replace("\\", "＼").replace("{", "｛").replace("}", "｝") for line in lines)
        timing = f"{timestamp(start, 100, '.')},{timestamp(end, 100, '.')}"
        # Keep intro captions below the crescent moon for the life of each cue.
        margin_v = 178 if start < intro_until else 0
        for layer, style, blur in ((0, "Halo", 4.5), (1, "Sleep", 0)):
            ass.append(f"Dialogue: {layer},{timing},{style},,0,0,{margin_v},,"
                       rf"{{\fad({fade_in},{fade_out})\blur{blur}}}{styled}")
    write(path, "\n".join(ass))


def wrap_caption(text, width):
    lines = textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False)
    if len(lines) == 2:
        words = text.split()
        cut = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(text) / 2))
        return [" ".join(words[:cut]), " ".join(words[cut:])]
    return lines


def format_cues(cues, duration, *, width=LANDSCAPE_LINE_WIDTH):
    for index, (first, last, text) in enumerate(cues):
        next_start = cues[index + 1][0] if index + 1 < len(cues) else duration + 0.10
        start = max(0, first - 0.10)
        end = min(duration, next_start - 0.10, max(last + 0.34, first + 1.25))
        if end - start < 0.40:
            continue
        yield start, end, wrap_caption(text, width)


def read_srt(path):
    def seconds(stamp):
        hour, minute, second = stamp.replace(",", ".").split(":")
        return int(hour) * 3600 + int(minute) * 60 + float(second)

    for block in path.read_text(encoding="utf-8-sig").strip().split("\n\n"):
        if block:
            _, timing, *lines = block.splitlines()
            start, end = map(seconds, timing.split(" --> "))
            yield start, end, lines


def write_srt(path, cues):
    blocks = [f"{index}\n{timestamp(start, 1000, ',')} --> {timestamp(end, 1000, ',')}\n" + "\n".join(lines)
              for index, (start, end, lines) in enumerate(cues, 1)]
    write(path, "\n\n".join(blocks))
