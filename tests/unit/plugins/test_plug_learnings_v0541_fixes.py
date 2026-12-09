"""learnings (plugin) tests split out of test_v0541_fixes.py in v0.62.1 — dropped with the feature by `afk strip`."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentickit import brain as B, brainlive as BL, evidence as EV, reviews as RV, testguard as TG
from agentickit import learnstore as LST
from agentickit.models import Event, EventType

from _support import init_repo, git


class Learnings(unittest.TestCase):
    def _w(self, d):
        w = Path(d)
        (w / ".brain" / "wiki").mkdir(parents=True)
        (w / ".agentickit").mkdir(exist_ok=True); (w / ".agentickit" / "config.yaml").write_text("brain:\n  auto_accept: false\n", encoding="utf-8")   # v0.59: claims wait
        (w / ".brain" / "wiki" / "learnings.md").write_text("# Learnings\n\n- 2026-10-01 E1-T1: use pathlib for paths\n- 2026-10-02 E1-T2: run go vet before tests\n", encoding="utf-8")
        LST.propose(w, "E2-T1", ["cache the token per request"])
        return w

    def test_archive_delete_undo(self):
        with tempfile.TemporaryDirectory() as d:
            w = self._w(d)
            f = LST.filed(w)["items"]
            self.assertEqual([i["text"] for i in f], ["use pathlib for paths", "run go vet before tests"])
            r = LST.remove(w, [f[0]["id"]], "archive")
            self.assertEqual(r["removed"], 1)
            self.assertEqual([i["text"] for i in LST.filed(w)["items"]], ["run go vet before tests"])
            self.assertIn("use pathlib", (w / ".agentickit" / "learnings-archive.md").read_text(encoding="utf-8"))
            self.assertTrue(LST.undo(w)["ok"])
            self.assertEqual(len(LST.filed(w)["items"]), 2)
            self.assertFalse(LST.undo(w)["ok"])         # one step

    def test_all_and_proposed(self):
        with tempfile.TemporaryDirectory() as d:
            w = self._w(d)
            r = LST.remove(w, [], "delete", everything=True)
            self.assertEqual((r["removed"], r["proposed_removed"]), (2, 1))
            self.assertEqual(LST.filed(w)["items"], [])
            st = {i["text"]: i["state"] for i in LST.load_proposals(w)["items"]}
            self.assertEqual(st["cache the token per request"], "deleted")
            LST.propose(w, "E2-T2", ["cache the token per request"])   # not proposed again
            self.assertEqual({i["text"]: i["state"] for i in LST.load_proposals(w)["items"]}["cache the token per request"], "deleted")
            with self.assertRaises(ValueError):
                LST.remove(w, [], "burn")


if __name__ == "__main__":
    unittest.main()
