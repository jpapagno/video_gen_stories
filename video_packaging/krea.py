"""Render a local Krea 2 Turbo thumbnail through ComfyUI."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


MODEL = "Krea 2 Turbo FP8"
DEFAULT_SEED = 42
DEFAULT_STEPS = 8
DEFAULT_RESOLUTION = "720p"
RESOLUTIONS = {"720p": (1280, 720), "864p": (1536, 864), "1152p": (2048, 1152)}
ROOT = Path(__file__).resolve().parents[1]
DIFFUSION = "krea2_turbo_fp8_scaled.safetensors"
ENCODER = "qwen3vl_4b_fp8_scaled.safetensors"
VAE = "qwen_image_vae.safetensors"
LOCAL_HTTP = build_opener(ProxyHandler({}))


def command(prompt, output, *, seed=DEFAULT_SEED, steps=DEFAULT_STEPS, resolution=DEFAULT_RESOLUTION):
    args = [sys.executable, str(Path(__file__).resolve()), str(prompt), str(output), "--seed", str(seed)]
    if steps != DEFAULT_STEPS:
        args.extend(["--steps", str(steps)])
    if resolution != DEFAULT_RESOLUTION:
        args.extend(["--resolution", resolution])
    return args


def default_artwork_provider(*, seed=DEFAULT_SEED):
    return {"model": MODEL, "argv": command("{prompt}", "{output}", seed=seed),
            "attempts": 1, "timeout_seconds": 900}


def workflow(prompt, seed, *, steps=DEFAULT_STEPS, resolution=DEFAULT_RESOLUTION):
    def node(class_type, **inputs):
        return {"class_type": class_type, "inputs": inputs}

    width, height = RESOLUTIONS[resolution]
    return {
        "1": node("UNETLoader", unet_name=DIFFUSION, weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=ENCODER, type="krea2", device="default"),
        "3": node("VAELoader", vae_name=VAE),
        "4": node("CLIPTextEncode", clip=["2", 0], text=prompt),
        "5": node("EmptyLatentImage", width=width, height=height, batch_size=1),
        "6": node("ConditioningZeroOut", conditioning=["4", 0]),
        "7": node("KSampler", model=["1", 0], positive=["4", 0], negative=["6", 0],
                  latent_image=["5", 0], seed=seed, steps=steps, cfg=1, sampler_name="euler",
                  scheduler="simple", denoise=1),
        "8": node("VAEDecode", samples=["7", 0], vae=["3", 0]),
        "9": node("SaveImage", images=["8", 0], filename_prefix="thumbnail"),
    }


def request(base, path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    try:
        with LOCAL_HTTP.open(Request(base + path, data=data, headers={"Content-Type": "application/json"}),
                             timeout=3) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(error.read().decode("utf-8")) from error


def wait_for_server(server, base):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"ComfyUI exited with code {server.returncode}")
        try:
            request(base, "/system_stats")
            return
        except (URLError, TimeoutError):
            time.sleep(1)
    raise TimeoutError("ComfyUI startup timed out")


def installation():
    home = Path(os.environ.get("VIDEO_KREA_HOME", ROOT / "outputs/pipeline/ideogram46")).resolve()
    comfy = home / "ComfyUI"
    python = home / "runtime" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    required = [python, comfy / "main.py", comfy / "models/diffusion_models" / DIFFUSION,
                comfy / "models/text_encoders" / ENCODER, comfy / "models/vae" / VAE]
    missing = [str(file) for file in required if not file.is_file()]
    if missing:
        raise FileNotFoundError(f"Missing local Krea files: {', '.join(missing)}. Check VIDEO_KREA_HOME.")
    return comfy, python


def render(prompt, output, seed, *, steps=DEFAULT_STEPS, resolution=DEFAULT_RESOLUTION):
    comfy, python = installation()
    graph = workflow(prompt, seed, steps=steps, resolution=resolution)
    try:
        render_workflow(comfy, python, graph, output)
    except RuntimeError as error:
        if "hostbuf_file_reader_read failed" not in str(error):
            raise
        print("ComfyUI could not stream model weights. Retrying with dynamic VRAM disabled.", flush=True)
        render_workflow(comfy, python, graph, output, disable_dynamic_vram=True)


def render_workflow(comfy, python, graph, output, *, disable_dynamic_vram=False):
    with render_server(comfy, python, output.parent, disable_dynamic_vram=disable_dynamic_vram) as submit:
        submit(graph, output)


@contextmanager
def batch(directory):
    """Reuse one ComfyUI server and its loaded models for sequential renders."""
    with ExitStack() as stack:
        submit = None
        runtime = None
        fallback = False

        def render_one(prompt, output, *, seed, steps=DEFAULT_STEPS, resolution=DEFAULT_RESOLUTION):
            nonlocal submit, runtime, fallback
            graph = workflow(prompt, seed, steps=steps, resolution=resolution)
            if submit is None:
                runtime = installation()
                submit = stack.enter_context(render_server(*runtime, directory))
            try:
                submit(graph, output)
            except RuntimeError as error:
                if fallback or "hostbuf_file_reader_read failed" not in str(error):
                    raise
                print("ComfyUI could not stream model weights. Retrying with dynamic VRAM disabled.", flush=True)
                stack.close()
                fallback = True
                submit = stack.enter_context(render_server(*runtime, directory, disable_dynamic_vram=True))
                submit(graph, output)

        yield render_one


@contextmanager
def render_server(comfy, python, output_directory, *, disable_dynamic_vram=False):
    with socket.socket() as address:
        address.bind(("127.0.0.1", 0))
        port = address.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with TemporaryDirectory(dir=output_directory) as temporary:
        directory = Path(temporary)
        args = [str(python), "-u", "main.py", "--listen", "127.0.0.1", "--port", str(port),
                "--offline", "--disable-all-custom-nodes", "--reserve-vram", "2.0",
                "--output-directory", str(directory)]
        if disable_dynamic_vram:
            args.append("--disable-dynamic-vram")
        env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"}
        with subprocess.Popen(args, cwd=comfy, env=env, stdin=subprocess.DEVNULL) as server:
            def submit(graph, output):
                job_id = request(base, "/prompt", {"prompt": graph})["prompt_id"]
                deadline = time.monotonic() + 600
                while time.monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError(f"ComfyUI exited with code {server.returncode}")
                    job = request(base, f"/history/{job_id}").get(job_id)
                    if job:
                        status = job["status"]
                        if status["status_str"] != "success":
                            errors = [event.get("exception_message") for name, event in status["messages"]
                                      if name == "execution_error"]
                            raise RuntimeError(f"Krea render failed: {errors or status['status_str']}")
                        image = job["outputs"]["9"]["images"][0]
                        (directory / image["subfolder"] / image["filename"]).replace(output)
                        return
                    time.sleep(1)
                raise TimeoutError("Krea render timed out")

            try:
                wait_for_server(server, base)
                yield submit
            finally:
                if server.poll() is None:
                    server.terminate()


def add_sampling_options(parser):
    def seed_value(value):
        seed = int(value)
        if not 0 <= seed < 2**64:
            raise argparse.ArgumentTypeError("seed must be an unsigned 64-bit integer")
        return seed

    parser.add_argument("--seed", type=seed_value, default=DEFAULT_SEED)
    parser.add_argument("--steps", type=int, choices=range(4, 17), default=DEFAULT_STEPS,
                        metavar="4-16", help="Denoising steps, default %(default)s")
    parser.add_argument("--resolution", choices=RESOLUTIONS, default=DEFAULT_RESOLUTION,
                        help="Canvas height at 16:9, default %(default)s")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", type=Path)
    parser.add_argument("output", type=Path)
    add_sampling_options(parser)
    args = parser.parse_args()
    try:
        render(args.prompt.read_text(encoding="utf-8-sig").strip(), args.output.resolve(), args.seed,
               steps=args.steps, resolution=args.resolution)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
