"""Exercise scene recovery without a GPU."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pipeline_io import read_json, write_json
from production_story import FIELDS, remove_repeated_sentences, review, story


class SceneRecovery(unittest.TestCase):
    def test_removes_only_repeated_prose_when_the_draft_remains_long_enough(self):
        repeated = "The harp woman’s eyes were half closed."
        first = "Elara looked toward the portraits on the wall."
        last = "The child with the cat was asleep."
        dialogue = f"“Look at the painting. {repeated} We can leave now.”"
        draft = f"{first} {repeated} {last}\n\n{dialogue}"
        self.assertEqual(remove_repeated_sentences(draft, repeated, 12),
                         (f"{first} {last}\n\n{dialogue}", 1))
        self.assertEqual(remove_repeated_sentences(draft, repeated, 100), (draft, 0))

    def test_resume_keeps_accepted_scene_and_records_targeted_correction(self):
        state = {key: {} for key in FIELDS}
        state["character_locations"] = {"Nell": "hall"}
        state["objects"] = {"lamp": "shelf"}
        state["tense"] = {"narration": "past"}
        scene_one = {
            "objective": "Light the lamp", "event": "Lit the lamp", "actor": "Nell",
            "ending": "The lamp was lit", "changes": {"object_states": {"lamp": "lit"}},
        }
        scene_two = {
            "objective": "Put the matches away", "event": "Stored the matches", "actor": "Nell",
            "ending": "The matches were in the cupboard", "changes": {"objects": {"matches": "cupboard"}},
        }
        earlier = "Nell lit the lamp beside the broad blue window."
        final = "She set the matches inside a little oak cupboard."
        prompts = []

        def generate(prompt, *, structured=False, **_):
            prompts.append(prompt)
            if "Each find string" in prompt:
                return {"edits": [{"find": earlier, "replace": final}]}
            if prompt.startswith("Check only concrete"):
                return "PASS"
            return earlier if len(prompts) == 1 else final

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            write_json(folder / "outline.json", {
                "title": "The Evening Lamp", "concept": "Closing up the hall", "mood": "restful",
                "initial": state, "scenes": [scene_one, scene_two],
            })
            write_json(folder / "scene-01.json", {
                "text": earlier, "ending_state": {**state, "object_states": {"lamp": "lit"}},
                "corrections": 0, "generation_seconds": 1,
            })
            result = story(generate, folder, {"attempts": 3, "scene_words": [4, 20]}, 2, [], 1)
            self.assertIn('"object_states":{"lamp":"lit"}', prompts[0])
            self.assertIn(f'Repeated sentence or dialogue: \\"{earlier}\\"', prompts[1])
            self.assertIn("Do not reuse its wording anywhere", prompts[1])
            self.assertIn("express that action or fact in fresh language", " ".join(prompts[1].split()))
            self.assertEqual(result["editorial_corrections"], 1)
            self.assertEqual(read_json(folder / "scene-01.json")["text"], earlier)
            self.assertEqual(read_json(folder / "scene-02.json")["ending_state"]["objects"]["matches"], "cupboard")

    def test_review_retries_malformed_reply_and_requires_verbatim_evidence(self):
        replies = iter(["missing event | an invented quote | add the action",
                        "object continuity | lamp beside the window | keep the lamp on the shelf",
                        "CONFIRMED"])
        issues = review(lambda *_args, **_options: next(replies),
                        "She set the lamp beside the window.", {}, {}, [])
        self.assertEqual(issues, ["object continuity near 'lamp beside the window': keep the lamp on the shelf"])

    def test_review_uses_current_location_after_a_completed_move(self):
        verdict = "object continuity | Soft Cloth rested in Greenhouse Three | retrieve it from the bench"
        state = {"objects": {"Soft Cloth": "Greenhouse Three"}}
        self.assertEqual(review(lambda *_args, **_options: verdict,
                                "The Soft Cloth rested in Greenhouse Three by the jars.", state, {}, []), [])
        verdict = "object continuity | took the Soft Cloth from a shelf in Greenhouse Three | retrieve it from the bench"
        self.assertEqual(review(lambda *_args, **_options: verdict,
                                "Lina took the Soft Cloth from a shelf in Greenhouse Three.", state, {}, []), [])

    def test_review_requires_independent_confirmation_for_a_qualitative_claim(self):
        replies = iter(["character location | stairwell was empty behind him | move Bram out of the stairwell",
                        "UNSUPPORTED"])
        issues = review(lambda *_args, **_options: next(replies),
                        "In the greenhouse Bram remembered that the stairwell was empty behind him.", {}, {}, [])
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
