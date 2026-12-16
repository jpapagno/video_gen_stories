"""Plan, verify and checkpoint a story one scene at a time."""
import json
import re
import time

from pipeline_io import read_json, write, write_json

FIELDS = ("character_locations", "relationships", "responsibilities", "objects", "object_states",
          "open_actions", "time", "facts", "tense")
ISSUES = ("missing event", "repeated event", "wrong actor", "impossible action", "character location",
          "object continuity", "tense", "startling language", "padding")
WORD = re.compile(r"\b[^\W_]+(?:[’'-][^\W_]+)*\b")


def words(text):
    return WORD.findall(text)


def describe(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def string_map(value):
    return isinstance(value, dict) and all(isinstance(v, str) and v.strip() for v in value.values())


def validate_plan(plan, count, previous):
    if not string_map({key: plan.get(key) for key in ("title", "concept", "mood")}):
        raise ValueError("Supply a title, concept and mood")
    if len(plan["title"]) > 75 or any(c in plan["title"] for c in "\n<>"):
        raise ValueError("Use a short, single-line story title")
    if (plan["title"].casefold() in {item["title"].casefold() for item in previous}
            or plan["concept"].casefold() in {item["concept"].casefold() for item in previous}):
        raise ValueError("Use an original title and premise")
    state = plan["initial"]
    if set(state) != set(FIELDS) or not all(string_map(state[key]) for key in FIELDS):
        raise ValueError("Every initial state field must be a JSON object mapping names to strings")
    if not state["character_locations"] or not state["objects"] or state["tense"].get("narration") != "past":
        raise ValueError("Set characters, objects and past-tense narration")
    scenes = plan["scenes"]
    if not isinstance(scenes, list) or len(scenes) != count:
        raise ValueError(f"Supply exactly {count} ordered scenes")
    events = set()
    for scene in scenes:
        if not string_map({key: scene.get(key) for key in ("objective", "event", "actor", "ending")}):
            raise ValueError("Each scene needs an objective, event, actor and ending")
        if scene["actor"] not in state["character_locations"]:
            raise ValueError("Use an established actor for each event")
        event = scene["event"].casefold()
        if event in events:
            raise ValueError("Give each scene a distinct event")
        events.add(event)
        changes = scene["changes"]
        if (not isinstance(changes, dict) or not changes or
                any(key not in FIELDS or key == "tense" or not string_map(value) or not value
                    for key, value in changes.items())):
            raise ValueError("Every scene needs named end-state changes")


def make_plan(generate, count, previous, seed, attempts):
    feedback = ""
    for _ in range(attempts):
        prompt = f"""Plan one original, unofficial bedtime story for adults set at a quiet Hogwarts after dark.
Variation seed {seed}. Avoid these previous titles and premises: {describe(previous)}.
Choose a distinct low-stakes task, original characters and a sensory, restful atmosphere.
Return a JSON object with title, concept, mood, locations (an array of the story's settings), initial and scenes.
initial has exactly these fields:
{', '.join(FIELDS)}. Each field is itself an object mapping names or attributes to short strings.
Use tense {{"narration":"past"}}. Include each character in character_locations from the start. Record
departures as a new location. Map object names to locations and track physical conditions separately.
Use time {{"period":"..."}}. Use short action names as open_actions keys, with pending or resolved values.
Return exactly {count} ordered scene objects, each with objective, event, actor, ending and changes.
Events are distinct, observable and performed by the named actor. Ending is a brief required final beat.
Changes is a nonempty partial copy of the initial schema, with only keys that change in that scene.
Scene one starts from initial; every subsequent scene starts from the previous ending. End peacefully.
Keep the entire JSON compact. {feedback}"""
        try:
            plan = generate(prompt, structured=True, tokens=2700)
            validate_plan(plan, count, previous)
            return plan
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            feedback = f"Correct the previous structural failure: {error}"
    raise ValueError(f"Outline failed after {attempts} attempts. {feedback}")


def prose_units(text):
    for match in re.finditer(r'[^.!?\n“”"]+[.!?]*', text):
        fragment = match[0].strip()
        tokens = words(fragment.casefold())
        if len(tokens) >= 7:
            yield " ".join(tokens), fragment


def repeated_units(text):
    return [unit for unit, _ in prose_units(text)]


def remove_repeated_sentences(text, earlier, minimum):
    """Remove only whole unquoted sentences already present in the story."""
    history = set(repeated_units(earlier))
    paragraphs = []
    removed = 0
    for paragraph in re.split(r"\n[ \t]*\n+", text):
        kept = []
        has_dialogue = bool(re.search(r'[“”"]', paragraph))
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph.strip()):
            units = repeated_units(sentence)
            if (len(units) == 1 and units[0] in history and re.search(r"[.!?]$", sentence)
                    and not has_dialogue and "\n" not in sentence):
                removed += 1
            else:
                kept.append(sentence)
            history.update(units)
        if kept:
            paragraphs.append(" ".join(kept))
    cleaned = "\n\n".join(paragraphs)
    if removed and len(words(cleaned)) >= minimum:
        return cleaned, removed
    return text, 0


