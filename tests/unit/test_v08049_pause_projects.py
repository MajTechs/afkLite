"""v0.80.49: "pause now" stops the live runs too (each continues first on resume — a Claude session resumes where it
stopped), the pause buttons say what's still running, the Projects page stops (drain / now) and starts projects, and
the footer shows the kit's version and its update."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import tempdir
from test_autocontinue_park import Fleet

from agentickit import coord, pausenow as PN
from agentickit.models import Task, TaskStatus

ROOT = Path(__file__).resolve().parents[2]


class Records(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        self.cfgdir = Path(tempfile.mkdtemp())
        self._old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.cfgdir)

    def tearDown(self):
        if self._old is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = self._old

    def _session(self, sid):
        p = self.cfgdir / "projects" / "F--work-x" / f"{sid}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n", encoding="utf-8")

    def test_resume_only_the_same_session_in_the_same_worktree(self):
        wt = self.w / "wt"; wt.mkdir()
        self._session("s1")
        PN.record(self.w, "E1-T1", {"session_id": "s1", "cwd": str(wt), "kind": "session"})
        self.assertEqual(PN.tickets(self.w), ["E1-T1"])
        sid, prompt = PN.resume_args(self.w, "E1-T1", str(wt), pipeline=False)
        self.assertEqual(sid, "s1")
        self.assertIn("paused this run", prompt)
        self.assertEqual(PN.tickets(self.w), [])                                  # taken
        PN.record(self.w, "E1-T2", {"session_id": "s1", "cwd": str(self.w / "other"), "kind": "session"})
        self.assertIsNone(PN.resume_args(self.w, "E1-T2", str(wt), pipeline=False))   # another worktree: fresh
        PN.record(self.w, "E1-T3", {"session_id": "gone", "cwd": str(wt), "kind": "session"})
        self.assertIsNone(PN.resume_args(self.w, "E1-T3", str(wt), pipeline=False))   # transcript gone: fresh
        PN.record(self.w, "E1-T4", {"session_id": "s1", "cwd": str(wt), "kind": "pipeline"})
        self.assertIsNone(PN.resume_args(self.w, "E1-T4", str(wt), pipeline=True))    # pipeline: stage redone
        self.assertEqual(PN.tickets(self.w), [])

    def test_runner_marks_a_paused_now_run_interrupted(self):
        from agentickit.native import NativeRunner
        r = NativeRunner.__new__(NativeRunner)
        r._pause_now = {"t1": {"kind": "session", "session_id": "s1"}}
        t = Task(title="E1-T1: x", initial_agent="manager", initial_prompt="p")
        t.id = "t1"; t.artifacts = {}
        r._mark_paused_now(t)
        self.assertTrue(t.artifacts["interrupted"]["paused_now"])
        self.assertEqual(r._pause_now, {})
        n = (ROOT / "src/agentickit/native.py").read_text(encoding="utf-8")
        self.assertIn('["--resume", _resume[0]]', n)
        self.assertEqual(n.count("self._mark_paused_now(task)"), 2)               # both cancel paths


class AutoContinuePause(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.f = Fleet(Path(self._tmp.name), ["A-1", "B-1"], {"A-1": "m1", "B-1": "m2"}, cap=3)

    def tearDown(self):
        self._tmp.cleanup()

    def _cards(self):
        return [e for e in self.f.log.events if str(getattr(e.type, "value", e.type)) == "hook.permission"]

    def test_paused_now_run_is_not_a_cancel_or_a_restart(self):
        f = self.f
        f.cfg["lanes"]["main"] = ["A-1"]
        f.tick()
        t = f.end("A-1", status=TaskStatus.cancelled, board="todo")
        t.artifacts["interrupted"] = {"reason": "paused now by you", "paused_now": True}
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(self._cards(), [])

    def test_paused_tickets_go_first(self):
        f = self.f
        PN.record(f.root, "B-1", {"kind": "session"})
        occ, nxt, _sk, _st = f.ac.plan(f.cfg)
        self.assertEqual(nxt["main"]["id"], "B-1")

    def test_stop_now_from_a_page_resumes_cut_off_runs(self):
        f = self.f
        f.cfg["lanes"]["main"] = ["A-1"]
        f.ac.resume_cut_off = True
        f.tick()
        t = f.end("A-1", status=TaskStatus.cancelled, board="todo")
        t.artifacts["interrupted"] = {"reason": "daemon restarted while the run was live"}
        f.tick()
        self.assertFalse(f.ac.state["stopped"])
        self.assertEqual(f.started, ["A-1", "A-1"])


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


@unittest.skipIf(not shutil.which("git"), "needs git")
class Api(unittest.TestCase):
    def _app(self, w):
        from agentickit import daemon as D
        old = os.getcwd(); os.chdir(w)
        try:
            return D.build_app()
        finally:
            os.chdir(old)

    def test_pause_now_detail_and_stop(self):
        from fastapi.testclient import TestClient
        from agentickit import daemon as D
        calls = []
        real = D._self_stop
        D._self_stop = lambda delay=0.6: calls.append(delay)
        try:
            w = _repo()
            with TestClient(self._app(w)) as c:
                d = c.get("/api/queue/detail").json()
                self.assertEqual((d["paused"], d["running"], d["stopped"]), (False, [], []))
                r = c.post("/api/queue/pause-now", json={}).json()
                self.assertEqual((r["paused"], r["stopped"]), (True, []))
                d = c.get("/api/queue/detail").json()
                self.assertTrue(d["paused"])
                self.assertGreater(d["at"], 0)
                self.assertEqual(c.post("/api/daemon/stop", json={"mode": "x"}).status_code, 400)
                r = c.post("/api/daemon/stop", json={"mode": "now"}).json()
                self.assertEqual(r["mode"], "now")
                self.assertTrue((w / ".agentickit" / "stopnow.json").exists())
                self.assertEqual(calls, [0.6])
                c.post("/api/queue/resume", json={})
            with TestClient(self._app(w)):
                pass
            self.assertFalse((w / ".agentickit" / "stopnow.json").exists())   # next start: cut-off runs resume
        finally:
            D._self_stop = real


class Projects(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("AGENTICKIT_HOME")
        os.environ["AGENTICKIT_HOME"] = tempfile.mkdtemp()

    def tearDown(self):
        if self._old is None:
            os.environ.pop("AGENTICKIT_HOME", None)
        else:
            os.environ["AGENTICKIT_HOME"] = self._old

    def _put(self, pid, e):
        ps = coord._read("projects.json", {}); ps[pid] = e; coord._write("projects.json", ps)

    def test_start_spawns_afk_up_in_the_background(self):
        w = Path(tempfile.mkdtemp()) / "shop"; (w / ".agentickit").mkdir(parents=True)
        self._put("p1", {"name": "shop", "workdir": str(w), "port": 7999, "at": 0, "pid": 0})
        seen = {}

        class P:
            pid = 4242

        real = subprocess.Popen
        subprocess.Popen = lambda args, **kw: seen.update(args=args, kw=kw) or P()
        try:
            r = coord.start("p1")
        finally:
            subprocess.Popen = real
        self.assertEqual(r["pid"], 4242)
        self.assertEqual(seen["args"][-4:], ["agentickit", "up", "--port", "7999"])
        self.assertEqual(seen["kw"]["cwd"], str(w))
        self.assertTrue((w / ".agentickit" / "daemon.log").exists())
        if os.name != "nt":
            self.assertTrue(seen["kw"]["start_new_session"])

    def test_start_and_stop_refuse_what_they_cant_do(self):
        self._put("gone", {"name": "gone", "workdir": "/nope/gone", "port": 7998, "at": 0})
        with self.assertRaises(RuntimeError):
            coord.start("gone")
        with self.assertRaises(RuntimeError):
            coord.stop("gone", "drain")                     # nothing answers on its port
        with self.assertRaises(KeyError):
            coord.start("unknown")


class Pages(unittest.TestCase):
    def test_ui_wiring(self):
        idx = (ROOT / "src/agentickit/dashboard/index.html").read_text(encoding="utf-8")
        for want in ('id="btn-pause-now"', "/api/queue/pause-now", "/api/queue/detail", "qPopShow", 'id="btn-ver"', "kuFootClick"):
            self.assertIn(want, idx)
        pnl = (ROOT / "src/agentickit/plugins/coordinator/panel.html").read_text(encoding="utf-8")
        for want in ("data-stop", "data-start", "prjStopDialog", "drain, then stop", "stop now", "this page goes offline"):
            self.assertIn(want, pnl)


if __name__ == "__main__":
    unittest.main()
