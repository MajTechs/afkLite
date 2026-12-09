"""v0.80.13: one open budget notice per plan window, alert memory kept over a restart, and the manager's brief gives
the ledger line the merge reads."""
from __future__ import annotations

import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agentickit import alerts, plan


class BudgetAlerts(unittest.TestCase):
    def test_a_newer_reading_replaces_the_older_one(self):
        w = Path(tempfile.mkdtemp())
        alerts.add(w, "budget", "AgenticKit budget", "Fable 7 d window at 60%", task_id="plan")
        alerts.add(w, "budget", "AgenticKit budget", "5 h window at 60%", task_id="plan")
        alerts.add(w, "budget", "AgenticKit budget", "Fable 7 d window at 83%", task_id="plan")
        alerts.add(w, "budget", "AgenticKit budget", "Fable 7 d window at 95% — queue paused until it resets", task_id="plan")
        bodies = sorted(a["body"] for a in alerts.open_alerts(w))
        self.assertEqual(bodies, ["5 h window at 60%", "Fable 7 d window at 95% — queue paused until it resets"])
        self.assertEqual(len(alerts.open_alerts(w)), 2)

    def test_alert_memory_survives_a_restart_until_the_reset(self):
        w = Path(tempfile.mkdtemp())
        later = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        gone = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        plan.save_alerted(w, {"five_hour": "amber", "seven_day": "red"},
                          [{"key": "five_hour", "resets_at": later}, {"key": "seven_day", "resets_at": gone}])
        self.assertEqual(plan.load_alerted(w), {"five_hour": "amber"})      # the reset window may alert again
        self.assertEqual(plan.load_alerted(Path(tempfile.mkdtemp())), {})


class ManagerBrief(unittest.TestCase):
    def test_the_brief_gives_the_ledger_line(self):
        from agentickit.native import build_manager_prompt
        p = build_manager_prompt(None)
        for line in ("- review | PASS | <commit> | note", "- security | PASS | <commit> | note"):
            self.assertIn(line, p)


if __name__ == "__main__":
    unittest.main()