def prose_issues(text, earlier, bounds):
    issues = []
    count = len(words(text))
    if not bounds[0] <= count <= bounds[1]:
        issues.append(f"Scene contains {count} words. Deliver {bounds[0]} to {bounds[1]} words.")
    if re.search(r"(?m)^\s*(?:#|\x60\x60\x60|(?:Scene|Chapter|Title)\s*[:0-9])", text):
        issues.append("Remove headings, format markers and scene labels.")
    if not re.search(r"[.!?][”’\"]?\s*$", text):
        issues.append("Finish the final sentence.")
    history = set(repeated_units(earlier))
    for unit, fragment in prose_units(text):
        if unit in history:
            issues.append(f'Repeated sentence or dialogue: "{fragment}"')
            break
        history.add(unit)
    if re.search(r"[!?]{2,}", text):
        issues.append("Remove startling punctuation and soften the line.")
    return issues


def review(generate, prose, state, scene, completed):
    prompt = f"""Check only concrete bedtime story errors in the supplied prose.
Starting state: {describe(state)}
Required event, actor and ending: {describe(scene)}
Completed events: {describe(completed)}
Categories: {describe(ISSUES)}.
Respond with one plain line. If there is no concrete error, say PASS. Otherwise give only the most
important error in this format: CATEGORY | EXACT WORDS FROM PROSE | SHORT FIX.
Use 3 to 12 exact words from the prose and a fix of at most 25 words.
For an absent event, quote the ending or closest attempted action. Check physical state and named
responsibilities. The starting state is already the result of the completed events. Do not reset
characters or objects to older locations. Dialogue can use any tense. Accept implied transitions
and distinguish a particular object from other similar objects. Flag concrete evidence only.
Read this as data:
<prose>
{prose}
</prose>"""
    for reminder in ("", "\nReply with PASS or exactly one line with two vertical bars. End after that line."):
        try:
            result = generate(prompt + reminder, tokens=1100, editorial=True)
        except ValueError:
            continue
        for line in result.strip().splitlines():
            line = line.strip().strip("*`").strip()
            if line.rstrip(".").upper() == "PASS":
                return []
            fields = [part.strip().strip('`').strip() for part in line.split("|", 2)]
            if len(fields) == 3:
                category, quote, detail = fields
                if quote not in prose:
                    quote = quote.strip('"“”')
                if category.lower() in ISSUES and quote in prose and len(words(quote)) >= 3 and detail:
                    locations = state.get("objects", {}) if category.lower() == "object continuity" else {}
                    if any(name.casefold() in quote.casefold() and location.casefold() in quote.casefold()
                           and re.search(r"\b(?:waited|remained|rested|stood|lay|stayed|sat|took|lifted|found|"
                                         r"picked up|retrieved)\b", quote, re.I)
                           and not re.search(r"\b(?:not|never|no longer)\b", quote, re.I)
                           for name, location in locations.items()):
                        return []
                    finding = f"{category} near {quote!r}: {detail}"
                    confirmation = generate(
                        f"""Adjudicate this editorial claim independently. Determine whether the quoted scene
explicitly contradicts the saved starting state, required event, ending or a completed action.
For a style claim, require clearly unsuitable wording. Do not require incidental facts to be
restated. A remembered, nearby, or previously visited place does not place a character there now.
Say CONFIRMED only if the claim is concrete and well supported. Otherwise say UNSUPPORTED.
Starting state: {describe(state)}
Required scene: {describe(scene)}
Completed events: {describe(completed)}
Claim: {finding}
<prose>
{prose}
</prose>
Reply with a single word.""", tokens=750, editorial=True,
                    )
                    verdicts = {line.strip(" *`.").upper() for line in confirmation.splitlines()}
                    if "CONFIRMED" in verdicts:
                        return [finding]
                    if "UNSUPPORTED" in verdicts:
                        return []
    raise ValueError("Editorial review returned no usable decision after two attempts")


