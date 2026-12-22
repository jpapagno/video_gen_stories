"""Choose and persist independent combinations of the editable Shorts copy."""

from itertools import product
from random import Random

from pipeline_io import ROOT, read, read_json


CONFIG = ROOT / "config"


def read_bank(name):
    lines = [line.strip() for line in read(CONFIG / f"shorts_{name}.txt").splitlines() if line.strip()]
    if len(lines) != 100 or len({line.casefold() for line in lines}) != 100:
        raise ValueError(f"Shorts require 100 distinct entries in shorts_{name}.txt")
    return lines


def phrases(first, second):
    combined = [f"{left} {right}" for left, right in product(first, second)]
    if len(combined) != 100 or len(set(combined)) != 100 or not all(first) or not all(second):
        raise ValueError("Shorts copy must define 100 distinct secondary phrases")
    return combined


def draw_pairs(first, second, *, count, seed, field):
    rng = Random(f"{seed}:{field}")
    pool = range(len(first) * len(second))
    for start in range(0, count, len(pool)):
        for index in rng.sample(pool, min(len(pool), count - start)):
            left, right = divmod(index, len(second))
            yield first[left], second[right]


def assign(clips, seed):
    hooks = [tuple(part.strip() for part in line.split("|", 1)) for line in read_bank("hooks")]
    if any(len(pair) != 2 or not all(pair) for pair in hooks):
        raise ValueError("Each Shorts hook needs a question and invitation separated by |")
    questions, invitations = zip(*hooks, strict=True)
    if len(set(questions)) != 100 or len(set(invitations)) != 100:
        raise ValueError("Shorts require 100 distinct questions and 100 distinct invitations")
    config = read_json(CONFIG / "shorts_copy.json")
    titles = read_bank("titles")
    title_tails = phrases(config["title_tones"], config["title_formats"])
    if max(map(len, titles)) + max(map(len, title_tails)) + 3 > 100:
        raise ValueError("Some Shorts title combinations exceed YouTube's 100-character limit")
    descriptions = read_bank("descriptions")
    followups = phrases(config["followup_starts"], config["followup_actions"])
    count = len(clips)
    spoken = draw_pairs(questions, invitations, count=count, seed=seed, field="spoken")
    headline = draw_pairs(titles, title_tails, count=count, seed=seed, field="title")
    body = draw_pairs(descriptions, followups, count=count, seed=seed, field="description")
    comments = draw_pairs(invitations, followups, count=count, seed=seed, field="comment")
    for clip, (hook, invitation), (title, tail), (description, followup), comment in zip(
            clips, spoken, headline, body, comments, strict=True):
        clip.update(hook=hook, invitation=invitation, title_hook=title, title_tail=tail,
                    description_copy=description, description_followup=followup, comment_copy=" ".join(comment))
