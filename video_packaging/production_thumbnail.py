"""Select, render, and check scenic covers for unattended production."""

from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from PIL import Image, ImageFilter, ImageOps, ImageStat

from pipeline_io import ROOT, read_json, run_command, write, write_json
from video_packaging import krea


SCENES = ROOT / "config/production_thumbnail_scenes.json"
OCR = Path(__file__).with_name("read_artwork_text.ps1")
ATTEMPTS = 4


def reserve_scene(folder, runs, seed):
    plan_path = folder / "thumbnail-plan.json"
    if plan_path.is_file():
        return read_json(plan_path)
    scenes = read_json(SCENES)
    last_used = {}
    for pattern in ("production-*/thumbnail-plan.json", "handoff-desktop/*/thumbnail-plan.json"):
        for path in runs.glob(pattern):
            previous = read_json(path)
            scene = previous["scene"]
            last_used[scene] = max(last_used.get(scene, ""), previous["selected_at"])
    keys = list(scenes)
    start = seed % len(keys)
    scene = min(keys[start:] + keys[:start], key=lambda name: last_used.get(name, ""))
    plan = {"scene": scene, "prompt": scenes[scene], "seed": seed,
            "selected_at": datetime.now(timezone.utc).isoformat(), "attempts": []}
    write_json(plan_path, plan)
    return plan


def artwork_text(image):
    if sys.platform != "win32":
        return None
    with TemporaryDirectory() as directory:
        path = Path(directory) / "lettering-area.png"
        ImageOps.autocontrast(image, cutoff=1).save(path)
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(OCR), str(path)],
            capture_output=True, encoding="utf-8", timeout=45,
        )
    if result.returncode:
        raise RuntimeError("Windows OCR failed while checking the thumbnail: " + result.stderr.strip())
    return result.stdout.strip()


def review(path, resolution):
    with Image.open(path) as image:
        if image.size != krea.RESOLUTIONS[resolution]:
            raise ValueError(f"Unexpected Krea artwork dimensions: {image.size}")
        image.verify()
    with Image.open(path) as image:
        grayscale = image.convert("L")
        lettering = grayscale.crop((0, 0, image.width // 2, image.height))
        sample = grayscale.resize((640, 360), Image.Resampling.LANCZOS)
    left = sample.crop((0, 10, 260, 270))
    right = sample.crop((345, 35, 610, 303))
    edges = right.filter(ImageFilter.FIND_EDGES).crop((2, 2, right.width - 2, right.height - 2))
    metrics = {"left_luma": round(ImageStat.Stat(left).mean[0], 2),
               "right_contrast": round(ImageStat.Stat(right).stddev[0], 2),
               "right_edge_mean": round(ImageStat.Stat(edges).mean[0], 2)}
    text = artwork_text(lettering)
    reasons = []
    if metrics["left_luma"] > 65:
        reasons.append("bright lettering area")
    if metrics["right_contrast"] < 20:
        reasons.append("low subject contrast")
    if metrics["right_edge_mean"] < 8:
        reasons.append("low edge definition")
    if text and (len(re.findall(r"[a-z]{3,}", text, re.IGNORECASE)) > 1
                 or re.search(r"hogwart|opyright|watermark", text, re.IGNORECASE)):
        reasons.append("possible generated lettering")
    return {**metrics, "ocr": text, "passed": not reasons, "reasons": reasons}


def generate_artwork(folder, runs, seed):
    plan = reserve_scene(folder, runs, seed)
    plan_path = folder / "thumbnail-plan.json"
    prompt = folder / "thumbnail-prompt.txt"
    source = folder / "thumbnail-artwork.png"
    settings_path = folder / "thumbnail-settings.json"
    attempts_dir = folder / "thumbnail-attempts"
    attempts_dir.mkdir(exist_ok=True)
    write(prompt, plan["prompt"])
    attempts = plan["attempts"]
    start = len(attempts)
    # A prior invocation may have passed review before publishing the local artifact.
    if attempts and attempts[-1].get("passed"):
        accepted = attempts[-1]
    else:
        for number in range(start, start + ATTEMPTS):
            candidate = attempts_dir / f"candidate-{number:02}.png"
            render_seed = plan["seed"] + number * 1471
            resolution = "720p" if number == 0 else "864p"
            result = {"candidate": candidate.name, "seed": render_seed, "resolution": resolution}
            try:
                if not candidate.is_file():
                    run_command(krea.command(prompt, candidate, seed=render_seed, resolution=resolution),
                                folder / "thumbnail.log", timeout=900)
                result.update(review(candidate, resolution))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                result.update(passed=False, reasons=[str(error)])
            attempts.append(result)
            write_json(plan_path, plan)
            if result["passed"]:
                accepted = result
                break
        else:
            raise ValueError(f"No thumbnail passed in {ATTEMPTS} attempts. "
                             f"See {plan_path}; resume to try new seeds.")
    settings = {**accepted, "scene": plan["scene"], "steps": krea.DEFAULT_STEPS}
    write_json(settings_path, settings)
    (attempts_dir / accepted["candidate"]).replace(source)
    return settings
