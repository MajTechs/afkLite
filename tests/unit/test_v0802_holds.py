"""v0.80.2 (audit R3): a hold is a wait, not a failure — the queue keeps going and the ticket comes back by itself."""
from __future__ import annotations

import inspect
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_autocontinue_park import Fleet
from _support import board_status, tempdir

from agentickit import cliagents as CA
from agentickit import holds, pool
from agentickit.autocontinue import StartRefused
from agentickit.models import TaskStatus
from agentickit.providers import RouteHold


def _repo(cfg="", backlog="## E1 — x\n- E1-T1 | todo | P1 | a\n  module: m\n- E1-T2 | todo | P1 | b\n  module: n\n") -> Path:
    w = Path(tempfile.mkdtemp()) / "proj"
    w.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)   # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
    (w / "BACKLOG.md").write_text(backlog, encoding="utf-8")
    g("add", "."); g("commit", "-qm", "init")
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class HoldKinds(unittest.TestCase):
    def test_route_hold_carries_what_it_waits_for(self):
        e = RouteHold("no folder", kind="pool")
        self.assertEqual((str(e), e.kind, e.tool), ("no folder", "pool", ""))
        self.assertEqual(RouteHold("x").kind, "rule")          # old call sites: waits for you
        self.assertEqual(holds.AUTO, ("pool", "limit", "tool_off", "trust"))

    def test_every_hold_in_the_runner_names_its_kind(self):
        from agentickit import native
        src = inspect.getsource(native)
        for kind in ("pool", "limit", "tool_off", "trust", "firewall", "no_claude"):
            self.assertIn(f'kind="{kind}"', src, kind)
        self.assertNotIn('"held by routing:', src)             # the old "failed" path is gone
        self.assertIn("self._hold(task, ticket_id, e)", src)


class RunnerHold(unittest.TestCase):
    def _runner(self, w):
        from agentickit.events import EventLog
        from agentickit.native import FleetState, NativeRunner
        log = EventLog(w.parent / "e.db")
        return NativeRunner(log, w, FleetState()), log

    def _task(self):
        from agentickit.models import Task
        t = Task(title="E1-T1: a", initial_agent="manager", initial_prompt="p", module="m")
        t.status = TaskStatus.running
        return t

    def _types(self, log, tid):
        evs = log.list_events(tid) if hasattr(log, "list_events") else log.events_for(tid)
        return [e.type.value if hasattr(e.type, "value") else str(e.type) for e in evs]

    def test_a_wait_goes_back_to_todo_with_the_reason(self):
        w = _repo(); r, log = self._runner(w); t = self._task()
        r._hold(t, "E1-T1", RouteHold("no reused worktree is free (pool-1: E1-T9 is running)", kind="pool"))
        self.assertEqual(t.status, TaskStatus.cancelled)
        self.assertEqual(t.artifacts["waiting"]["kind"], "pool"); self.assertTrue(t.artifacts["waiting"]["auto"])
        self.assertEqual(t.artifacts["result"]["outcome"], "waiting")
        self.assertEqual(board_status(w, "E1-T1"), "todo")
        h = holds.get(w, "E1-T1"); self.assertEqual((h["kind"], h["auto"]), ("pool", True)); self.assertIn("pool-1", h["reason"])
        types = self._types(log, t.id)
        self.assertIn("auto_continue.waiting", types); self.assertIn("task.cancelled", types)
        self.assertNotIn("task.failed", types)                 # no "failed" alert, no failure counted

    def test_a_hold_for_you_is_blocked_with_a_note(self):
        w = _repo(); r, log = self._runner(w); t = self._task()
        r._hold(t, "E1-T1", RouteHold("coder on cursor was stopped by the firewall: rm -rf /", kind="firewall", tool="cursor"))
        self.assertEqual(board_status(w, "E1-T1"), "blocked")
        self.assertFalse(holds.get(w, "E1-T1")["auto"])
        led = (w / ".brain" / "runs" / "E1-T1.md").read_text(encoding="utf-8")
        self.assertIn("NEEDS HUMAN", led); self.assertIn("firewall", led)
        self.assertNotIn("task.failed", self._types(log, t.id))

    def test_pool_full_is_raised_before_any_work(self):
        from agentickit import native
        src = inspect.getsource(native.NativeRunner._run)
        i = src.index('raise _RouteHold(str(_pb), kind="pool")')
        for later in ("self._prep_worktree", "_seal_task_json", "status_back_async", "self.fleet.start("):
            self.assertLess(i, src.index(later), later)
        self.assertIn("except _RouteHold as e:", inspect.getsource(native.NativeRunner.run))


