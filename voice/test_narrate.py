"""Check recovery when a Qwen narration chunk reaches its token cap."""
from types import SimpleNamespace
import unittest

from .narrate import recover_capped_chunk


class NarrationRecovery(unittest.TestCase):
    def test_retries_only_capped_segments_without_dropping_text(self):
        source = "The lamp stayed lit. She turned toward the hall."
        attempted = []

        def synthesize(text):
            attempted.append(text)
            return SimpleNamespace(text=text, size=100 if text.startswith("She turned toward") else 40)

        result = recover_capped_chunk(source, synthesize, 100)
        self.assertEqual(" ".join(part.text for part in result), source)
        self.assertEqual(attempted, ["The lamp stayed lit.", "She turned toward the hall.",
                                     "She turned", "toward the hall."])

    def test_stops_if_even_one_word_hits_the_cap(self):
        with self.assertRaisesRegex(RuntimeError, "still hit its token cap"):
            recover_capped_chunk("quiet night", lambda text: SimpleNamespace(size=100), 100)


if __name__ == "__main__":
    unittest.main()
