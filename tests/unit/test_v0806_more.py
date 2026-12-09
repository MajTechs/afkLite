"""v0.80.6 (audit R4/R6/R7/R8 leftovers): epic end, test-only carry, side calls without Claude, reviews with the diff, CLI."""
from __future__ import annotations

import asyncio
import inspect
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentickit import cliagents as CA


def _w(cfg=""):
    w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class SideCalls(unittest.TestCase):
    def test_route(self):
        w = _w()
        with mock.patch.object(CA, "side_target", return_value=("cursor", "")):
            self.assertEqual(CA.side_route(w), ("tool", ("cursor", "")))
        with mock.patch.object(CA, "side_target", return_value=None), mock.patch.object(CA, "claude_free", return_value={"tool": "cursor"}):
            self.assertEqual(CA.side_route(w), ("off", None))
        with mock.patch.object(CA, "side_target", return_value=None), mock.patch.object(CA, "claude_free", return_value=None):
            self.assertEqual(CA.side_route(w), ("claude", None))

    def test_suggestions_never_reach_for_claude_in_a_claude_free_project(self):
        from agentickit import suggest
        w = _w()
        card = {"id": "c1", "question": "which db?", "kind": "decision", "options": []}
        with mock.patch.object(CA, "side_route", return_value=("off", None)), \
                mock.patch("asyncio.create_subprocess_exec", side_effect=AssertionError("claude was started")):
            row = asyncio.run(suggest.suggest(w, card, force=True))
        self.assertEqual(row["source"], "none"); self.assertIn("without Claude", row["error"])

    def test_suggestions_on_the_side_tool(self):
        from agentickit import suggest
        w = _w()
        card = {"id": "c2", "question": "which db?", "kind": "decision", "options": []}

        async def fake_ask(workdir, tool, model, prompt, timeout_s):
            return {"text": '["use sqlite", "use postgres"]', "error": ""}
        with mock.patch.object(CA, "side_route", return_value=("tool", ("cursor", ""))), mock.patch.object(CA, "ask", fake_ask):
            row = asyncio.run(suggest.suggest(w, card, force=True))
        self.assertEqual(row["source"], "cli:cursor"); self.assertEqual(row["cost"], 0.0)

    def test_report_summary_and_quarantine_are_wired(self):
        from agentickit import quarantine, shiftreport
        self.assertIn("_ca.side_route(Path(w))", inspect.getsource(shiftreport.haiku_summary))
        self.assertIn("_ca.side_route(Path(workdir))", inspect.getsource(quarantine))
        with mock.patch.object(CA, "side_route", return_value=("off", None)), \
                mock.patch("subprocess.run", side_effect=AssertionError("claude was started")):
            self.assertEqual(shiftreport.haiku_summary(_w(), {"markdown": "x"}), ("", 0.0))


class EpicEnd(unittest.TestCase):
    def _runner(self):
        from agentickit.events import EventLog
        from agentickit.native import FleetState, NativeRunner
        w = _w(); (w / "BACKLOG.md").write_text("## E1 — x\n", encoding="utf-8")
        return NativeRunner(EventLog(w.parent / f"{w.name}.db"), w, FleetState())

    def test_queued_and_retried_until_it_starts(self):
        r = self._runner()
        calls = []

        def start(**kw):
            calls.append(kw["title"])
            if len(calls) < 3:
                raise RuntimeError("module 'm' worktree is busy")
            return type("T", (), {"id": "t1"})()
        r.start_native = start
        r.queue_epic_review("E1", {"commit": "abc"})          # may be called from any thread: nothing starts here
        self.assertEqual(calls, [])
        self.assertEqual(r.epic_review_tick(), []); self.assertEqual(r.epic_review_tick(), [])
        self.assertEqual(r.epic_review_tick(), ["E1"]); self.assertEqual(r._epic_queue, {})
        self.assertEqual(len(calls), 3)

    def test_landing_queues_and_kit_mode_is_verified(self):
        from agentickit import daemon, native
        src = inspect.getsource(native.NativeRunner._after_landed)
        self.assertIn("self.queue_epic_review(epic, merge)", src); self.assertIn("verify_green=not _red", src)
        self.assertNotIn('verify_green=(merge.get("how") != "kit")', src)
        self.assertIn("native.epic_review_tick()", inspect.getsource(daemon))


class Reviews(unittest.TestCase):
    def test_auto_stage_prompt_carries_the_diff_for_a_tool(self):
        from agentickit.native import _auto_stage_prompt
        p = _auto_stage_prompt("review", "reviewer", "E1-T1", "t", "afk/E1-T1", "abc1234", "main", Path("."), "a.py | 2 +-", "ticket text",
                               diff="diff --git a/a.py b/a.py\n+x = 1\n")
        self.assertIn("```diff", p); self.assertIn("+x = 1", p); self.assertIn("no report file", p); self.assertNotIn("write your report to", p)
        p = _auto_stage_prompt("review", "reviewer", "E1-T1", "t", "afk/E1-T1", "abc1234", "main", Path("."), "a.py | 2 +-", "ticket text")
        self.assertNotIn("```diff", p); self.assertIn("write your report to", p)

    def test_security_pass_is_not_carried_over_a_security_path(self):
        from agentickit import pipeline
        src = inspect.getsource(pipeline)
        self.assertIn('rv += [r for r in reviewers if r == "security-auditor"]', src)

    def test_review_branch_is_the_tickets_own(self):
        from agentickit import reviews
        w = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)   # noqa: E731
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (w / "a").write_text("1"); g("add", "."); g("commit", "-qm", "i")
        for b in ("afk/E1-T12", "afk/E1-T1-old", "afk/E1-T1"):
            g("branch", b)
        self.assertEqual(reviews.branch_of(w, "E1-T1"), "afk/E1-T1"); self.assertEqual(reviews.branch_of(w, "E1-T12"), "afk/E1-T12")


class Cli(unittest.TestCase):
    def test_python_dash_m_works(self):
        root = Path(__file__).resolve().parents[2] / "src"
        import os
        env = dict(os.environ, PYTHONPATH=str(root), PYTHONIOENCODING="utf-8")
        for mod in ("agentickit", "agentickit.cli"):
            p = subprocess.run([sys.executable, "-m", mod, "--version"], capture_output=True, text=True, env=env, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr[-300:]); self.assertIn("afk ", p.stdout)

    def test_bug_form_and_cli_share_the_bugs_section(self):
        root = Path(__file__).resolve().parents[2] / "src" / "agentickit"
        self.assertIn("=== 'ADHOC') ? 'BUGS'", (root / "dashboard" / "index.html").read_text(encoding="utf-8"))
        self.assertIn('{"epic_title": "Bugs"} if str(b.get("epic") or "") == "BUGS"', (root / "daemon.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
