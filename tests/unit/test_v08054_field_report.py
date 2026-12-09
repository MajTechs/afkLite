"""v0.80.54 field report (Windows + internal gateway): a model the gateway turns down waits / falls back in the same
session instead of handing off; planned handoffs don't escalate the tier; loopback calls skip the proxy and `afk down`
says what went wrong; unknown (older-kit) event types don't crash reads; fresh worktrees get their submodules; a pinned
pause is never written over by a stale copy; the Projects page stops a dashboard on a kit before v0.80.49."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agentickit import failures as F, modelretry as MR, router as R, localnet as LN

REJECT = '[claude-code:unrecognized_model] {"model":"vendor-big-x","query_source":"sdk"}'


def _cfg(w: Path, text: str) -> None:
    (w / ".agentickit").mkdir(parents=True, exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text(text, encoding="utf-8")


GW = ("models:\n  provider: custom\n  base_url: https://gw.example.test\n  map:\n    sonnet: vendor-big-x\n"
      "    haiku: small-1\n")


class Classify(unittest.TestCase):
    def test_a_rejected_model_is_its_own_class(self):
        self.assertEqual(F.classify(1, REJECT)[0], "model")
        self.assertEqual(F.rejected_model(REJECT), "vendor-big-x")
        self.assertEqual(F.classify(1, "API Error: 404 model claude-x is not found")[0], "model")
        self.assertEqual(F.classify(1, "tests failed")[0], "code")
        self.assertEqual(F.classify(1, "usage limit, resets at 5pm")[0], "limit")
        self.assertFalse(F.is_model_rejected("connection reset by peer"))


class Fallback(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())

    def test_off_by_default(self):
        _cfg(self.w, GW)
        self.assertEqual(MR.fallback_for(self.w, "vendor-big-x"), "")
        s = MR.settings(self.w)
        self.assertEqual(s["tries"], 3)
        self.assertEqual(s["wait_min"], 10)        # a gateway's short back-off

    def test_by_id_or_by_alias(self):
        _cfg(self.w, GW + "  fallback:\n    sonnet: qwen-big\n    small-1: qwen-small\n")
        self.assertEqual(MR.fallback_for(self.w, "vendor-big-x"), "qwen-big")   # the alias that maps to it
        self.assertEqual(MR.fallback_for(self.w, "small-1"), "qwen-small")
        self.assertEqual(MR.fallback_for(self.w, "other"), "")

    def test_a_swap_reaches_every_run_until_it_expires(self):
        from agentickit.config_file import endpoint_env
        _cfg(self.w, GW)
        self.assertEqual(endpoint_env(self.w)["ANTHROPIC_DEFAULT_SONNET_MODEL"], "vendor-big-x")
        MR.swap(self.w, "vendor-big-x", "qwen-big", 60)
        env = endpoint_env(self.w)
        self.assertEqual(env["ANTHROPIC_DEFAULT_SONNET_MODEL"], "qwen-big")
        self.assertEqual(env["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "small-1")
        self.assertEqual(MR.active(self.w, now=time.time() + 3601), {})        # expired: the original again


class _Log:
    def __init__(self):
        self.events = []

    def append(self, e):
        self.events.append(e)


class _Fleet:
    def update(self, *a, **k):
        pass


class StageRetry(unittest.TestCase):
    """A pipeline stage whose model was rejected carries on in the same session (no handoff, finished work kept)."""

    def _runner(self, w):
        from agentickit.native import NativeRunner
        r = NativeRunner.__new__(NativeRunner)
        r.workdir, r.log, r.fleet, r.calls = w, _Log(), _Fleet(), []

        async def stage(task, role, prompt, cwd, env, model="", effort="", resume_sid="", agent_def="", max_turns=0,
                        first_turn=None, _mtry=0):
            r.calls.append({"prompt": prompt, "env": env, "model": model, "resume": resume_sid, "try": _mtry})
            return {"text": "FINAL: PASS", "session_id": resume_sid, "rc": 0, "cli": ""}
        r._stage_session = stage
        return r

    def _go(self, r, tries=0):
        task = type("T", (), {"id": "t1"})()
        env = {"ANTHROPIC_DEFAULT_SONNET_MODEL": "vendor-big-x"}
        return asyncio.run(r._model_rejected_retry(task, "reviewer", "review it", Path("."), env, "sonnet", "", "sid-1", "",
                                                   0, REJECT, tries))

    def test_waits_then_resumes_the_same_session(self):
        w = Path(tempfile.mkdtemp()); _cfg(w, GW + "  limit_backoff_min: 1\n")
        r = self._runner(w)
        with mock.patch("asyncio.sleep", new=mock.AsyncMock()) as sl:
            out = self._go(r)
        sl.assert_awaited_once_with(60.0)
        self.assertEqual(out["text"], "FINAL: PASS")
        self.assertEqual(r.calls[0]["resume"], "sid-1")
        self.assertIn("dropped your last request", r.calls[0]["prompt"])
        self.assertEqual(r.calls[0]["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"], "vendor-big-x")
        self.assertTrue(any("waiting" in (e.data or {}).get("text", "") for e in r.log.events))

    def test_fallback_takes_over_at_once(self):
        w = Path(tempfile.mkdtemp()); _cfg(w, GW + "  fallback:\n    vendor-big-x: qwen-big\n")
        r = self._runner(w)
        with mock.patch("asyncio.sleep", new=mock.AsyncMock()) as sl:
            self._go(r)
        sl.assert_not_awaited()
        self.assertEqual(r.calls[0]["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"], "qwen-big")
        self.assertEqual(MR.active(w), {"vendor-big-x": "qwen-big"})

    def test_gives_up_after_the_tries(self):
        w = Path(tempfile.mkdtemp()); _cfg(w, GW)
        r = self._runner(w)
        self.assertIsNone(self._go(r, tries=3))
        self.assertEqual(r.calls, [])


class ManagerHold(unittest.TestCase):
    """A manager session whose model was rejected: a short hold, the session kept for --resume, no handoff."""

    def _runner(self, w):
        from agentickit.native import NativeRunner
        r = NativeRunner.__new__(NativeRunner)
        r.workdir, r.log, r.blocked = w, _Log(), []
        r._resume_brief = lambda t, s: "brief"
        r._blocked = lambda task, tid, st, cfg, reason, q, escalated=False, extra=None: r.blocked.append(reason)
        return r

    def test_hold_and_resume_record(self):
        from agentickit import pausenow as PN
        w = Path(tempfile.mkdtemp()); _cfg(w, GW)
        r = self._runner(w)
        task = type("T", (), {"id": "t1", "artifacts": {}})()
        r._model_rejected_hold(task, "E1-T1", w / "wt", "sid-9", REJECT)
        st = json.loads((w / ".agentickit" / "limit_state.json").read_text(encoding="utf-8"))
        self.assertEqual((st["reason"], st["model"], st["session_id"]), ("model", "vendor-big-x", "sid-9"))
        self.assertEqual(task.artifacts["result"]["reason"], "model rejected")
        rec = PN.load(w)["E1-T1"]
        self.assertEqual((rec["kind"], rec["session_id"]), ("session", "sid-9"))
        self.assertIn("dropped your last request", rec["prompt"])

    def test_stops_and_asks_after_the_tries(self):
        w = Path(tempfile.mkdtemp()); _cfg(w, GW + "  model_retry_tries: 1\n")
        r = self._runner(w)
        task = type("T", (), {"id": "t1", "artifacts": {}})()
        r._model_rejected_hold(task, "E1-T1", w, "", REJECT)
        r._model_rejected_hold(task, "E1-T1", w, "", REJECT)
        self.assertEqual(len(r.blocked), 1)
        self.assertIn("vendor-big-x", r.blocked[0])

    def test_the_hold_names_the_model(self):
        import inspect
        from agentickit import stall, daemon
        self.assertIn("rejected the model", inspect.getsource(stall))
        self.assertIn('s.get("reason") == "model"', inspect.getsource(daemon))


class Escalation(unittest.TestCase):
    def _w(self):
        from agentickit.slices import SliceState
        w = Path(tempfile.mkdtemp())
        return w, SliceState(w, "E1-T4")

    def test_planned_handoffs_with_progress_never_escalate(self):
        w, st = self._w()
        for i, c in enumerate(["a1", "b2", "c3"]):
            st.record_run("handoff", reason="planned: continue with steps", task_id=f"t{i}", commit=c); st.bump_handoff()
        e = R.escalation(w, "E1-T4")
        self.assertEqual(e["level"], 0, e)
        self.assertEqual(R._history(w, "E1-T4")["stuck_handoffs"], 0)

    def test_handoffs_that_moved_nothing_still_escalate(self):
        w, st = self._w()
        st.record_run("handoff", reason="x", task_id="t1", commit="a1"); st.bump_handoff()
        st.record_run("handoff", reason="y", task_id="t2", commit="a1"); st.bump_handoff()
        st.record_run("handoff", reason="z", task_id="t3"); st.bump_handoff()
        e = R.escalation(w, "E1-T4")
        self.assertEqual(e["level"], 1)
        self.assertIn("2 handoffs without progress", e["why"])

    def test_pauses_are_not_handoffs(self):
        self.assertEqual(R.stuck_handoffs([{"outcome": "handoff", "reason": "paused on usage limit (reset passed)"},
                                           {"outcome": "handoff", "reason": "paused on the endpoint rejected the model x"}]), 0)


class Loopback(unittest.TestCase):
    def test_loopback_added_to_no_proxy(self):
        env = {"NO_PROXY": "corp.local"}
        LN.direct_loopback(env)
        self.assertEqual(env["NO_PROXY"], "corp.local,127.0.0.1,localhost,::1")
        self.assertIn("127.0.0.1", env["no_proxy"])
        LN.direct_loopback(env)
        self.assertEqual(env["NO_PROXY"].count("127.0.0.1"), 1)
        env2 = {"NO_PROXY": "*"}
        LN.direct_loopback(env2)
        self.assertEqual(env2["NO_PROXY"], "*")

    def test_urllib_and_httpx_go_direct_to_loopback(self):
        import urllib.request
        env = {"HTTP_PROXY": "http://proxy.invalid:9", "NO_PROXY": ""}
        LN.direct_loopback(env)
        with mock.patch.dict(os.environ, env, clear=False):
            self.assertTrue(urllib.request.proxy_bypass_environment("127.0.0.1"))
            from httpx._utils import get_environment_proxies
            px = get_environment_proxies()
            self.assertIn("all://127.0.0.1", px)
            self.assertIsNone(px["all://127.0.0.1"])

    def test_afk_down_says_what_failed(self):
        from click.testing import CliRunner
        from agentickit import cli
        import socket
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        port = srv.getsockname()[1]
        try:
            with mock.patch.object(cli.httpx, "get", side_effect=ConnectionError("proxy said 403")), \
                    mock.patch.object(cli, "_registry_entry", return_value={"pid": 4242, "workdir": "F:/x"}):
                out = CliRunner().invoke(cli.main, ["down", "--port", str(port)])
            self.assertIn("proxy said 403", out.output)
            self.assertIn("4242", out.output)
        finally:
            srv.close()
        out = CliRunner().invoke(cli.main, ["down", "--port", str(port)])
        self.assertIn("nothing listens", out.output)


class UnknownEvents(unittest.TestCase):
    def test_an_older_kits_event_type_is_skipped_not_a_500(self):
        from fastapi.testclient import TestClient
        from agentickit import daemon as D
        w = _repo()
        old = os.getcwd(); os.chdir(w)
        try:
            app = D.build_app()
        finally:
            os.chdir(old)
        with TestClient(app) as c:
            db = D.DATA_DIR / "events.db"
            con = sqlite3.connect(db)
            con.execute("INSERT INTO events (ts, task_id, agent, type, data) VALUES (?,?,?,?,?)",
                        ("2026-01-01T00:00:00+00:00", "t1", None, "budget.warn", json.dumps({"pct": 80})))
            con.commit(); con.close()
            r = c.get("/api/events/range", params={"frm": 0, "to": time.time() + 60})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("budget.warn", r.text)


def _git(cwd, *a):
    return subprocess.run(["git", "-c", "protocol.file.allow=always", *a], cwd=cwd, check=True, capture_output=True, text=True)


class Submodules(unittest.TestCase):
    def test_a_fresh_worktree_gets_its_submodules(self):
        from agentickit.worktrees import ensure_worktree, init_submodules
        base = Path(tempfile.mkdtemp())
        lib = base / "lib"; lib.mkdir()
        for c in (lib,):
            _git(c, "init", "-q", "-b", "main"); _git(c, "config", "user.email", "t@t"); _git(c, "config", "user.name", "t")
        (lib / "h.h").write_text("int x;\n"); _git(lib, "add", "."); _git(lib, "commit", "-qm", "lib")
        w = base / "app"; w.mkdir()
        _git(w, "init", "-q", "-b", "main"); _git(w, "config", "user.email", "t@t"); _git(w, "config", "user.name", "t")
        (w / ".gitignore").write_text(".agentickit/\n")
        _git(w, "submodule", "add", "-q", str(lib), "vendor/lib"); _git(w, "add", "."); _git(w, "commit", "-qm", "app")
        _cfg(w, "")
        wt = ensure_worktree(w, "ticket-E1-T1")
        self.assertFalse((wt / "vendor" / "lib" / "h.h").exists())          # git leaves it empty
        with mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow",
                                          "GIT_CONFIG_VALUE_0": "always"}):
            note = init_submodules(w, wt)
            self.assertTrue(note.startswith("ok"), note)
            self.assertTrue((wt / "vendor" / "lib" / "h.h").exists())
            self.assertEqual(init_submodules(w, wt), "")                     # already there: nothing to do
        self.assertEqual(init_submodules(w, w), "")                          # never the main checkout
        _cfg(w, "worktree:\n  submodules: off\n")
        wt2 = ensure_worktree(w, "ticket-E1-T2")
        self.assertEqual(init_submodules(w, wt2), "")


def _repo():
    w = Path(tempfile.mkdtemp()) / "p"; w.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)   # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
    (w / "BACKLOG.md").write_text("## E1 — x\n- E1-T1 | todo | P1 | a\n  module: m\n", encoding="utf-8")
    g("add", "."); g("commit", "-qm", "init")
    _cfg(w, "")
    return w


class PinnedPause(unittest.TestCase):
    def _app(self, w):
        from agentickit import daemon as D
        old = os.getcwd(); os.chdir(w)
        try:
            return D.build_app()
        finally:
            os.chdir(old)

    def test_a_hand_edited_pause_counts_and_is_not_written_over(self):
        from fastapi.testclient import TestClient
        from agentickit.config_file import load_config
        w = _repo()
        with TestClient(self._app(w)) as c:
            self.assertFalse(c.get("/api/ping").json()["queue_paused"])
            time.sleep(0.05)
            (w / ".agentickit" / "config.yaml").write_text("queue:\n  paused: true\n", encoding="utf-8")
            os.utime(w / ".agentickit" / "config.yaml", (time.time() + 5, time.time() + 5))
            self.assertTrue(c.get("/api/ping").json()["queue_paused"])           # seen at once
            c.post("/api/budget", json={"enabled": False})                      # some other save
        self.assertTrue((load_config(w).get("queue") or {}).get("paused"))

    def test_pause_button_is_yours_and_resume_says_who(self):
        from fastapi.testclient import TestClient
        from agentickit.config_file import load_config
        w = _repo()
        with TestClient(self._app(w)) as c:
            c.post("/api/queue/pause")
            self.assertEqual((load_config(w).get("queue") or {}).get("paused_by"), "you")
            c.post("/api/queue/resume")
            self.assertFalse((load_config(w).get("queue") or {}).get("paused"))
        import inspect
        from agentickit import daemon
        self.assertIn('"was_paused_by": _was', inspect.getsource(daemon))

    def test_ping_says_its_version(self):
        from fastapi.testclient import TestClient
        import agentickit
        with TestClient(self._app(_repo())) as c:
            self.assertEqual(c.get("/api/ping").json()["version"], agentickit.__version__)


class OldDashboardStop(unittest.TestCase):
    def test_stop_falls_back_to_the_pid_when_idle(self):
        from agentickit import coord
        import urllib.error
        e = {"name": "old", "port": 7790, "workdir": "F:/old"}
        p = {"workdir": "F:/old", "pid": 5151, "live_runs": 0, "version": "0.80.41"}
        err = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with mock.patch.object(coord, "entry", return_value=e), mock.patch.object(coord, "_ping", return_value=p), \
                mock.patch.object(coord, "_same_dir", return_value=True), \
                mock.patch("urllib.request.urlopen", side_effect=err), mock.patch("os.kill") as k:
            out = coord.stop("x", "drain")
        k.assert_called_once()
        self.assertEqual((out["pid"], out["old_kit"]), (5151, True))
        p["live_runs"] = 2
        with mock.patch.object(coord, "entry", return_value=e), mock.patch.object(coord, "_ping", return_value=p), \
                mock.patch.object(coord, "_same_dir", return_value=True), \
                mock.patch("urllib.request.urlopen", side_effect=err), mock.patch("os.kill") as k:
            with self.assertRaises(RuntimeError) as cm:
                coord.stop("x", "now")
            k.assert_not_called()
        self.assertIn("2 run(s) are live", str(cm.exception))


class RealClaudeCodeError(unittest.TestCase):
    """The exact stream Claude Code 2.1 printed on the PC for a model id the API doesn't know (captured live)."""
    STREAM = "\n".join([
        '{"type":"system","subtype":"init","session_id":"d6"}',
        '{"type":"assistant","message":{"model":"<synthetic>","role":"assistant","content":[{"type":"text","text":'
        '"There\'s an issue with the selected model (claude-nonexistent-9). It may not exist or you may not have access to '
        'it. Run --model to pick a different model."}]},"session_id":"d6","error":"model_not_found","is_api_error_message":true,'
        '"api_error_status":404}',
        '{"type":"result","subtype":"success","is_error":true,"terminal_reason":"api_error","api_error_status":404,'
        '"result":"There\'s an issue with the selected model (claude-nonexistent-9). It may not exist or you may not have '
        'access to it. Run --model to pick a different model.","session_id":"d6"}'])

    def test_classified_and_named(self):
        errs = F.session_errors(self.STREAM)
        self.assertIn("model_not_found", errs)
        cls, detail = F.classify(1, "", errs)
        self.assertEqual(cls, "model")
        self.assertEqual(F.rejected_model(errs), "claude-nonexistent-9")


