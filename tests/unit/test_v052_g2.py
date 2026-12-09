"""v0.52 G2: quota scheduler, lean-first routing (pipeline.mode: auto), loop breaker / rework budget."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL, quota as Q

W = lambda key, pct, label=None, model=None: {"key": key, "label": label or key, "pct": pct, "resets_at": "2026-11-01T09:00:00Z", "model": model}


class Quota(unittest.TestCase):
    CFG = {"schedule": "on", "reserve_pct": 20, "full_tier_pct": 80}

    def test_reserve(self):
        why = Q.decide([W("5h", 10), W("7d", 81)], "light", self.CFG)
        self.assertIn("keeping the last 20%", why)
        self.assertEqual(Q.decide([W("5h", 10), W("7d", 79)], "light", self.CFG), "")

    def test_full_tier_waits(self):
        ws = [W("5h", 85), W("7d", 40)]
        self.assertIn("full-tier", Q.decide(ws, "full", self.CFG))
        self.assertEqual(Q.decide(ws, "standard", self.CFG), "")

    def test_scoped_window_only_when_routed(self):
        ws = [W("5h", 10), W("7d", 10), W("7d:fable", 95, model="Fable")]
        self.assertEqual(Q.decide(ws, "full", self.CFG, used={"opus", "sonnet"}), "")
        self.assertTrue(Q.decide(ws, "full", self.CFG, used={"fable"}))

    def test_off_and_settings(self):
        self.assertEqual(Q.decide([W("7d", 99)], "light", {**self.CFG, "schedule": "off"}), "")
        with tempfile.TemporaryDirectory() as d:
            s = Q.settings(Path(d))
            self.assertEqual((s["schedule"], s["reserve_pct"], s["full_tier_pct"]), ("warn", 20.0, 80.0))


class Route(unittest.TestCase):
    def test_risk(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            self.assertEqual(PL.risk(w, "E1-T1", "E1-T1 | Fix the footer wording\n  tier: standard", ""), [])
            r = PL.risk(w, "E1-T2", "Add password reset\n  tier: full", "REQUIRED (src/auth.py)")
            self.assertIn("touches security paths", r)
            self.assertTrue(any(x.startswith("risky words") and "password" in x for x in r))
            self.assertIn("tier: full", r)
            self.assertEqual(PL.risk(w, "E1-T3", "Prerole cleanup in the authoring docs", ""), [])
            self.assertEqual(PL.risk(w, "E1-T4", "Database migrations for roles", ""), ["risky words: migrat, role"])

    def test_lean_routed(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            (w / ".agentickit").mkdir()
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  mode: kit\n", encoding="utf-8")   # v0.84.0 auto retired
            self.assertFalse(PL.lean_routed(w, "E1-T1"))
            PL.ledger_append(w, "E1-T1", ["ROUTE: lean — no risk signals (lean first)"])
            self.assertTrue(PL.lean_routed(w, "E1-T1"))
            PL.ledger_append(w, "E1-T1", ["ROUTE: kit — risky words: auth"])
            self.assertFalse(PL.lean_routed(w, "E1-T1"))
            self.assertTrue(PL.applies(w, "E1-T1", "standard", "kit")[0])
            self.assertTrue(PL.applies(w, "E1-T1", "full", "kit")[0])     # v0.80.69: full runs on the kit pipeline too


class Loop(unittest.TestCase):
    CFG = {"loop_breaker": "warn", "rework_budget_ratio": 1.5}

    def test_same_failure(self):
        fps: list = []
        red = "### checks\nFAILED tests/test_a.py::test_total - assert 3 == 4"
        self.assertEqual(PL.loop_check(red, fps, 1.0, 0.2, self.CFG), "")
        self.assertIn("same failure", PL.loop_check(red, fps, 1.0, 0.4, self.CFG))
        self.assertEqual(PL.loop_check("### checks\nFAILED tests/test_b.py::test_x", fps, 1.0, 0.5, self.CFG), "")

    def test_budget(self):
        self.assertIn("more than 1.5×", PL.loop_check("a", [], 1.0, 1.6, self.CFG))
        self.assertEqual(PL.loop_check("a", [], 1.0, 1.6, {**self.CFG, "rework_budget_ratio": 0}), "")
        self.assertEqual(PL.loop_check("a", ["x"], 1.0, 9, {**self.CFG, "loop_breaker": "off"}), "")


if __name__ == "__main__":
    unittest.main()


class AutoRun(unittest.TestCase):
    def test_auto_was_retired_and_runs_standard(self):   # v0.84.0
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d)
            (w / ".agentickit").mkdir()
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  mode: auto\n", encoding="utf-8")
            s = PL.settings(w)
            self.assertEqual((s["mode"], s["profile"], s["retired"]), ("core", "standard", "auto"))