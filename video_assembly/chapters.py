"""Format measured chapter times for YouTube descriptions."""
import math


def timestamp(seconds):
    seconds = math.floor(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"