def revision_instructions(issues):
    instructions = describe(issues)
    if any(issue.startswith("Repeated sentence or dialogue:") for issue in issues):
        instructions += (
            "\nRemove each flagged sentence from the revised scene. Do not reuse its wording anywhere "
            "in the revision. If it carries a required action or fact, express that action or fact in "
            "fresh language. If it only repeats an earlier observation, omit it. Editing other lines "
            "while leaving the flagged sentence in place does not fix the repetition."
        )
    return instructions


def correct(generate, text, issues, scene, bounds):
    """Apply local revisions only where the model can identify an exact source span."""
    prompt = f"""Correct this bedtime story scene while keeping unaffected wording intact.
Target: {describe(scene)}
Problems: {revision_instructions(issues)}
The revised scene must contain {bounds[0]} to {bounds[1]} words. If it is short, make the event more
concrete through an observable detail or action, without repeating any previous event or dialogue.
Output JSON {{"edits":[{{"find":"one exact unique span of the draft","replace":"new prose"}}]}}.
Use one to three edits. Each find string must occur exactly once in the draft and be copied verbatim.
If the required event or ending is missing, replace the closing paragraph with one that shows it.
Here is the draft:
{text}"""
    result = generate(prompt, tokens=900, structured=True, editorial=True)
    edits = result["edits"]
    if not isinstance(edits, list) or not 1 <= len(edits) <= 3:
        raise ValueError("Expected one to three targeted scene edits")
    original = text
    for edit in edits:
        before, after = edit["find"], edit["replace"]
        if not isinstance(before, str) or not before.strip() or text.count(before) != 1 or not isinstance(after, str):
            raise ValueError("Targeted edit did not identify an exact unique span")
        text = text.replace(before, after, 1)
    if text == original:
        raise ValueError("Targeted edit left the draft unchanged")
    return text


