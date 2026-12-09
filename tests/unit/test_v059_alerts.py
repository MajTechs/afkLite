"""v0.59: alerts that clear themselves (card answers, gate settles, info after 24 h)."""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from agentickit import alerts as AL, brain as B


def _w(cfg: str = "") -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".brain" / "wiki").mkdir(parents=True)
    if cfg:
        (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


def _git(w: Path, *a):
    subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)


class Alerts(unittest.TestCase):
    def test_card_answer_and_gate_settle(self):
        w = _w()
        AL.add(w, "question", "E1-T1 needs you", "x", "E1-T1", "t1", "hook.permission", ref="perm-1")
        AL.add(w, "gate", "E1-T1: merge waiting", "y", "E1-T1", "t1", "handoff.requested")
        AL.add(w, "stuck", "E2-T1 is stuck", "z", "E2-T1", "t2", "run.stuck")
        self.assertEqual(AL.resolve(w, "answered: yes", ref="perm-1"), 1)
        self.assertEqual(AL.settle_event(w, "handoff.approved", {"ticket": "E1-T1", "by": "sam"}, "t1"), 1)
        self.assertEqual(AL.settle_event(w, "task.completed", {}, "t2"), 1)
        self.assertEqual(AL.open_alerts(w), [])
        res = AL.resolved_alerts(w)
        self.assertTrue(any(r["resolved"].startswith("approved by sam") for r in res))

    def test_info_clears_after_24h(self):
        w = _w()
        a = AL.add(w, "merged", "E1-T1 merged", "", "E1-T1")
        AL.add(w, "alert", "security", "", "")
        items = json.loads((w / AL.PATH).read_text(encoding="utf-8"))
        for x in items:
            x["last"] = x["at"] = time.time() - 25 * 3600
        (w / AL.PATH).write_text(json.dumps(items), encoding="utf-8")
        left = AL.open_alerts(w)
        self.assertEqual([x["kind"] for x in left], ["alert"])          # security alerts are not informational
        self.assertEqual(AL.resolved_alerts(w)[0]["resolved"], "cleared after 24 h")


if __name__ == "__main__":
    unittest.main()