class Due(unittest.TestCase):
    def test_no_hold_and_manual_holds_are_due(self):
        w = _repo()
        self.assertEqual(holds.due(w, "E1-T1"), (True, ""))
        holds.note(w, "E1-T1", {"kind": "firewall", "reason": "stopped", "auto": False})
        self.assertEqual(holds.due(w, "E1-T1"), (True, ""))    # the board row (blocked) decides

    def test_limit_clears_at_its_reset(self):
        w = _repo()
        CA.set_limited(w, "cursor", "usage limit", hours=1)
        holds.note(w, "E1-T1", {"kind": "limit", "tool": "cursor", "reason": "cursor at its limit"})
        t0 = holds.get(w, "E1-T1")["at"]
        self.assertFalse(holds.due(w, "E1-T1", now=t0 + 10)[0])          # too soon to look again
        ok, why = holds.due(w, "E1-T1", now=t0 + 120)
        self.assertFalse(ok); self.assertTrue(why.startswith("waits: "))
        CA.clear_limited(w, "cursor")
        self.assertEqual(holds.due(w, "E1-T1", now=t0 + 120), (True, ""))

    def test_tool_off_and_trust(self):
        w = _repo("cli_agents:\n  enabled: true\n  disabled: [cursor]\n")
        holds.note(w, "E1-T1", {"kind": "tool_off", "tool": "cursor", "reason": "off"})
        t0 = holds.get(w, "E1-T1")["at"] + 120
        self.assertFalse(holds.due(w, "E1-T1", now=t0)[0])
        (w / ".agentickit" / "config.yaml").write_text("cli_agents:\n  enabled: true\n", encoding="utf-8")
        self.assertTrue(holds.due(w, "E1-T1", now=t0)[0])
        holds.note(w, "E1-T2", {"kind": "trust", "tool": "cursor", "reason": "asks to trust"})
        self.assertFalse(holds.due(w, "E1-T2", now=time.time() + 4000)[0])
        (w / ".agentickit" / "config.yaml").write_text("cli_agents:\n  enabled: true\n  trusted: [cursor]\n", encoding="utf-8")
        self.assertTrue(holds.due(w, "E1-T2", now=time.time() + 4000)[0])

    def test_a_hold_that_keeps_coming_back_backs_off(self):
        w = _repo()
        for _ in range(4):
            holds.note(w, "E1-T1", {"kind": "pool", "reason": "full"})
        h = holds.get(w, "E1-T1"); self.assertEqual(h["tries"], 4)
        self.assertFalse(holds.due(w, "E1-T1", now=h["at"] + 400)[0])     # 4th try: 8 min gap
        self.assertTrue(holds.due(w, "E1-T1", now=h["at"] + 500)[0])      # fresh mode: nothing to wait for
        holds.clear(w, "E1-T1"); self.assertIsNone(holds.get(w, "E1-T1"))


