"""Filesystem, prompt and subprocess helpers for the video scripts."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
CATEGORIES = ROOT / "categories"
RUNS = ROOT / "outputs" / "pipeline"
PROMPTS = ROOT / "prompts" / "video-pipeline"


def read(path):
    return path.read_text(encoding="utf-8-sig").strip()


def write(path, value):
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temp.write_text(value + "\n", encoding="utf-8")
    temp.replace(path)


def read_json(path):
    return json.loads(read(path))


def write_json(path, value):
    write(path, json.dumps(value, indent=2, ensure_ascii=False))


def identifier(value):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise argparse.ArgumentTypeError("Use lowercase letters, digits and hyphens")
    return value


def run_command(command, log, *, cwd=ROOT, prompt=None, timeout=None):
    with log.open("a", encoding="utf-8") as output:
        subprocess.run(
            [str(part) for part in command], cwd=cwd, input=prompt,
            encoding="utf-8", stdout=output, stderr=subprocess.STDOUT, check=True,
            stdin=subprocess.DEVNULL if prompt is None else None, timeout=timeout,
        )


def render_prompt(name, **inputs):
    return read(PROMPTS / f"{name}.txt").format(**inputs)


def codex_job(folder, name, prompt, *, schema=None, model=None, reasoning=None, image=None,
              timeout=900, attempts=2):
    result = folder / f"{name}-response.txt"
    command = [os.getenv("VIDEO_CODEX", "codex"), "--ask-for-approval", "never", "exec",
               "--ephemeral", "--sandbox", "read-only", "--color", "never", "--output-last-message", result]
    if model:
        command.extend(["--model", model])
    if reasoning:
        command.extend(["-c", f'model_reasoning_effort="{reasoning}"'])
    if image is not None:
        command.extend(["--image", image])
    if schema:
        schema_path = folder / f"{name}-schema.json"
        write_json(schema_path, schema)
        command.extend(["--output-schema", schema_path])
    write(folder / f"{name}-input.txt", prompt)
    log = folder / f"{name}.log"
    for attempt in range(attempts):
        result.unlink(missing_ok=True)
        try:
            run_command([*command, "-"], log, cwd=folder, prompt=prompt + "\n", timeout=timeout)
            response = read(result)
            if not response:
                raise ValueError(f"{name} returned an empty response")
            return response
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as error:
            with log.open("a", encoding="utf-8") as stream:
                stream.write(f"\nAttempt {attempt + 1}: {error}\n")
            if attempt + 1 == attempts:
                raise


def packaging_fields(folder, name, prompt, fields, *, image=None, model=None, reasoning=None,
                     timeout=900, attempts=2):
    schema = {"type": "object", "properties": {key: {"type": "string"} for key in fields},
              "required": list(fields), "additionalProperties": False}
    result = json.loads(codex_job(folder, name, prompt, schema=schema, image=image,
                                  model=model, reasoning=reasoning, timeout=timeout, attempts=attempts))
    for key in fields:
        if not isinstance(result.get(key), str) or not result[key].strip():
            raise ValueError(f"{name} must supply {key}")
    return {key: result[key].strip() for key in fields}
