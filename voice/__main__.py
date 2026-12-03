"""Command-line entry point: python -m voice."""
import argparse
import json
import runpy
import sys

from .speaker import DEFAULT_STORY_PROFILE, load_profile


def main():
    parser = argparse.ArgumentParser(description="Local Qwen narration with saved voice profiles.")
    parser.add_argument("command", choices=["profile", "narrate", "download"])
    args, rest = parser.parse_known_args()
    if args.command == "profile":
        if rest:
            parser.error("profile does not accept additional arguments")
        print(json.dumps(load_profile(DEFAULT_STORY_PROFILE), indent=2))
        return
    module = f"voice.{args.command}"
    sys.argv = [module, *rest]
    runpy.run_module(module, run_name="__main__")


if __name__ == "__main__":
    main()