class AutoContinueThroughModelHold(unittest.TestCase):
    """Seen live on the PC: the rejected-model hold stopped auto-continue ("P1-T1 failed: usage limit"), so nothing
    would have carried on after the hold without you."""

    def test_a_model_hold_does_not_stop_auto_continue(self):
        from _support import tempdir
        from test_autocontinue_park import Fleet
        from agentickit.models import TaskStatus
        with tempdir() as d:
            f = Fleet(Path(d), ["T-1", "T-2"], {"T-1": "m1", "T-2": "m2"})
            f.tick()
            f.end("T-1", status=TaskStatus.failed, failure={"class": "model", "detail": "the endpoint rejected the model x"},
                  result={"outcome": "paused", "reason": "model rejected", "reset_at": "2026-11-20T07:01:21+04:00"},
                  board="in_progress")
            f.tick()
            self.assertFalse(f.ac.state["stopped"], f.ac.state.get("stopped_reason"))
            self.assertEqual(f.ac.state["failure_streak"], [])


class LaterStagesGoStraightToTheFallback(unittest.TestCase):
    """Seen live: with a fallback in force, every later stage of the run still asked for the rejected model once."""

    def test_stage_start_applies_active_swaps(self):
        import inspect
        from agentickit.native import NativeRunner
        src = inspect.getsource(NativeRunner._stage_session)
        head = src[:src.index("ticket_id = ")]
        self.assertIn("_mrs.active(self.workdir)", head)
        w = Path(tempfile.mkdtemp()); _cfg(w, GW)
        MR.swap(w, "vendor-big-x", "qwen-big", 30)
        self.assertEqual(MR.apply({"ANTHROPIC_DEFAULT_OPUS_MODEL": "vendor-big-x"}, MR.active(w)),
                         {"ANTHROPIC_DEFAULT_OPUS_MODEL": "qwen-big"})


