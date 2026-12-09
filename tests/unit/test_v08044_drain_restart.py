"""v0.80.44 (issue #1 item 14): a restart that cuts nothing off (`afk down --drain`), and a cut-off run that is just
picked up again when you chose `auto_continue.after_restart: resume`."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import tempdir
from test_autocontinue_park import Fleet

from agentickit.config_file import auto_continue_settings
from agentickit.models import TaskStatus


class AfterRestart(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.f = Fleet(Path(self._tmp.name), ["A-1", "B-1"], {"A-1": "m1", "B-1": "m2"}, cap=3)

    def tearDown(self):
        self._tmp.cleanup()

    def _cards(self):
        return [e for e in self.f.log.events if str(getattr(e.type, "value", e.type)) == "hook.permission"
                and str((e.data or {}).get("id", "")).startswith("restart-")]

    def test_resume_goes_on_without_a_card(self):
        f = self.f
        f.cfg["lanes"]["main"] = ["A-1"]
        f.cfg["after_restart"] = "resume"
        f.tick()
        t = f.end("A-1", status=TaskStatus.cancelled, board="todo")
        t.artifacts["interrupted"] = {"reason": "daemon restarted while the run was live"}
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(self._cards(), [])
        self.assertEqual(f.started, ["A-1", "A-1"])            # picked up again on the same tick

    def test_default_still_asks(self):
        self.f.ac._requeued("A-1", "t-a", {})
        self.assertTrue(self.f.ac.state["stopped"])
        self.assertEqual(len(self._cards()), 1)

    def test_setting(self):
        def got(yaml):
            d = Path(tempfile.mkdtemp())
            (d / ".agentickit").mkdir()
            (d / ".agentickit" / "config.yaml").write_text(yaml, encoding="utf-8")
            return auto_continue_settings(d)["after_restart"]
        self.assertEqual(got(""), "ask")
        self.assertEqual(got("auto_continue:\n  after_restart: RESUME\n"), "resume")
        self.assertEqual(got("auto_continue:\n  after_restart: x\n"), "ask")


def _repo() -> Path:
    w = Path(tempfile.mkdtemp()) / "proj"
    w.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)   # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
    (w / "BACKLOG.md").write_text("## E1 — x\n- E1-T1 | todo | P1 | a\n  module: m\n", encoding="utf-8")
    g("add", "."); g("commit", "-qm", "init")
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text("", encoding="utf-8")
    return w


class Drain(unittest.TestCase):
    def _app(self, w):
        from agentickit import daemon as D
        old = os.getcwd(); os.chdir(w)
        try:
            return D.build_app()
        finally:
            os.chdir(old)

    def test_drain_pauses_and_the_next_start_resumes(self):
        from fastapi.testclient import TestClient
        from agentickit.config_file import load_config
        w = _repo()
        with TestClient(self._app(w)) as c:
            r = c.post("/api/drain", json={})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["live_runs"], 0)
        q = load_config(w).get("queue") or {}
        self.assertTrue(q.get("paused"))
        self.assertEqual(q.get("paused_by"), "drain")
        self.assertTrue((w / ".agentickit" / "drain.json").exists())
        with TestClient(self._app(w)):
            pass
        q = load_config(w).get("queue") or {}
        self.assertFalse(q.get("paused"))
        self.assertFalse((w / ".agentickit" / "drain.json").exists())

    def test_your_own_pause_survives_a_drained_restart(self):
        from fastapi.testclient import TestClient
        from agentickit.config_file import load_config
        w = _repo()
        (w / ".agentickit" / "config.yaml").write_text("queue:\n  paused: true\n", encoding="utf-8")
        with TestClient(self._app(w)) as c:
            c.post("/api/drain", json={})
        with TestClient(self._app(w)):
            pass
        self.assertTrue((load_config(w).get("queue") or {}).get("paused"))   # you paused it: it stays paused

    def test_cli_has_drain(self):
        from click.testing import CliRunner
        from agentickit.cli import main
        out = CliRunner().invoke(main, ["down", "--help"]).output
        self.assertIn("--drain", out)
        self.assertIn("--drain-minutes", out)


if __name__ == "__main__":
    unittest.main()