class Preflight(unittest.TestCase):
    def test_pool(self):
        w = _repo("worktree:\n  mode: reused\n  pool_size: 1\n")
        self.assertIsNone(holds.preflight(w, "E1-T1"))
        self.assertEqual(pool.can_take(w, "E1-T1"), (True, ""))
        pool.acquire(w, "E1-T1", "main")
        h = holds.preflight(w, "E1-T2")
        self.assertEqual((h["kind"], h["auto"]), ("pool", True)); self.assertIn("E1-T1 is running", h["reason"])
        self.assertFalse(pool.can_take(w, "E1-T2")[0])
        st = pool.load(w)
        pool.run_ended(w, "E1-T1")
        self.assertEqual(pool.load(w), st)                               # can_take changes nothing
        self.assertIsNone(holds.preflight(w, "E1-T2"))                   # no work left behind: free

    def test_tools(self):
        base = "cli_agents:\n  enabled: true\n  roles:\n    coder: {tool: cursor}\n"
        w = _repo(base)
        self.assertIsNone(holds.preflight(w, "E1-T1"))
        CA.set_limited(w, "cursor", "usage limit reached", hours=1)
        h = holds.preflight(w, "E1-T1")
        self.assertEqual((h["kind"], h["tool"], h["auto"]), ("limit", "cursor", True))
        CA.clear_limited(w, "cursor")
        from agentickit import ext, features as _F
        if "sovereign" in _F.BY_ID:   # v0.84.1 the share build has no sovereign routing
            w2 = _repo(base + "sovereign:\n  mode: project\n"); ext.reset()
            h = holds.preflight(w2, "E1-T1")
            self.assertEqual((h["kind"], h["auto"]), ("rule", False)); self.assertIn("sovereign", h["reason"])
        w3 = _repo("cli_agents:\n  enabled: true\n  disabled: [cursor]\n")
        self.assertEqual(holds.preflight(w3, "E1-T1", "cli:cursor")["kind"], "tool_off")
        self.assertIsNone(holds.preflight(_repo(), "E1-T1"))             # tools off: nothing to check

    def test_daemon_refuses_before_a_task_exists(self):
        from fastapi.testclient import TestClient
        from agentickit import daemon as D
        w = _repo("worktree:\n  mode: reused\n  pool_size: 1\n")
        pool.acquire(w, "E1-T9", "main")
        old = os.getcwd(); os.chdir(w)
        try:
            app = D.build_app()
        finally:
            os.chdir(old)
        with TestClient(app) as c:
            r = c.post("/api/tasks", json={"title": "E1-T1: a", "prompt": "Work ONLY ticket E1-T1"})
            self.assertEqual(r.status_code, 423, r.text)
            self.assertTrue(r.json()["detail"].startswith("waits: no reused worktree is free"))
            tl = c.get("/api/tasks").json(); tl = tl if isinstance(tl, list) else tl.get("tasks", [])
            self.assertEqual([t for t in tl if "E1-T1" in t.get("title", "")], [])
            self.assertEqual(board_status(w, "E1-T1"), "todo")
            bl = c.get("/api/backlog").json(); bl = bl if isinstance(bl, list) else bl.get("tickets", [])
            row = next(t for t in bl if t["id"] == "E1-T1")
            self.assertEqual((row["waiting"]["kind"], row["waiting"]["auto"]), ("pool", True))
        pool.run_ended(w, "E1-T9")


class QueueKeepsGoing(unittest.TestCase):
    def _fleet(self, d, cap=2):
        return Fleet(Path(d), ["A-1", "A-2", "A-3"], {"A-1": "m1", "A-2": "m2", "A-3": "m3"}, cap=cap)

    def test_a_refused_start_waits_and_the_next_ticket_starts(self):
        with tempdir() as d:
            f = self._fleet(d)
            real = f.ac.start_fn

            def start(title, prompt, module):
                if title.startswith("A-1:"):
                    holds.note(f.root, "A-1", {"kind": "limit", "tool": "cursor", "reason": "cursor at its plan limit"})
                    e = StartRefused(423, "waits: cursor at its plan limit"); e.wait = {"kind": "limit", "reason": "cursor at its plan limit", "auto": True}
                    raise e
                return real(title, prompt, module)
            f.ac.start_fn = start
            CA.set_limited(f.root, "cursor", "usage limit", hours=1)
            f.tick(); f.tick()
            self.assertEqual(f.started, ["A-2"])                         # A-1 waits, the lane moved on
            self.assertFalse(f.ac.state["stopped"]); self.assertEqual(f.ac.state["failure_streak"], [])
            self.assertEqual(board_status(f.root, "A-1"), "todo")
            ok, why, _ = f.ac._eligible("A-1", f.cfg, f.ac.backlog_fn(), {"main": [], "small": []}, {})
            self.assertFalse(ok); self.assertTrue(why.startswith("waits: "))

    def test_holds_in_a_row_never_stop_the_queue(self):
        with tempdir() as d:
            f = self._fleet(d, cap=2)
            for tk in ("A-1", "A-2", "A-3"):
                f.tick()
                t = f.task_of(tk)
                t.status = TaskStatus.cancelled
                t.artifacts["waiting"] = {"kind": "pool", "reason": "no reused worktree is free", "auto": True}
                holds.note(f.root, tk, t.artifacts["waiting"])
                from agentickit.native import _sync_backlog_status
                _sync_backlog_status(f.root, tk, "todo")
            f.tick()
            self.assertEqual(f.started, ["A-1", "A-2", "A-3"])
            self.assertFalse(f.ac.state["stopped"], f.ac.state["stopped_reason"])
            self.assertEqual(f.ac.state["failure_streak"], [])
            self.assertEqual(sorted(n.get("ticket") for n in f.ac._feed if n.get("kind") == "waiting"), ["A-1", "A-2", "A-3"])

    def test_it_comes_back_when_the_cause_is_gone(self):
        with tempdir() as d:
            f = Fleet(Path(d), ["A-1"], {"A-1": "m1"})
            CA.set_limited(f.root, "cursor", "usage limit", hours=1)
            holds.note(f.root, "A-1", {"kind": "limit", "tool": "cursor", "reason": "cursor at its plan limit"})
            f.tick()
            self.assertEqual(f.started, [])
            CA.clear_limited(f.root, "cursor")
            with mock.patch.object(holds, "RETRY_GAP_S", 0):
                f.tick()
            self.assertEqual(f.started, ["A-1"])