class CheckModels(unittest.TestCase):
    """`afk check-models`: what a tester runs on their gateway and pastes back."""

    def test_report_passes_hides_ids_and_flags_a_flaky_model(self):
        from agentickit import modelcheck as MC
        w = Path(tempfile.mkdtemp()); _cfg(w, GW + "  fallback:\n    sonnet: qwen-big\n")
        reject = ('{"type":"assistant","message":{"model":"<synthetic>","content":[{"type":"text","text":"x"}]},'
                  '"error":"model_not_found"}')
        calls = []

        def fake(args, **kw):
            mid = kw["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"]
            calls.append(mid)
            if mid == MC.PROBE_ID or (mid == "vendor-big-x" and calls.count(mid) == 2):
                return subprocess.CompletedProcess(args, 1, reject, '[claude-code:unrecognized_model] {"model":"%s"}' % mid)
            if "--version" in args:
                return subprocess.CompletedProcess(args, 0, "2.1.296", "")
            return subprocess.CompletedProcess(args, 0, '{"type":"result","is_error":false,"result":"OK"}', "")
        with mock.patch("subprocess.run", side_effect=lambda a, **kw: fake(a, **kw) if "env" in kw else
                        subprocess.CompletedProcess(a, 0, "2.1.296", "")):
            rep = MC.run(w, repeat=2)
        self.assertTrue(rep["rows"][0]["pass"])                       # the probe is read as a rejected model
        self.assertEqual(rep["rows"][0]["class"], "model")
        flaky = [r for r in rep["rows"] if "sonnet" in r["what"] and not r["pass"]]
        self.assertEqual(len(flaky), 1)                                # the second call to vendor-big-x was turned down
        txt = MC.report_text(rep)
        self.assertNotIn("vendor-big-x", txt)
        self.assertNotIn("gw.example.test", txt)
        self.assertNotIn("qwen-big", txt)
        self.assertIn("overall: FAIL", txt)
        self.assertIn("fallback for sonnet", txt)


