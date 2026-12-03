"""Music shared by collection assembly and the sleep-music extension."""
from pipeline_io import ROOT

MUSIC_TRACK = ROOT / "assets/music/deep-relaxation.mp3"
MUSIC_CREDIT = (
    'Music: "Deep Relaxation" by Kevin MacLeod (https://incompetech.com). '
    'CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). '
    'Repeated and mixed for this video.'
)


def append_music_credit(description):
    with description.open("a", encoding="utf-8") as output:
        output.write(f"\n\n{MUSIC_CREDIT}\n")
