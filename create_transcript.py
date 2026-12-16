"""Write a Sleepy Storykeeper transcript with GPT."""
import argparse
from pathlib import Path

from pipeline_io import CATEGORIES, codex_job, read, render_prompt, write

MODEL = "gpt-6.2-sol"
REASONING = "medium"


def draft_with_continuity(folder, context, minutes, words_per_minute, *, reasoning=REASONING,
                          model=MODEL):
    count = (minutes + 9) // 10
    words = round(minutes * words_per_minute / count)
    outline = folder / "story-outline.txt"
    if not outline.exists():
        prompt = render_prompt("continuity-outline", context=context, count=count, words=words)
        draft_outline = codex_job(folder, "outline", prompt, model=model, reasoning=reasoning)
        if not draft_outline.partition("\n")[2].strip():
            raise ValueError("The outline must include a title and a plan")
        write(outline, draft_outline)
    title, _, plan = read(outline).partition("\n")

    parts = []
    state, previous = "Opening scene", "None"
    for index in range(1, count + 1):
        part = folder / f"story-part-{index:02}.txt"
        if part.exists():
            prose, _, handoff = read(part).partition("\n[STATE]\n")
        else:
            ending = (
                "Resolve the task before the closing routine and end with the lead settling to sleep."
                if index == count else
                "End at a natural handoff. After the prose, put [STATE] on its own line, "
                "then briefly record the location, characters, important objects and immediate next action."
            )
            prompt = render_prompt("continuity-part", context=context, title=title, plan=plan,
                                   index=index, count=count, words=words, ending=ending,
                                   state=state, previous=previous)
            response = codex_job(folder, f"writer-{index:02}", prompt, model=model, reasoning=reasoning)
            prose, _, handoff = response.partition("\n[STATE]\n")
            if len(prose.split()) < max(1, round(words * 0.6)) or (index < count and not handoff.strip()):
                raise ValueError(f"Part {index} is too short or is missing its continuity handoff")
            write(part, response)
        parts.append(prose.strip())
        state = handoff.strip()
        previous = " ".join(prose.split()[-400:])
    write(folder / "story.txt", "\n\n".join([title, *parts]))


def create_transcript(folder, run, category, prompt_path):
    if (folder / "story.txt").exists():
        return
    base = read(prompt_path)
    context = f"Category writing prompt:\n{base}\n\nEpisode brief:\n{run['brief']}"
    draft_with_continuity(folder, context, run["minutes"], category["words_per_minute"],
                          reasoning=run.get("reasoning", REASONING), model=run.get("model", MODEL))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--prompt", type=Path, default=CATEGORIES / "wizard/v2/story-prompt.txt")
    parser.add_argument("--brief", required=True)
    parser.add_argument("--minutes", type=int, default=30)
    parser.add_argument("--words-per-minute", type=int, default=160)
    args = parser.parse_args()
    if min(args.minutes, args.words_per_minute) < 1 or not args.brief.strip():
        parser.error("Use positive length and pace and a nonempty brief")
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    create_transcript(folder, {"brief": args.brief, "minutes": args.minutes},
                      {"words_per_minute": args.words_per_minute}, args.prompt.resolve())
    print(folder / "story.txt")


if __name__ == "__main__":
    main()
