"""Combine completed episodes in playback order into one video."""
import sys

from video_pipeline import main


if __name__ == "__main__":
    main(["collect", *sys.argv[1:]], prog="combine.py", subcommand_help=True)
