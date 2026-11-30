"""Rebuild the pinned Fine-tuned Bookkeeper V1 checkpoint from its adapter."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from pipeline_io import ROOT, read_json
from voice.speaker import load_profile, sha256


def main():
    profile = load_profile("fine_tuned_bookkeeper_v1")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / profile["model"])
    output = parser.parse_args().out.resolve()
    if output.exists():
        if sha256(output / "model.safetensors") != profile["model_sha256"]:
            raise ValueError(f"Existing model differs from the saved profile: {output}")
        print(f"Verified existing model: {output}")
        return

    import torch
    from scripts.finetune_bookkeeper import BASE, export

    bundle = ROOT / "assets/voices/fine-tuned-bookkeeper-v1"
    saved = read_json(bundle / "adapter.json")
    adapter = bundle / saved["adapter_checkpoint"]
    if sha256(adapter) != saved["adapter_sha256"]:
        raise ValueError("Adapter checksum mismatch. Fetch the adapter with git lfs pull.")
    base = read_json(BASE / "download-manifest.json")
    if base["sha"] != saved["base_revision"]:
        raise ValueError(f"Expected Qwen Base revision {saved['base_revision']}")
    provenance = {**saved, "base_download": base}
    torch.set_num_threads(4)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temporary:
        staged = Path(temporary) / "model"
        export(staged, adapter, profile["speaker"], provenance=provenance)
        if sha256(staged / "model.safetensors") != profile["model_sha256"]:
            raise ValueError("Restored model does not match the saved epoch-2 checksum")
        staged.rename(output)
    print(f"Restored and verified Fine-tuned Bookkeeper V1: {output}")


if __name__ == "__main__":
    main()
