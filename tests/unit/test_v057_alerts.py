"""v0.57: the alerts inbox — add, fold, dismiss, notify wording."""
from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from pathlib import Path


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


class AlertsInbox(unittest.TestCase):
    """v0.57.1: every alert stays until dismissed; repeats within 60 s fold into one with a count."""
    def test_add_fold_dismiss(self):
        from agentickit import alerts as AL
        with _td() as d:
            w = Path(d)
            a = AL.add(w, "stuck", "E1 is stuck", "no progress", "E1")
            b = AL.add(w, "stuck", "E1 is stuck", "still no progress", "E1")
            self.assertEqual((a["id"], b["count"]), (b["id"], 2))
            AL.add(w, "gate", "E2: merge waiting", "", "E2")
            self.assertEqual([x["kind"] for x in AL.open_alerts(w)], ["gate", "stuck"])   # newest first
            self.assertEqual(AL.dismiss(w, [a["id"]]), 1)
            self.assertEqual(len(AL.open_alerts(w)), 1)
            self.assertEqual(AL.dismiss(w, everything=True), 1)
            self.assertEqual(AL.open_alerts(w), [])

    def test_from_event_uses_the_notify_wording(self):
        from agentickit import alerts as AL
        with _td() as d:
            w = Path(d)
            self.assertIsNone(AL.from_event(w, "agent.thought", {}))
            a = AL.from_event(w, "run.stuck", {"ticket": "E3-T1", "reason": "loop"})
            self.assertEqual((a["kind"], a["ticket"]), ("stuck", "E3-T1"))


class EventArchive(unittest.TestCase):
    def test_prune_archives_audit_events(self):
        from agentickit.events import EventLog
        from agentickit.models import Event, EventType
        with _td() as d:
            w = Path(d)
            log = EventLog(w / "e.db")
            for i in range(30):
                log.append(Event(task_id="t", agent="coder", type=EventType.agent_turn, data={"model": "opus", "in": i}))
                log.append(Event(task_id="t", agent="coder", type=EventType.agent_thought, data={"t": i}))
            r = log.prune(10, 500, archive_dir=w / "arch")
            self.assertGreater(r["events"], 0)
            rows = [json.loads(l) for f in (w / "arch").glob("*.gz") for l in gzip.open(f, "rt", encoding="utf-8").read().splitlines()]
            self.assertTrue(rows and all(x["type"] == "agent.turn" for x in rows))
            self.assertEqual(r["archived"], len(rows))
            log.close()

