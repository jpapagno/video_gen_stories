"""Create a reusable Qwen voice profile from a single-speaker English recording."""

import argparse
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import wave

from create_voice import create_voice, wav_seconds
from pipeline_io import ROOT, RUNS, identifier, read, read_json, run_command, write, write_json
from story_creator.prepare import prepare_text
from voice.speaker import load_profile, sha256


FINE_TUNES = ROOT / "outputs/voice/finetunes"
UPSTREAM = ROOT / "media/qwen/finetune-upstream/finetuning"
BASE = ROOT / "media/qwen/Base"
TRAINER = ROOT / "scripts/finetune_bookkeeper.py"
AUDITION = (
    "The rain had almost stopped by the time Mara reached the little house at the end of the lane. "
    "A lamp was still burning in the front window. She left her boots beside the door and carried "
    "a warm cup to the chair by the hearth. Outside, a small branch brushed against the glass, "
    "then grew still. The fire settled with a soft sigh. Mara took one more sip, set the cup on "
    "the table, and let her eyes close. There was nowhere else she needed to be."
)


def set_status(folder, state, **details):
    write_json(folder / "status.json", {"state": state, "pid": os.getpid(), **details})


def prepare_data(folder, settings):
    import imageio_ffmpeg
    from scripts.check_bookkeeper_clips import check_dataset, load_asr
    from scripts.prepare_bookkeeper_finetune import prepare

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    reference = folder / "reference.wav"
    model = load_asr(settings["asr_model"])
    if not (folder / "candidates.jsonl").exists():
        set_status(folder, "preparing")
        temporary = reference.with_suffix(".partial.wav")
        run_command([ffmpeg, "-nostdin", "-v", "error", "-y", "-i", settings["reference"],
                     "-map", "0:a:0", "-ac", 1, "-ar", 24000, "-c:a", "pcm_s16le", temporary],
                    folder / "prepare.log")
        with wave.open(str(temporary)) as audio:
            if audio.getnframes() == 0:
                raise ValueError("The speaker reference contains no audio")
        temporary.replace(reference)
        prepare(folder, Path(settings["source"]), Path(settings["captions"]) if settings["captions"] else None,
                reference, ffmpeg=ffmpeg, asr=model)
    if not all((folder / f"{name}.jsonl").exists() for name in ("train", "validation")):
        set_status(folder, "checking")
        ranges = [(minute * 60, minute * 60 + 30) for minute in settings["holdout_minutes"]]
        check_dataset(folder, model, ranges or None)
    return model


def train_model(folder, settings, voice_python):
    pointer = folder / "training-attempt.json"
    attempt = read_json(pointer)["attempt"] if pointer.exists() else 1
    training = folder / f"training-{attempt}"
    manifest = training / "model/finetune-manifest.json"
    if manifest.exists():
        return training
    metrics_file = training / "training.json"
    metrics = read_json(metrics_file) if metrics_file.exists() else []
    if metrics and metrics[-1]["epoch"] == settings["epochs"]:
        set_status(folder, "exporting", attempt=attempt)
        best = min(metrics[1:], key=lambda row: row["validation_loss"])["epoch"]
        command = ["--export-adapter", training / f"adapter-epoch-{best}.safetensors"]
    else:
        if any(training.glob("adapter-epoch-*.safetensors")):
            attempt += 1
            training = folder / f"training-{attempt}"
            print(f"Training attempt {attempt} starts with a fresh optimizer. Previous attempts are preserved.",
                  flush=True)
        set_status(folder, "training", attempt=attempt)
        command = ["--data", folder, "--epochs", settings["epochs"],
                   "--learning-rate", settings["learning_rate"]]
    write_json(pointer, {"attempt": attempt})
    run_command([voice_python, "-X", "utf8", "-u", TRAINER, training,
                 "--speaker-name", settings["name"], *command],
                folder / f"training-{attempt}.log")
    return training


