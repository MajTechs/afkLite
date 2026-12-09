"""v0.33 proof: golden cases, grading, statistics, compare/gate, scoreboard."""
import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from agentickit import evalsuite as ev


def _wd():
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    return w


def _row(case, ok, hidden, cost, t=600.0, build="b", infra=""):
    return {"build": build, "case": case, "run": 1, "ok": ok, "hidden": hidden, "cost": cost, "time_s": t, "infra": infra, "caught": 0, "end": "done", "t": 1}


class Cases(unittest.TestCase):
    def test_ten_packaged_cases_with_meta(self):
        cs = ev.cases()
        self.assertGreaterEqual(len(cs), 10)
        for c in cs:
            d = Path(c["dir"])
            self.assertTrue(list((d / "hidden").glob("*.hidden.test.mjs")), c["name"])
            self.assertIn("tier: ", (d / "BACKLOG.md").read_text(encoding="utf-8"))
            self.assertIn(c["tier"], ("light", "standard", "full"))

    def test_project_case_overrides_and_pick(self):
        w = _wd()
        d = w / ".agentickit" / "evals" / "golden" / "csv"
        shutil.copytree(Path(ev.PACKAGED) / "csv", d)
        (d / "case.json").write_text(json.dumps({"title": "mine", "tier": "light"}), encoding="utf-8")
        by = {c["name"]: c for c in ev.cases(w)}
        self.assertEqual(by["csv"]["source"], "project"); self.assertEqual(by["csv"]["title"], "mine")
        self.assertEqual([c["name"] for c in ev.pick(ev.cases(w), "csv,money")], ["csv", "money"])
        with self.assertRaises(ValueError):
            ev.pick(ev.cases(w), "nope")

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_hidden_tests_count_a_missing_module_as_all_failed(self):
        repo = Path(tempfile.mkdtemp())
        c = {c["name"]: c for c in ev.cases()}["money"]
        h = ev.hidden_tests(c, repo)
        self.assertEqual(h["passed"], 0); self.assertGreaterEqual(h["total"], 10)


class Stats(unittest.TestCase):
    def test_fisher_wilson_sign(self):
        self.assertLess(ev.fisher_less(2, 20, 18, 20), 0.001)
        self.assertGreater(ev.fisher_less(18, 20, 18, 20), 0.4)
        lo, hi = ev.wilson(27, 30)
        self.assertTrue(0.7 < lo < 0.9 < hi <= 1.0)
        self.assertAlmostEqual(ev.sign_test(10, 0), 2 / 1024)
        self.assertEqual(ev.sign_test(0, 0), 1.0)

    def test_permutation_within_cases(self):
        base = [(c, v) for c in "abcde" for v in (1.0, 1.1, 0.9)]
        worse = [(c, v + 0.5) for c, v in base]
        self.assertLess(ev.perm_test(base, worse, "higher", 3000), 0.01)
        self.assertGreater(ev.perm_test(base, list(base), "higher", 3000), 0.3)
        # a case only one build ran says nothing
        self.assertEqual(ev.perm_test([("a", 1.0)], [("b", 9.0)], "higher", 100), 1.0)


class CompareGate(unittest.TestCase):
    def test_regression_blocks_and_infra_is_left_out(self):
        base = [_row(c, True, 1.0, 1.0) for c in "abcdefghij" for _ in range(3)]
        new = [_row(c, c in "ab", 0.6 if c not in "ab" else 1.0, 1.0) for c in "abcdefghij" for _ in range(3)]
        new.append(_row("a", False, 0.0, 0.0, infra="daemon did not answer"))
        ok, msg, c = ev.gate(base, new, iters=2000)
        self.assertFalse(ok); self.assertIn("pass", c["regressions"]); self.assertEqual(c["new"]["infra"], 1)
        self.assertIn("regression", msg)

    def test_same_quality_passes_and_cost_tolerance(self):
        base = [_row(c, True, 1.0, 1.0 + 0.01 * i) for c in "abcdefghij" for i in range(3)]
        new = [_row(c, True, 1.0, 1.05 + 0.01 * i) for c in "abcdefghij" for i in range(3)]
        ok, _, c = ev.gate(base, new, iters=2000)
        self.assertTrue(ok, c["regressions"])            # +5% cost is inside the 10% tolerance
        pricey = [_row(c, True, 1.0, 1.5 + 0.01 * i) for c in "abcdefghij" for i in range(3)]
        ok, _, c = ev.gate(base, pricey, iters=2000)
        self.assertFalse(ok); self.assertEqual(c["regressions"], ["cost"])

    def test_gate_fails_closed_on_thin_data(self):
        ok, msg, _ = ev.gate([_row("a", True, 1, 1)], [_row("a", True, 1, 1)])
        self.assertFalse(ok); self.assertIn("not enough runs", msg)


class Scoreboard(unittest.TestCase):
    def test_empty_and_filled(self):
        w = _wd()
        d = ev.scoreboard(w)
        self.assertIn("No eval runs yet", (w / "docs" / "scoreboard.md").read_text(encoding="utf-8"))
        for b, ok in (("v1", True), ("v2", False)):
            for c in "abc":
                ev.record(w, _row(c, ok, 1.0 if ok else 0.5, 2.0, build=b))
        d = ev.scoreboard(w)
        md = (w / "docs" / "scoreboard.md").read_text(encoding="utf-8")
        self.assertEqual([b["build"] for b in d["builds"]], ["v1", "v2"])
        self.assertIn("| v1 | 3 | 100% |", md); self.assertIn("v1 → v2", md)
        self.assertTrue((w / "docs" / "scoreboard.json").exists())


if __name__ == "__main__":
    unittest.main()
