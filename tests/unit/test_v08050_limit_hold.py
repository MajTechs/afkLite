"""v0.80.50: a usage-limit hold showed as "post-merge verify red" (red, alarming, nothing to click). It is its own
state now — waiting for the usage limit, amber, the reset time, and a "resume now" that drops the hold."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import tempdir
from test_autocontinue_park import Fleet

from agentickit import stall

ROOT = Path(__file__).resolve().parents[2]


class State(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.f = Fleet(Path(self._tmp.name), ["A-1"], {"A-1": "m1"}, cap=3)

    def tearDown(self):
        self._tmp.cleanup()

    def test_limit_is_its_own_state_and_holds(self):
        f = self.f
        f.ac.limit_fn = lambda: "A-1 hit the usage limit — it resets at 15:30"
        c = f.ac.compute()
        self.assertEqual(c["state"], "waiting_limit")
        f.tick()
        self.assertEqual(f.started, [])                                   # nothing starts while it waits
        st = f.ac.status() if hasattr(f.ac, "status") else {}
        if st:
            self.assertIn("resets at 15:30", st["state_text"])
            self.assertNotIn("verify red", st["state_text"])
        f.ac.verify_red_fn = lambda: "verify red for A-0: FAIL"
        self.assertEqual(f.ac.compute()["state"], "verify_red")          # a real red verify still wins
        f.ac.verify_red_fn = lambda: ""
        f.ac.limit_fn = lambda: ""
        f.tick()
        self.assertEqual(f.started, ["A-1"])

    def test_stall_card_offers_resume_now(self):
        d = stall.diagnose(live_runs=0, left=3, ac={"state": "waiting_limit", "state_text": "waiting: X hit the usage limit — it resets at 15:30",
                                                      "settings": {"enabled": True}})
        self.assertIn("usage limit", json.dumps(d))
        self.assertIn("clear_limit", json.dumps(d))


def _repo() -> Path:
    w = Path(tempfile.mkdtemp()) / "proj"
    w.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)   # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
    (w / "BACKLOG.md").write_text("## E1 — x\n- E1-T1 | in_progress | P1 | a\n  module: m\n", encoding="utf-8")
    g("add", "."); g("commit", "-qm", "init")
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text("auto_continue:\n  enabled: true\n  lanes:\n    main: [E1-T1]\n", encoding="utf-8")
    return w


@unittest.skipIf(not shutil.which("git"), "needs git")
class Api(unittest.TestCase):
    def test_status_text_and_resume_now(self):
        from fastapi.testclient import TestClient
        from agentickit import daemon as D
        w = _repo()
        (w / ".agentickit" / "limit_state.json").write_text(json.dumps(
            {"paused": True, "task_id": "t1", "ticket": "E1-T1", "session_id": "s1", "reset_at": "11:59pm"}), encoding="utf-8")
        old = os.getcwd(); os.chdir(w)
        try:
            app = D.build_app()
        finally:
            os.chdir(old)
        with TestClient(app) as c:
            st = c.get("/api/auto-continue").json()
            self.assertEqual(st["state"], "waiting_limit")
            self.assertIn("E1-T1 hit the usage limit — it resets at 23:59", st["state_text"])
            r = c.post("/api/auto-continue/limit/clear", json={}).json()
            self.assertEqual((r["cleared"], r["ticket"]), (True, "E1-T1"))
            self.assertFalse((w / ".agentickit" / "limit_state.json").exists())
            self.assertNotEqual(c.get("/api/auto-continue").json()["state"], "waiting_limit")
            self.assertFalse(c.post("/api/auto-continue/limit/clear", json={}).json()["cleared"])


class Page(unittest.TestCase):
    def test_wiring(self):
        idx = (ROOT / "src/agentickit/dashboard/index.html").read_text(encoding="utf-8")
        for want in ("waiting_limit: 'var(--c-amber)'", "acClearLimit", "/api/auto-continue/limit/clear", "k === 'clear_limit'"):
            self.assertIn(want, idx)


if __name__ == "__main__":
    unittest.main()
