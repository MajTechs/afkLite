"""v0.80.7 (audit R6–R8 leftovers): choices that stick, settings that can be set, readable errors, setup asked once."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import cliagents as CA
from agentickit.config_file import slices_settings, stuck_settings

ROOT = Path(__file__).resolve().parents[2] / "src" / "agentickit"


def _w(cfg=""):
    w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class Choices(unittest.TestCase):
    def test_picking_claude_clears_the_other_tools_routing(self):
        w = _w()
        CA.choose(w, "cursor", "all")
        self.assertTrue(CA.mixed(w))
        said = CA.choose(w, "claude")
        self.assertIn("back on Claude Code", said[0])
        s = CA.settings(w)
        self.assertEqual((s["default"], s["roles"]), (None, {})); self.assertFalse(CA.mixed(w))
        self.assertIn("nothing else changed", CA.choose(_w(), "claude")[0])


class Settings(unittest.TestCase):
    def test_same_failure_cap_can_be_set(self):
        self.assertEqual(slices_settings(_w())["same_failure_cap"], 3)
        self.assertEqual(slices_settings(_w("slices:\n  same_failure_cap: 5\n"))["same_failure_cap"], 5)
        from agentickit import settings_schema as ss
        for path in ("slices.same_failure_cap", "stuck.silent_minutes"):
            self.assertIsNotNone(ss.field(path), path)
        self.assertEqual(stuck_settings(_w("stuck:\n  silent_minutes: 0\n"))["silent_minutes"], 0.0)


class Dashboard(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    def test_errors_are_text_not_json(self):
        self.assertIn("function errText(t)", self.html)
        self.assertIn("throw new Error(errText(await r.text()))", self.html)
        self.assertIn("msg.textContent = errText(text)", self.html)

    def test_closing_the_setup_by_accident_is_not_an_answer(self):
        self.assertIn("if (e.target === ov) psClose(false); });", self.html)
        self.assertIn("document.getElementById('ps-ov')) psClose(false); }", self.html)
        self.assertIn("document.addEventListener('keydown', psEsc); }", self.html)        # still wired (not eaten by a comment)
        self.assertNotRegex(self.html, r"psClose\(false\); \}\);\s*//")

    def test_init_marks_the_setup_as_asked(self):
        self.assertIn('{"project_setup.done": True}', (ROOT / "cli.py").read_text(encoding="utf-8"))


class Chat(unittest.TestCase):
    def test_no_login_is_said_plainly(self):
        from agentickit import chat
        for t in ("Failed to authenticate. API Error: 401", "Invalid API key · Please run /login", "OAuth token has expired"):
            self.assertTrue(chat._NO_LOGIN.search(t), t)
        self.assertFalse(chat._NO_LOGIN.search("the login page renders"))
        self.assertIn("no model is signed in for chat", (ROOT / "chat.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
