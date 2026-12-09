"""v0.80.57 token spend, from two projects' runs (80 runs, a week): every ticket without a `tier:` line ran on the full tier
through the manager with the heaviest models; coder sessions grew to 360k tokens; a third of the spend went on runs that
needed the owner first; agents polled long jobs with sleep; one screenshot was read 50 times. Plus the guide for the
agent that writes the tickets."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from _support import tempdir

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "claude_templates" / "hooks" / "afk_hygiene.py"


def _w(cfg: str = "", backlog: str = "") -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    if backlog:
        (w / "BACKLOG.md").write_text(backlog, encoding="utf-8")
    return w


class TierDefault(unittest.TestCase):
    def test_no_tier_line_is_standard_and_the_router_applies(self):
        from agentickit.model_routing import ticket_tier
        from agentickit.config_file import router_settings
        from agentickit import router as R
        self.assertEqual(ticket_tier("just a detail"), "standard")
        self.assertEqual(ticket_tier("tier: full"), "full")
        w = _w(backlog="## E1 — x\n- E1-T1 | todo | P1 | Fix the typo in the footer label | deps: -\n  kind: docs\n"
                       "- E1-T2 | todo | P1 | Add login with password reset and auth tokens | deps: -\n")
        self.assertEqual(router_settings(w)["mode"], "auto")
        d1 = R.decide(w, "E1-T1", mode=router_settings(w)["mode"], record=False)
        self.assertNotEqual(d1["tier"], "full")
        d2 = R.decide(w, "E1-T2", mode="auto", record=False)
        self.assertEqual(d2["tier"], "full")          # risky words still go full
        d3 = R.decide(w, "E1-T1", mode="shadow", record=False)
        self.assertEqual((d3["tier"], d3["source"]), ("standard", "default"))

    def test_standard_runs_on_the_kit_pipeline_not_the_manager(self):
        from agentickit import pipeline as P
        w = _w("git:\n  merge_mode: kit\n")
        self.assertTrue(P.applies(w, "E1-T1", "standard", "kit")[0])
        self.assertTrue(P.applies(w, "E1-T1", "full", "kit")[0])     # v0.80.69: so does full


class CompactAt(unittest.TestCase):
    def test_default_150k_your_limit_wins_zero_turns_it_off(self):
        from agentickit import ctxwindow as C
        C._CACHE.clear()
        self.assertEqual(C.env(_w(), "opus")[0], {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "100000"})   # v0.80.63 (was 150k)
        self.assertEqual(C.env(_w("context:\n  models:\n    opus: 400000\n"), "opus")[0], {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "400000"})
        self.assertEqual(C.env(_w("context:\n  compact_at: 0\n"), "opus")[0], {})
        self.assertEqual(C.env(_w("context:\n  compact_at: 120000\n"), "sonnet")[0], {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "120000"})


class Readiness(unittest.TestCase):
    def test_rules(self):
        from agentickit import readiness as RD
        w = _w()
        with mock.patch.dict(os.environ):   # v0.80.75 hermetic: a PC that has the key set in its environment passed "ready"
            os.environ.pop("GEMINI_API_KEY", None)
            self.assertEqual(RD.rules(w, "Run the bench with GEMINI_API_KEY set")[0], "wait")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "x"}):
            self.assertEqual(RD.rules(w, "Run the bench with GEMINI_API_KEY set")[0], "ready")
        self.assertEqual(RD.rules(w, r"Write hooks for the clips in F:\NoSuchDrive\run1\shorts")[0], "wait")
        self.assertEqual(RD.rules(w, "After 12:00 local, run the dry run once the quota resets", next_step=True)[0], "wait")
        self.assertEqual(RD.rules(w, "After you mark 20 Shorts on the page, run checkcontent", next_step=True)[0], "wait")
        self.assertEqual(RD.rules(w, "After the user clicks Save, the list updates")[0], "maybe")   # a model reads it
        self.assertEqual(RD.rules(w, "Add count_words(text) with tests")[0], "ready")
        self.assertEqual(RD.rules(w, f"Edit {w}/src/app.py")[0], "ready")                    # inside the project

    def test_check_uses_the_model_once_and_parks_once_per_text(self):
        from agentickit import readiness as RD
        w = _w()
        calls = []

        def fake_once(wd, prompt, model="haiku", effort="low", timeout=60):
            calls.append(prompt)
            return "WAIT: the owner labels the clips first" if "labels them" in prompt.split("STEP:")[-1] else "READY"
        with mock.patch("agentickit.summaries.once", side_effect=fake_once):
            r = RD.check(w, "E1-T1", "Train on the clips after the user labels them")
            self.assertEqual((r["ready"], r["how"]), (False, "model"))
            self.assertIn("labels", r["why"])
            self.assertEqual(RD.check(w, "E1-T1", "Train on the clips after the user labels them")["how"], "cached")
            self.assertEqual(len(calls), 1)
            RD.mark_parked(w, "E1-T1")      # you put it back in to do: it runs
            self.assertEqual(RD.check(w, "E1-T1", "Train on the clips after the user labels them"),
                             {"ready": True, "why": "", "how": "override"})
            r2 = RD.check(w, "E1-T2", "After the user clicks Save, the list updates")
            self.assertTrue(r2["ready"])

    def test_auto_continue_holds_before_starting(self):
        from test_autocontinue_park import Fleet
        from agentickit.backlog import load_backlog
        with tempdir() as d:
            f = Fleet(Path(d), ["T-1", "T-2"], {"T-1": "m1", "T-2": "m2"})
            bl = (f.root / "BACKLOG.md").read_text(encoding="utf-8")
            bl = bl.replace("- T-1 | todo", "- T-1 | todo", 1)
            lines = bl.splitlines()
            i = next(k for k, ln in enumerate(lines) if ln.startswith("- T-1 "))
            lines.insert(i + 1, "  Needs NOSUCH_API_KEY to call the service")
            (f.root / "BACKLOG.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            f.tick()
            self.assertNotIn("T-1", f.started)
            self.assertEqual(load_backlog(f.root / "BACKLOG.md").get("T-1").status, "blocked")
            self.assertFalse(f.ac.state["stopped"])
            self.assertEqual(f.ac.state["failure_streak"], [])        # a hold isn't a failure
            led = (f.root / ".brain" / "runs" / "T-1.md").read_text(encoding="utf-8")
            self.assertIn("NOSUCH_API_KEY", led)


class Wait(unittest.TestCase):
    def test_matched_exited_timeout(self):
        from agentickit import waitcmd as W
        d = Path(tempfile.mkdtemp())
        log = d / "job.log"
        log.write_text("step 1\nstep 2\nDONE ok\n", encoding="utf-8")
        r = W.wait(str(log), "DONE|EXIT", timeout=5, poll=0.01)
        self.assertEqual(r["status"], "matched")
        self.assertIn("DONE ok", r["tail"])
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertEqual(W.wait("", "", pid=p.pid, timeout=5, poll=0.01)["status"], "exited")
        t = [0.0]
        r = W.wait(str(log), "NEVER", timeout=600, poll=1, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        self.assertEqual((r["status"], r["seconds"]), ("timeout", 540))   # capped under the 10-minute tool limit

    def test_cli(self):
        from click.testing import CliRunner
        from agentickit import cli
        d = Path(tempfile.mkdtemp())
        (d / "a.log").write_text("x\nEXIT 0\n", encoding="utf-8")
        out = CliRunner().invoke(cli.main, ["wait", "--file", str(d / "a.log"), "--until", "EXIT", "--timeout", "5"])
        self.assertEqual(out.exit_code, 0, out.output)
        self.assertIn("the pattern appeared", out.output)


def _hook(cmd: str):
    env = dict(os.environ, AGENTICKIT_TASK_ID="t1")
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_input": {"command": cmd}}),
                       capture_output=True, text=True, env=env, timeout=30)
    return p.returncode, p.stderr


class Polling(unittest.TestCase):
    def test_sleep_then_read_is_refused_with_the_wait_hint(self):
        rc, err = _hook("sleep 55; grep -c '^span' .agentickit-scratch/pe_live.log; tail -2 .agentickit-scratch/pe_live.log")
        self.assertEqual(rc, 2)
        self.assertIn("agentickit wait", err)
        err.encode("ascii")
        rc, _ = _hook("for i in 1 2 3; do sleep 28; grep -q EXIT a.log && break; done")
        self.assertEqual(rc, 2)

    def test_what_still_passes(self):
        self.assertEqual(_hook("sleep 5; tail -3 a.log")[0], 0)                    # a short pause
        self.assertEqual(_hook("until grep -q READY a.log; do sleep 2; done")[0], 0)  # waits for a condition
        self.assertEqual(_hook("sleep 30; curl -s localhost:3000/health")[0], 0)  # no file read
        self.assertEqual(_hook('"$AGENTICKIT_PY" -m agentickit wait --file a.log --until DONE')[0], 0)


class Images(unittest.TestCase):
    def _app(self, w, mode="block"):
        from agentickit.plugins import lean_context as L
        hooks = {"pre_tool": [], "post_tool": []}
        app = type("A", (), {"state": type("S", (), {"hooks": hooks})()})()
        ctx = type("C", (), {"workdir": w})()
        L._READS.clear()
        L.register(app, ctx)
        return hooks

    def _call(self, hooks, kind, payload, run):
        return asyncio.run(hooks[kind][0]("t1", payload, run, lambda *a, **k: None))

    def test_unchanged_image_read_once_per_session_and_compaction(self):
        w = _w()
        img = w / "a.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
        hooks = self._app(w)
        run = {"cwd": str(w), "compactions": 0}
        pay = {"tool_name": "Read", "tool_input": {"file_path": str(img)}, "tool_response": "img"}
        self.assertIsNone(self._call(hooks, "pre_tool", pay, run))
        self._call(hooks, "post_tool", pay, run)
        denied = self._call(hooks, "pre_tool", pay, run)
        self.assertIsNotNone(denied)
        self.assertIn("already looked at this image", json.dumps(denied))
        other = dict(pay, agent_id="sub1")                       # another session hasn't seen it
        self.assertIsNone(self._call(hooks, "pre_tool", other, run))
        run["compactions"] = 1                                   # after a compaction it's gone from the context
        self.assertIsNone(self._call(hooks, "pre_tool", pay, run))
        run["compactions"] = 0
        time.sleep(0.02)
        img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"1" * 64)        # a new screenshot: read it
        os.utime(img, (time.time() + 5, time.time() + 5))
        self.assertIsNone(self._call(hooks, "pre_tool", pay, run))

    def test_text_files_only_counted_when_set_to_count(self):
        w = _w("lean:\n  repeat_reads: count\n")
        f = w / "main.go"
        f.write_text("package main\n", encoding="utf-8")
        hooks = self._app(w)
        run = {"cwd": str(w)}
        pay = {"tool_name": "Read", "tool_input": {"file_path": str(f)}, "tool_response": "x"}
        self._call(hooks, "post_tool", pay, run)
        self.assertIsNone(self._call(hooks, "pre_tool", pay, run))


class Guide(unittest.TestCase):
    def test_text_with_project_facts(self):
        from agentickit import agentguide as G
        w = _w("checks:\n  pre_merge:\n    - name: tests\n      cmd: go test ./...\n",
               "## E1 — Shorts\n- E1-T1 | done | P1 | Add a | deps: -\n  module: api\n- E1-T2 | todo | P1 | Add b | deps: E1-T1\n")
        t = G.text(w)
        for want in ("## This project", "E1-T2", "`api`", "go test ./...", "Write tickets the kit can finish alone",
                     "No `tier:` line", "afk wait"):
            self.assertIn(want, t)
        self.assertNotIn("## This project", G.text(None))
        self.assertEqual((ROOT / "docs" / "agent-guide.md").read_text(encoding="utf-8").split("\n---\n")[0].strip(), G.GUIDE.strip())

    def test_cli_and_mcp_tool(self):
        from click.testing import CliRunner
        from agentickit import cli, mcp_server as M
        out = CliRunner().invoke(cli.main, ["guide", "--generic"])
        self.assertEqual(out.exit_code, 0, out.output)
        self.assertRegex(out.output, r"Working with (AgenticKit|afkLite)")   # v0.85.1 the share build says afkLite
        names = [t["name"] for t in M.tool_list(False)]
        self.assertIn("kit_guide", names)
        self.assertIn("kit_guide", M.INSTRUCTIONS)
        ctx = M.Ctx(api=lambda m, p, **k: {"text": "G"} if p == "/api/agent-guide" else {})
        self.assertFalse(M.call_tool("kit_guide", {}, ctx).get("isError"))


if __name__ == "__main__":
    unittest.main()
