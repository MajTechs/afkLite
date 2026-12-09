"""v0.56.2: needs-you dismiss all (notices only, or everything), and the brain caches."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit import brain as B, needs_human as NH
from agentickit.events import EventLog


class DismissAll(unittest.TestCase):
    def test_scopes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d)
            p = w / ".brain" / "runs" / "E1-T1.md"; p.parent.mkdir(parents=True)
            p.write_text("2026-10-20 run 1 | NEEDS HUMAN: [DECISION] Which db? | OPTIONS: pg | sqlite\n"
                         "2026-10-20 run 1 | NEEDS HUMAN: [INFO] disk is nearly full\n", encoding="utf-8")
            nh = NH.NeedsHuman(EventLog(w / "e.db"), w)
            led = lambda: [c for c in nh.scan() if c["source"] == "ledger"]
            self.assertEqual(len(led()), 2)
            self.assertEqual(nh.dismiss_all("info")["dismissed"], 1)
            self.assertEqual([c["kind"] for c in led()], ["decision"])
            self.assertEqual(nh.dismiss_all("all")["dismissed"], 1)
            self.assertEqual(led(), [])
            with self.assertRaises(ValueError):
                nh.dismiss_all("some")


class Caches(unittest.TestCase):
    """v0.56.4: the brain access scan is reused until a new event lands; brain.status is cached briefly."""
    def test_access_cache(self):
        from agentickit import brainlive as BL
        from agentickit.models import Event, EventType
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d); (w / ".brain").mkdir()
            log = EventLog(w / "e.db")
            log.append(Event(task_id="t1", agent="kit", type=EventType.brain_write, data={"path": "wiki/a.md"}))
            a = BL.access(w, log)
            self.assertEqual(len(a), 1)
            a[0]["path"] = "mutated"   # callers get copies
            self.assertEqual(BL.access(w, log)[0]["path"], "wiki/a.md")
            log.append(Event(task_id="t1", agent="kit", type=EventType.brain_write, data={"path": "wiki/b.md"}))
            self.assertEqual(len(BL.access(w, log)), 2)

    def test_status_cache(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            s1 = B.status(w); s2 = B.status(w)
            self.assertEqual(s1, s2)
            self.assertIn("vault", B.status(w, fresh=True))
