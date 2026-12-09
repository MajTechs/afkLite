"""v0.53 G3: review card, conflict predictor, kit decision log, morning digest, ToS-safe preset, audit pack."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
import zipfile
from datetime import datetime
from pathlib import Path

from agentickit import conflicts as CF, digest as DG, kitlog as KL, reviewcard as RC

from _support import init_repo, git


def _repo(d):
    r = init_repo(Path(d) / "r", "main")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (r / "src" / "b.py").write_text("x\n", encoding="utf-8")
    git(r, "add", "-A"); git(r, "commit", "-qm", "base")
    return r


def _branch(r, name, path, text):
    git(r, "checkout", "-qb", name, "main")
    (r / path).write_text(text, encoding="utf-8")
    git(r, "commit", "-qam", name)
    git(r, "checkout", "-q", "main")


class KitLog(unittest.TestCase):
    def test_record_read(self):
        with tempfile.TemporaryDirectory() as d:
            KL.record(Path(d), "route", "lean", "no risk", "E1-T1")
            KL.record(Path(d), "quota", "held", "weekly 85%", "E1-T2")
            self.assertEqual([r["kind"] for r in KL.read(Path(d))], ["route", "quota"])
            self.assertEqual(KL.read(Path(d), ticket="E1-T2")[0]["why"], "weekly 85%")
            self.assertEqual(KL.read(Path(d), since=time.time() + 5), [])


class Conflicts(unittest.TestCase):
    def test_predict(self):
        with tempfile.TemporaryDirectory() as d:
            r = _repo(d)
            _branch(r, "afk/E1-T1", "src/a.py", "ONE\ntwo\nthree\n")
            _branch(r, "afk/E1-T2", "src/a.py", "uno\ntwo\nthree\n")      # same line → conflict
            _branch(r, "afk/E1-T3", "src/b.py", "y\n")                    # no overlap
            pairs = CF.predict(r, "main")
            self.assertEqual(len(pairs), 1)
            p = pairs[0]
            self.assertEqual({p["a"], p["b"]}, {"afk/E1-T1", "afk/E1-T2"})
            self.assertEqual(p["files"], ["src/a.py"])
            self.assertEqual(p["conflicts"], ["src/a.py"])
            row = CF.gate_row(r, "main", "afk/E1-T1")
            self.assertTrue(row["warn"]); self.assertIn("E1-T2", row["detail"])
            self.assertIsNone(CF.gate_row(r, "main", "afk/E1-T3"))

    def test_clean_overlap(self):
        with tempfile.TemporaryDirectory() as d:
            r = _repo(d)
            _branch(r, "t1", "src/a.py", "ONE\ntwo\nthree\n")
            _branch(r, "t2", "src/a.py", "one\ntwo\nTHREE\n")
            row = CF.gate_row(r, "main", "t1")
            self.assertFalse(row["warn"]); self.assertIn("merges cleanly", row["detail"])


class ReviewCard(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as d:
            r = _repo(d)
            (r / "BACKLOG.md").write_text("# Backlog\n\n## E1 — x\n- E1-T1 | todo | P1 | Fix totals | deps: -\n  module: app\n  - totals add up\n  - tests cover it\n", encoding="utf-8")
            git(r, "add", "-A"); git(r, "commit", "-qm", "bl")
            git(r, "checkout", "-qb", "afk/E1-T1")
            (r / "tests").mkdir(); (r / "tests" / "test_a.py").write_text("def test_a():\n    assert 1\n", encoding="utf-8")
            (r / "src" / "a.py").write_text("ONE\ntwo\nthree\n", encoding="utf-8")
            git(r, "add", "-A"); git(r, "commit", "-qm", "work"); git(r, "checkout", "-q", "main")
            KL.record(r, "route", "lean", "no risk signals (lean first)", "E1-T1")
            c = RC.build(r, None, "E1-T1")
            self.assertEqual(c["branch"], "afk/E1-T1")
            self.assertEqual(c["title"], "Fix totals")
            self.assertEqual(c["acceptance"], ["totals add up", "tests cover it"])
            self.assertEqual((len(c["files"]), c["tests_changed"]), (2, 1))
            self.assertIn("lean", c["route"])
            self.assertIn("## Proof", c["markdown"]); self.assertIn("tests", c["markdown"])


class Digest(unittest.TestCase):
    def test_build_and_due(self):
        with tempfile.TemporaryDirectory() as d:
            r = _repo(d)
            KL.record(r, "quota", "held", "weekly at 85%", "E1-T4")

            class N:
                def scan(self):
                    return [{"ticket": "E1-T2", "question": "which currency?"}]

            class G:
                def pending(self):
                    return [{"ticket": "E1-T3", "from": "afk/E1-T3", "into": "main"}]
            x = DG.build(r, None, N(), G())
            self.assertIn("which currency?", x["markdown"])
            self.assertIn("merge gate E1-T3", x["markdown"])
            self.assertIn("quota: held", x["markdown"])
            self.assertIn("1 merged" if x["merged"] else "0 merged", DG.headline(x))
            p = DG.write(r, x)
            self.assertTrue(p.exists())
        cfg = {"time": "08:30"}
        self.assertFalse(DG.due(cfg, "", datetime(2026, 10, 28, 8, 0)))
        self.assertTrue(DG.due(cfg, "", datetime(2026, 10, 28, 8, 31)))
        self.assertFalse(DG.due(cfg, "2026-10-28", datetime(2026, 10, 28, 9, 0)))
        self.assertFalse(DG.due({"time": ""}, "", datetime(2026, 10, 28, 9, 0)))


if __name__ == "__main__":
    unittest.main()