def run(folder):
    with sqlite3.connect(folder / "worker.sqlite3", timeout=0) as lease:
        lease.execute("BEGIN EXCLUSIVE")
        if read_json(folder / "status.json")["state"] == "review":
            return
        try:
            settings = read_json(folder / "run.json")
            voice_python = os.getenv("VIDEO_VOICE_PYTHON", str(ROOT / ".venv-qwen/Scripts/python.exe"))
            if not (UPSTREAM / "prepare_data.py").is_file():
                raise FileNotFoundError("Install Qwen's fine-tuning helpers using the command in voice/README.md")
            asr = prepare_data(folder, settings)
            if not (folder / "codes.jsonl").exists():
                set_status(folder, "encoding")
                RUNS.mkdir(parents=True, exist_ok=True)
                temporary = folder / "codes.partial.jsonl"
                with sqlite3.connect(RUNS / "voice-queue.sqlite3", timeout=86400) as queue:
                    queue.execute("BEGIN EXCLUSIVE")
                    run_command([voice_python, "-X", "utf8", "-u", UPSTREAM / "prepare_data.py",
                                 "--device", "cuda:0", "--tokenizer_model_path", BASE / "speech_tokenizer",
                                 "--input_jsonl", folder / "candidates.jsonl", "--output_jsonl", temporary],
                                folder / "encode.log")
                    temporary.replace(folder / "codes.jsonl")
            training = train_model(folder, settings, voice_python)
            weights = training / "model/model.safetensors"
            provenance = read_json(training / "model/finetune-manifest.json")
            profile = {
                "display_name": settings["name"],
                "engine": "custom_voice",
                "model": (training / "model").relative_to(ROOT).as_posix(),
                "model_sha256": sha256(weights),
                "speaker": provenance["speaker"],
                "chunk_words": 60,
                "batch_size": 1,
                "sampling": {"seed": 117, "temperature": 0.7, "top_p": 0.9, "max_new_tokens": 550},
            }
            if settings["finish"] is not None:
                profile["finish"] = settings["finish"]
            set_status(folder, "auditioning")
            preview_profile = folder / "audition-profile.json"
            write_json(preview_profile, profile)
            audition_text = folder / "audition.txt"
            audition = folder / "audition.wav"
            create_voice(audition_text, audition, profile_file=preview_profile)
            from scripts.check_bookkeeper_clips import check
            result = check({"audio": str(audition), "text": read(audition_text)}, asr)
            write_json(folder / "audition-check.json", result)
            write_json(folder / "profile.json", profile)
            set_status(folder, "review", profile=str(folder / "profile.json"), audition=str(audition),
                       audio_seconds=wav_seconds(audition), checkpoint=provenance["adapter_checkpoint"],
                       transcript_agreement=result["agreement"])
        except Exception as error:
            set_status(folder, "failed", error=str(error))
            raise


def start(folder, background):
    print(f"Run {folder.name}\nFolder {folder}", flush=True)
    if not background:
        run(folder)
        return
    with (folder / "pipeline.log").open("a", encoding="utf-8") as log:
        subprocess.Popen(
            [sys.executable, "-u", __file__, "resume", folder.name], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            if os.name == "nt" else 0,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    create = commands.add_parser("start", help="Prepare, train, and audition a new voice")
    create.add_argument("name", type=identifier)
    create.add_argument("source", type=Path, help="Local recording or video")
    create.add_argument("--reference", required=True, type=Path, help="Clean clip of the same speaker")
    create.add_argument("--captions", type=Path, help="Optional YouTube JSON3 captions with word timing")
    create.add_argument("--asr-model", type=Path, help="Local faster-whisper English model directory")
    create.add_argument("--audition", type=Path, help="New text to render for the listening check")
    create.add_argument("--finish-profile", help="Reuse the EQ and level settings from a saved voice")
    create.add_argument("--holdout-minute", type=float, action="append", default=[],
                        help="Start of a 30-second validation block. Repeat for multiple blocks.")
    create.add_argument("--epochs", type=int, default=2)
    create.add_argument("--learning-rate", type=float, default=2e-5)
    create.add_argument("--background", action="store_true")
    for action in ("resume", "status"):
        command = commands.add_parser(action)
        command.add_argument("name", type=identifier)
        if action == "resume":
            command.add_argument("--background", action="store_true")
    args = parser.parse_args()
    folder = FINE_TUNES / args.name
    if args.action == "status":
        status = read_json(folder / "status.json")
        if status["state"] in ("training", "exporting"):
            training = folder / f"training-{status['attempt']}" / "training.json"
            if training.exists():
                status["epochs_complete"] = read_json(training)[-1]["epoch"]
            status["epochs_requested"] = read_json(folder / "run.json")["epochs"]
        print(json.dumps(status, indent=2))
        return
    if args.action == "start":
        if args.epochs < 1 or not math.isfinite(args.learning_rate) or args.learning_rate <= 0:
            create.error("epochs and learning rate must be positive")
        if any(not math.isfinite(minute) or minute < 0 for minute in args.holdout_minute):
            create.error("holdout minutes must be finite and nonnegative")
        for path in (args.source, args.reference, args.captions, args.audition):
            if path is not None and not path.is_file():
                create.error(f"File not found: {path}")
        finish = load_profile(args.finish_profile).get("finish") if args.finish_profile else None
        spoken = prepare_text(read(args.audition) if args.audition else AUDITION)
        if not spoken.strip():
            create.error("Audition needs text")
        folder.mkdir(parents=True, exist_ok=False)
        write(folder / "audition.txt", spoken)
        write_json(folder / "run.json", {
            "name": args.name,
            "source": str(args.source.resolve()),
            "reference": str(args.reference.resolve()),
            "captions": str(args.captions.resolve()) if args.captions else None,
            "asr_model": str(args.asr_model.resolve()) if args.asr_model else "base.en",
            "epochs": args.epochs,
            "learning_rate": args.learning_rate,
            "holdout_minutes": args.holdout_minute,
            "finish": finish,
        })
        set_status(folder, "queued")
    start(folder, args.background)


if __name__ == "__main__":
    main()
