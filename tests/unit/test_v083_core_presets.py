"""v0.83.0 core presets: lite (default — no compile), lean (the strong model builds alone from a short brief, the kit's
checks after), full (the v0.82 pipeline)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit.plugins.core_v2 import flow as F
from agentickit import agents_sync

from test_v082_core_mode import Runner, builder, check, _go, TICKET   # noqa: F401
from test_v08075_lean_proof import Checks, _ledger, _repo

BASE = "git:\n  merge_mode: kit\npipeline:\n  mode: core\nproof:\n  contract: off\n  mutation: off\n"


class Presets(unittest.TestCase):
    def test_lite_is_the_default_and_turns_the_compile_off(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_repo(d, BASE + "core:\n  spec: on\n"))
            self.assertEqual(s["preset"], "lite")
            self.assertEqual((s["spec"], s["advisor"], s["spec_check"]), ("off", "on", "on"))
            self.assertEqual(s["builder_model"], "sonnet")

    def test_lean_builds_with_the_strong_model_and_nothing_else(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            s = F.settings(_repo(d, BASE + "core:\n  preset: lean\n  strong_model: fable\n  advisor: on\n"))
            self.assertEqual((s["spec"], s["advisor"], s["spec_check"]), ("off", "off", "off"))
            self.assertEqual(F.strong_model({"strong_model": s["builder_model"]}), "claude-fable-5-2")

    def test_full_keeps_the_switches_and_an_unknown_preset_is_lite(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            self.assertEqual(F.settings(_repo(d, BASE + "core:\n  preset: full\n"))["spec"], "on")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            self.assertEqual(F.settings(_repo(d, BASE + "core:\n  preset: Turbo\n"))["preset"], "lite")


class LiteFlow(unittest.TestCase):
    def test_standard_ticket_is_one_builder_with_the_advisor_and_no_spec_writer(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, BASE)
            out, r = _go(w, {"coder": [builder()]}, checks=Checks([True] * 4))
            self.assertEqual([c[0] for c in r.calls], ["coder"])
            self.assertEqual(r.kw[0][1].get("extra_args"), ["--advisor", "opus"])
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertIn("core lite: standard", _ledger(w))


class LeanFlow(unittest.TestCase):
    def test_one_strong_session_short_brief_lean_agent_no_check(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, BASE + "core:\n  preset: lean\n")
            out, r = _go(w, {"coder": [builder()]}, checks=Checks([True] * 4), routing={"tier": "full"})
            self.assertEqual([c[0] for c in r.calls], ["coder"])          # no spec-writer, no spec-checker even on full
            self.assertEqual(r.calls[0][1], "opus")
            self.assertEqual(r.kw[0][1].get("agent_def"), "builder-lean")
            self.assertIsNone(r.kw[0][1].get("extra_args"))
            p = r.prompts[0][1]
            self.assertIn("Build the ticket above and make it work", p)
            self.assertNotIn("You are the only builder", p)
            self.assertIn("RESULT: COMPLETE", out["text"])

    def test_security_required_still_gets_the_security_check(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, BASE + "core:\n  preset: lean\n")
            out, r = _go(w, {"coder": [builder()], "spec-checker": [check(["met", "met"], [])]},
                         checks=Checks([True] * 4), security="REQUIRED — touches auth")
            self.assertEqual([c[0] for c in r.calls], ["coder", "spec-checker"])
            self.assertIn("security: PASS", _ledger(w))

    def test_red_checks_still_go_back_to_the_same_session(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, BASE + "core:\n  preset: lean\n")
            out, r = _go(w, {"coder": [builder(), builder({"lib/y.py": "z = 2\n"}, "fix")]}, checks=Checks([False, True, True]))
            self.assertEqual([c[0] for c in r.calls], ["coder", "coder"])
            self.assertEqual(r.calls[1][2], "sid-coder")
            self.assertIn("checks are red", r.prompts[1][1])


class Template(unittest.TestCase):
    def test_builder_lean_template_is_known_and_short(self):
        src = Path(__file__).resolve().parents[2] / "claude_templates" / "agents" / "builder-lean.md"
        data = src.read_bytes()
        self.assertIn(agents_sync.digest(data), agents_sync.KNOWN["builder-lean.md"])
        self.assertLess(len(data), 1500)


if __name__ == "__main__":
    unittest.main()
