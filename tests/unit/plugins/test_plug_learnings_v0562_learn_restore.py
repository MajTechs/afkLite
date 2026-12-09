"""learnings (plugin) tests split out of test_v0562_learn_restore.py in v0.62.1 — dropped with the feature by `afk strip`."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import brain as B, needs_human as NH
from agentickit import learnstore as LST
from agentickit.events import EventLog


class Restore(unittest.TestCase):
    def _w(self, d):
        w = Path(d)
        (w / ".brain" / "wiki").mkdir(parents=True)
        (w / ".agentickit").mkdir(exist_ok=True); (w / ".agentickit" / "config.yaml").write_text("brain:\n  auto_accept: false\n", encoding="utf-8")   # v0.59: claims wait
        (w / ".brain" / "wiki" / "learnings.md").write_text("# Learnings\n\n- 2026-10-01 E1-T1: use pathlib for paths\n- 2026-10-02 E1-T2: run go vet before tests\n", encoding="utf-8")
        LST.propose(w, "E2-T1", ["cache the token per request"])
        return w

    def test_restore_one_and_all(self):
        with tempfile.TemporaryDirectory() as d:
            w = self._w(d)
            f = LST.filed(w)["items"]
            LST.remove(w, [f[0]["id"]], "archive")
            a = LST.archived(w)["items"]
            self.assertEqual([x["text"] for x in a], ["use pathlib for paths"])
            self.assertEqual(LST.restore(w, [a[0]["id"]])["restored"], 1)
            self.assertIn("use pathlib for paths", [i["text"] for i in LST.filed(w)["items"]])
            self.assertEqual(LST.archived(w)["items"], [])
            LST.remove(w, [], "archive", everything=True)
            self.assertEqual(LST.filed(w)["items"], [])
            self.assertEqual(LST.restore(w, [], everything=True)["restored"], 3)
            self.assertEqual(len(LST.filed(w)["items"]), 2)
            st = {i["text"]: i["state"] for i in LST.load_proposals(w)["items"]}
            self.assertEqual(st["cache the token per request"], "proposed")
            self.assertTrue(LST.undo(w)["ok"])
            self.assertEqual(LST.filed(w)["items"], [])

    def test_restore_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(LST.restore(self._w(d), ["nope"])["restored"], 0)


