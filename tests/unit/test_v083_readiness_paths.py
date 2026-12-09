"""v0.83.0 readiness: a path in a pasted log or error isn't a folder the ticket needs (two real issues were parked as
"never started" for that); a path right after a word that asks to use it still blocks; anything else is unclear."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit.readiness import rules


class Paths(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())

    def r(self, text):
        return rules(self.w, text)[0]

    def test_paths_in_pasted_output_are_ignored(self):
        self.assertEqual(self.r("Could not read contents of '/home/user/.config/bat/config': No such file"), "ready")
        self.assertEqual(self.r("### Error\n```\n/home/jcab/json/tests/src/unit-udt.cpp:257: ERROR\n```\n"), "ready")
        self.assertEqual(self.r("> /home/bob/build failed at step 3"), "ready")
        self.assertEqual(self.r("Error\r\n```\r\nC:\\Users\\x\\a.cpp(3): error\r\n```"), "ready")

    def test_a_path_the_ticket_asks_to_use_still_blocks(self):
        self.assertEqual(self.r("Copy the clips from F:\\Footage\\raw into the repo"), "wait")
        self.assertEqual(self.r("Use the dataset in /mnt/data/sets/a.csv"), "wait")
        self.assertEqual(self.r("Read `/Users/bob/notes.md` first"), "wait")
        self.assertEqual(rules(self.w, "Once access to `F:\\Clips` is granted, import them", next_step=True)[0], "wait")

    def test_a_bare_mention_goes_to_the_model(self):
        v, why = rules(self.w, "The crash log mentions /home/alice/x.log once")
        self.assertEqual(v, "maybe")
        self.assertIn("/home/alice/x.log", why)

    def test_placeholder_homes_and_existing_paths_pass(self):
        self.assertEqual(self.r("Settings live in /home/user/.config/app.toml"), "ready")
        real = self.w / "assets"
        real.mkdir()
        self.assertEqual(self.r(f"Copy from {real} into the build"), "ready")


if __name__ == "__main__":
    unittest.main()