class BoundedCommands(unittest.TestCase):
    """v0.80.55 seen live on Windows: a hung git (the real git under its launcher) kept `subprocess.run(timeout=20)` waiting
    on its pipes for ever, and the dashboard froze. A grandchild that holds the pipes is the same case on any OS."""

    def test_the_time_limit_holds_when_a_grandchild_keeps_the_pipes(self):
        import sys as _s
        from agentickit import proc
        code = ("import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
                "time.sleep(30)")
        t = time.time()
        with self.assertRaises(subprocess.TimeoutExpired):
            proc.run([_s.executable, "-c", code], timeout=1)
        self.assertLess(time.time() - t, 12)

    def test_a_normal_command(self):
        import sys as _s
        from agentickit import proc
        r = proc.run([_s.executable, "-c", "import sys; print(sys.stdin.read() == '')"], timeout=20, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "True"))     # no stdin: never waits on a console

    def test_no_unbounded_git_call_left(self):
        """Seen live a second time: the freeze moved to the next git helper (`_git_out`). Every kit git call is bounded,
        except the update helper (its own process, with its own window flags) and the test runner seam."""
        import ast, re
        root = Path(__file__).resolve().parents[2] / "src" / "agentickit"
        left = []
        for f in root.rglob("*.py"):
            if f.name in ("kitupdate.py", "fake_runner.py") or "claude_templates" in f.parts:
                continue
            src = f.read_text(encoding="utf-8")
            for n in ast.walk(ast.parse(src)):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "run" and \
                        isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess" and n.args and \
                        re.match(r"""^\[\s*["']git["']""", ast.get_source_segment(src, n.args[0]) or ""):
                    left.append(f"{f.name}:{n.lineno}")
        self.assertEqual(left, [])

    def test_the_git_helpers_use_it(self):
        import inspect
        from agentickit import branches, merges, worktrees, native
        for fn in (branches._git, merges._git, merges._git_full, worktrees._run, native._git_lines, native._run_git, native._git_out):
            self.assertIn("_bounded(", inspect.getsource(fn), fn.__qualname__)


class EventsCommand(unittest.TestCase):
    def test_afk_events_filters_by_type(self):
        from click.testing import CliRunner
        from agentickit import cli
        from agentickit.events import EventLog
        from agentickit.models import Event, EventType
        w = Path(tempfile.mkdtemp()); _cfg(w, "")
        log = EventLog(w / ".agentickit" / "events.db")
        log.append(Event(task_id="queue", type=EventType.queue_paused, data={"by": "you"}))
        log.append(Event(task_id="queue", type=EventType.queue_resumed, data={"by": "resume button / API", "was_paused_by": "you"}))
        log.append(Event(task_id="t1", type=EventType.agent_thought, data={"text": "x"}))
        old = os.getcwd(); os.chdir(w)
        try:
            out = CliRunner().invoke(cli.main, ["events", "--type", "queue.resumed"]).output
        finally:
            os.chdir(old)
        self.assertIn("queue.resumed", out)
        self.assertIn("was_paused_by", out)
        self.assertNotIn("agent.thought", out)


if __name__ == "__main__":
    unittest.main()
