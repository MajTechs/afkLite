"""v0.73.3: delete one chat conversation or all of them (the kit's copy)."""
import json
import tempfile
import unittest
from pathlib import Path

from agentickit import chat


class Delete(unittest.TestCase):
    def test_one_and_all(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        for conv, q in (("a", "1"), ("b", "2"), ("a", "3")):
            chat._record(w, {"conv": conv, "q": q, "a": "x", "t": q, "cost": 0.01})
        self.assertEqual(chat.delete(w, "a"), 2)
        self.assertEqual([c["conv"] for c in chat.conversations(w)], ["b"])
        self.assertEqual(chat.delete(w, "nope"), 0)
        self.assertEqual(chat.delete(w, None), 1)
        self.assertEqual(chat.conversations(w), [])
        self.assertEqual(chat.delete(Path(tempfile.mkdtemp()), None), 0)   # no file yet

    def test_panel_has_the_buttons(self):
        html = (Path(chat.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="ch-del"', html); self.assertIn('id="ch-delall"', html); self.assertIn("/api/chat/delete", html)


class Down(unittest.TestCase):
    def test_down_says_when_nothing_runs(self):
        from click.testing import CliRunner
        from agentickit.cli import main
        r = CliRunner().invoke(main, ["down", "--port", "7"])
        self.assertEqual(r.exit_code, 0, r.output); self.assertIn("nothing listens on port 7", r.output)   # v0.80.54 wording
