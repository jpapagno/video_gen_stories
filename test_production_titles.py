from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from production_titles import choose_title, format_title, hook_id, templates
from pipeline_io import read_json, write


STORY = "The Night Folding of the Practice Cloaks"


class ProductionTitleTests(unittest.TestCase):
    def test_library(self):
        library = templates()
        self.assertEqual(len(library), 100)
        self.assertEqual(len(set(map(hook_id, library))), 100)
        for template in library:
            self.assertEqual(len(hook_id(template).split()), 3)
            self.assertEqual(template.count("{story}"), 1)
            title = template.format(story=STORY)
            self.assertIn(STORY, title)
            self.assertLessEqual(len(title), 100)
            self.assertNotIn("Hogwarts After Dark", title)
            self.assertNotIn("+ 7 Sleep Stories", title)

    def test_rotation_and_resume(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            titles = []
            for number in range(101):
                # Both automatic production modes share local title history.
                prefix = "production" if number % 2 else "handoff"
                folder = root / f"{prefix}-{number:03}"
                folder.mkdir()
                title = choose_title(folder, {}, STORY)
                titles.append(title)
                report = read_json(folder / "manifest.json")
                self.assertEqual(choose_title(folder, report, "Another story"), title)
            self.assertEqual(len(set(titles[:100])), 100)
            self.assertEqual(titles[100], titles[0])

    def test_long_title_kept_intact(self):
        story = "A" * 75
        with TemporaryDirectory() as directory:
            title = choose_title(Path(directory), {}, story)
            self.assertIn(story, title)
            self.assertLessEqual(len(title), 100)
        self.assertIsNone(format_title(templates()[0], story))

    def test_existing_title_preserved(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            write(folder / "title.txt", "Previously uploaded title")
            self.assertEqual(choose_title(folder, {}, STORY), "Previously uploaded title")


if __name__ == "__main__":
    unittest.main()
