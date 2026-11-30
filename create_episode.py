"""Create an episode's transcript, narration and artwork."""
import sys

from video_pipeline import main


if __name__ == "__main__":
    main(["produce", *sys.argv[1:]], prog="create_episode.py", subcommand_help=True)