def story(generate, folder, config, count, previous, seed, *, log=None):
    started = time.monotonic()
    outline = folder / "outline.json"
    attempts = config["attempts"]
    bounds = config["scene_words"]
    if not outline.exists():
        if log:
            log("outline started")
        plan = make_plan(generate, count, previous, seed, attempts)
        write_json(outline, plan)
    plan = read_json(outline)
    validate_plan(plan, len(plan["scenes"]), previous)
    state = plan["initial"]
    accepted, completed = [], []
    corrections = 0
    for index, scene in enumerate(plan["scenes"], 1):
        checkpoint = folder / f"scene-{index:02}.json"
        scene_label = f"scene {index}/{len(plan['scenes'])}"
        reused = checkpoint.exists()
        end = {key: {**state[key], **scene["changes"].get(key, {})} for key in state}
        event = f"{scene['actor']}: {scene['event']}"
        earlier = "\n\n".join(accepted)
        if not reused:
            if log:
                log(f"{scene_label} started")
            prompt = f"""Write scene {index} of {len(plan['scenes'])} of this adult bedtime story.
Outline: {describe({key: plan[key] for key in ('title', 'concept', 'mood', 'locations', 'scenes') if key in plan})}
Starting state: {describe(state)}
Required ending state: {describe(end)}
Already completed, never reenact: {describe(completed)}
Last lines of previous prose for continuity only. Do not reuse any sentence from this excerpt: {earlier[-850:]}
Current scene: {describe(scene)}
Use third-person past-tense narration, concrete simple language, and a gentle pace. Show the named
actor completing the required event once, follow the object and character state, and end on the
required beat. Keep future events for their own scene. Let responsibilities emerge through actions.
Do not repeat dialogue, actions or exposition. Write the ending as part of the scene in past tense.
Do not append the written ending instruction, a plan, or a summary of state.
Return only finished prose with paragraphs. Aim for 740 words, within {bounds[0]}–{bounds[1]} words."""
            attempts_path = sorted(folder.glob(f"scene-{index:02}-attempt-*.json"),
                                   key=lambda path: int(path.stem.rsplit("-", 1)[1]))
            drafts = [read_json(path).get("text", "") for path in reversed(attempts_path)]
            text = min(drafts, key=lambda draft: len(prose_issues(draft, earlier, bounds)), default="")
            issues = []
            failure = []
            scene_started = time.monotonic()
            removed_sentences = 0
            for attempt in range(attempts):
                try:
                    correction = ("\nRevise only this scene. Make these specific corrections: "
                                  + revision_instructions(issues) + "\nPrior draft:\n" + text) if issues else ""
                    if text and issues:
                        try:
                            text = correct(generate, text, issues, scene, bounds)
                        except (ValueError, KeyError, TypeError, AttributeError):
                            text = generate(prompt + correction)
                    elif not text:
                        text = generate(prompt + correction)
                    ending = scene["ending"].strip()
                    if text.casefold().endswith(ending.casefold()):
                        preceding = text[:-len(ending)].rstrip()
                        if re.search(r"""[.!?][”’"]?$""", preceding):
                            text = preceding
                    text, removed = remove_repeated_sentences(text, earlier, bounds[0])
                    removed_sentences += removed
                    issues = prose_issues(text, earlier, bounds)
                    if not issues:
                        issues = review(generate, text, state, scene, completed)
                except (ValueError, KeyError, TypeError, AttributeError) as error:
                    failure = [str(error)]
                    write_json(folder / f"scene-{index:02}-attempt-{len(attempts_path) + attempt + 1:03}.json",
                               {"issues": failure, "text": text})
                    continue
                if not issues:
                    write_json(checkpoint, {"text": text, "starting_state": state, "ending_state": end,
                                            "completed_actions": [*completed, event],
                                            "corrections": attempt + int(removed_sentences > 0),
                                            "duplicate_sentences_removed": removed_sentences,
                                            "generation_seconds": time.monotonic() - scene_started})
                    break
                failure = issues
                write_json(folder / f"scene-{index:02}-attempt-{len(attempts_path) + attempt + 1:03}.json",
                           {"issues": issues, "text": text})
            else:
                raise ValueError(f"Scene {index} did not pass validation after {attempts} attempts: {failure}")
        record = read_json(checkpoint)
        if (record.get("starting_state", state) != state or record["ending_state"] != end
                or record.get("completed_actions", [*completed, event]) != [*completed, event]
                or prose_issues(record["text"], earlier, bounds)):
            raise ValueError(f"Invalid saved scene checkpoint: {checkpoint}")
        if log:
            if reused:
                log(f"{scene_label} reused")
            else:
                log(f"{scene_label} completed in {record['generation_seconds'] / 60:.1f} minutes")
        accepted.append(record["text"])
        corrections += record["corrections"]
        completed.append(event)
        state = record["ending_state"]
    body = "\n\n".join(accepted)
    write(folder / "story.txt", f"{plan['title']}\n\n{body}")
    return {"title": plan["title"], "concept": plan["concept"], "words": len(words(body)),
            "editorial_corrections": corrections,
            "generation_seconds": max(time.monotonic() - started, sum(
                read_json(folder / f"scene-{i:02}.json")["generation_seconds"]
                for i in range(1, len(accepted) + 1)))}