class Limits(unittest.TestCase):
    def test_only_real_limit_messages(self):
        for t in ("You have hit your usage limit. Try again in 23 minutes.", "HTTP 429 Too Many Requests", "Error: rate limit exceeded",
                  "quota exceeded for model gpt-5", "RESOURCE_EXHAUSTED: Quota", "status: 429", "You've hit your limit", "out of credits"):
            self.assertTrue(CA.looks_limited(t), t)
        for t in ("fixed 1429 tests", "add a quota field to the form", "upgrade to the latest version: npm i -g", "please try again later",
                  "implemented the rate limiter middleware", "port 4290 in use", ""):
            self.assertFalse(CA.looks_limited(t), t)

    def test_reset_time_from_the_message(self):
        self.assertAlmostEqual(CA.limit_hours("Try again in 23 minutes."), 23 / 60 + 1 / 60, places=3)
        self.assertAlmostEqual(CA.limit_hours("limit resets in 3 hours"), 3 + 1 / 60, places=3)
        self.assertEqual(CA.limit_hours("usage limit reached"), CA.LIMIT_HOURS)

    def test_kept_per_user_not_per_project(self):
        f = Path(tempfile.mkdtemp()) / "limits.json"
        with mock.patch.dict(os.environ, {"AGENTICKIT_LIMITS_FILE": str(f)}):
            a, b = _repo(), _repo()
            CA.set_limited(a, "cursor", "usage limit reached. try again in 30 minutes")
            self.assertIsNotNone(CA.limited(b, "cursor"))                 # another project sees it
            self.assertLess(CA.limited(b, "cursor")["until"] - time.time(), 35 * 60)
            CA.clear_limited(b, "cursor"); self.assertIsNone(CA.limited(a, "cursor"))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENTICKIT_LIMITS_FILE", None)
            w = _repo()
            self.assertEqual(CA._limits_path(w), w / ".agentickit" / "cli-limits.json")   # under pytest: never the PC's own file

    def test_the_agents_answer_is_not_scanned(self):
        from agentickit import native
        self.assertNotIn('"\\n".join(texts)[-1500:] if (rc or _tr.error) else ""', inspect.getsource(native))
        self.assertIn("blob = \" \".join([tr.error, err[-1500:]])", inspect.getsource(CA))


class PlanWindow(unittest.TestCase):
    def test_a_claude_free_project_is_not_paused_by_claudes_plan(self):
        from agentickit import daemon
        src = inspect.getsource(daemon)
        i = src.index("_nocl = bool(_cfree.claude_free(orch.workdir))")
        self.assertLess(i, src.index('if cfg["auto_pause"] and not _gw and worst and pct >= _thr(worst)'))
        self.assertIn("_gw = _gw or _nocl", src)
        self.assertIn('"why": "runs without Claude"', src)                # and a queue it had paused is resumed


if __name__ == "__main__":
    unittest.main()
