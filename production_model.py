"""Local, offline llama.cpp inference for the production stages."""
from contextlib import contextmanager
import glob
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener


def model_files(config):
    model = config["models"][config["model"]]
    paths = []
    for name in ("server", "weights"):
        setting = f"VIDEO_{config['model'].upper()}_{name.upper()}"
        pattern = os.path.expanduser(os.path.expandvars(os.getenv(setting, model[name])))
        matches = sorted(Path(path).resolve() for path in glob.glob(pattern) if Path(path).is_file())
        if len(set(matches)) != 1:
            raise ValueError(f"Expected one cached file for {setting}, found {len(set(matches))}")
        paths.append(matches[0])
    return paths


@contextmanager
def inference(config, log_path, *, gpu_layers="all", seed=None, generation_timeout=360):
    executable, weights = model_files(config)
    model = config["models"][config["model"]]
    budget = model["reasoning_budget"]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    opener = build_opener(ProxyHandler({}))
    api_key = secrets.token_urlsafe(32)

    def request(path, payload=None, timeout=360):
        body = None if payload is None else json.dumps(payload).encode()
        url = f"http://127.0.0.1:{port}/{path}"
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        with opener.open(Request(url, body, headers), timeout=timeout) as response:
            return json.load(response)

    def generate(prompt, *, tokens=1500, structured=False, editorial=False):
        payload = {
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": tokens + (budget + 30 if budget else 0),
            "temperature": 0.25 if editorial else config["temperature"],
            "top_p": config["top_p"], "min_p": config["min_p"],
            "cache_prompt": True,
        }
        if budget:
            payload["chat_template_kwargs"] = {"reasoning_strength": "low"}
        if seed is not None:
            payload["seed"] = seed
        if structured:
            payload["response_format"] = {"type": "json_object"}
        choice = request("v1/chat/completions", payload, timeout=generation_timeout)["choices"][0]
        content = (choice["message"].get("content") or "").strip()
        if not content or (choice["finish_reason"] == "length" and not (structured or editorial)):
            raise ValueError("Local model returned empty or truncated output")
        return json.loads(content) if structured else content

    args = [str(executable), "--model", str(weights), "--offline", "--host", "127.0.0.1",
            "--port", str(port), "--api-key", api_key, "--ctx-size", str(config["context_tokens"]), "--parallel", "1",
            "--device", "Vulkan0", "--gpu-layers", str(gpu_layers), "--threads", "8",
            "--batch-size", "256", "--ubatch-size", "128", "--flash-attn", "on",
            "--no-mmproj", "--no-webui", "--no-warmup", "--jinja",
            "--reasoning-format", "auto", "--reasoning", "auto" if budget else "off",
            "--reasoning-budget", str(budget)]
    with log_path.open("a", encoding="utf-8") as log:
        server = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 150
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(f"llama.cpp exited during startup. See {log_path}")
                try:
                    if request("health", timeout=2).get("status") == "ok":
                        break
                except (URLError, TimeoutError):
                    time.sleep(1)
            else:
                raise TimeoutError(f"llama.cpp startup timed out. See {log_path}")
            yield generate
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
