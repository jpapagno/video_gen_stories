"""Write a Sleepy Storykeeper transcript with GPT."""
import argparse
from pathlib import Path

from pipeline_io import CATEGORIES, codex_job, read, render_prompt, write

MODEL = "gpt-6.2-sol"
REASONING = "medium"


def create_transcript(folder, run, category, prompt_path):
    if (folder / "story.txt").exists():
        return
    base = read(prompt_path)
    context = f"Category writing prompt:\n{base}\n\nEpisode brief:\n{run['brief']}"
    if category.get("one_shot"):
        words = run["minutes"] * category["words_per_minute"]
        prompt = render_prompt("story-one-shot", context=context, words=words)
        write(folder / "story.txt", codex_job(folder, "writer-01", prompt, model=MODEL, reasoning=REASONING))
        return
    count = max(1, (run["minutes"] + 14) // 15)
    words = round(run["minutes"] * category["words_per_minute"] / count)
    if count > 1:
        outline = folder / "story-outline.txt"
        if not outline.exists():
            prompt = render_prompt("story-outline", count=count, words=words, context=context)
            write(outline, codex_job(folder, "outline", prompt, model=MODEL, reasoning=REASONING))
        context += f"\n\nContinuity outline:\n{read(outline)}"
    previous = ""
    for index in range(1, count + 1):
        part = folder / f"story-part-{index:02}.txt"
        if not part.exists():
            ending = "Conclude the story gently." if index == count else "Continue the story in the next segment."
            prompt = render_prompt("story-segment", index=index, count=count, words=words,
                                   ending=ending, context=context, previous=previous[-10000:])
            write(part, codex_job(folder, f"writer-{index:02}", prompt, model=MODEL, reasoning=REASONING))
        previous = read(part)
    write(folder / "story.txt", "\n\n".join(
        read(folder / f"story-part-{index:02}.txt") for index in range(1, count + 1)
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--prompt", type=Path, default=CATEGORIES / "wizard/story-prompt-one-shot.txt")
    parser.add_argument("--brief", required=True)
    parser.add_argument("--minutes", type=int, default=30)
    parser.add_argument("--words-per-minute", type=int, default=140)
    args = parser.parse_args()
    if min(args.minutes, args.words_per_minute) < 1 or not args.brief.strip():
        parser.error("Use positive length and pace and a nonempty brief")
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    create_transcript(folder, {"brief": args.brief, "minutes": args.minutes},
                      {"one_shot": True, "words_per_minute": args.words_per_minute}, args.prompt.resolve())
    print(folder / "story.txt")


if __name__ == "__main__":
    main()
