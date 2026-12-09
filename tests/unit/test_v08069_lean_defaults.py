"""v0.80.69 the kit's own share of a ticket's cost, cut by default: no tier stays with the manager, the coder writes the
tests QA finds missing (no test-writer stage), language checks ride in the code review, a security review only on listed
paths / the built-in sensitive names / risk words, the standard reviewer on sonnet, long command output capped, re-reads
refused — and two fixes seen live: a plan reading from before a window's reset no longer pauses the
queue, and a killed run's cost and each turn's output tokens are recorded."""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _support import FakeLog, init_repo, git

from agentickit import model_routing as MR
from agentickit import pipeline as PL
from agentickit import plan as PLAN
from agentickit import security as SEC
from agentickit.config_file import DEFAULT_SECURITY_GLOBS, security_settings, load_config

NOPLAN = {"available": False}


def _w(cfg: str = "") -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class Defaults(unittest.TestCase):
    def test_pipeline(self):
        s = PL.settings(_w())
        self.assertEqual((s["manager_tiers"], s["gap_tests"], s["language_lens_sessions"]), ([], "coder", False))
        self.assertTrue(PL.applies(_w(), "E1-T1", "full", "kit")[0])

    def test_worktree_and_lean(self):
        from agentickit import pool
        from agentickit.plugins.lean_context.services import settings as lean
        w = _w()
        self.assertEqual(pool.settings(w)["mode"], "fresh")                     # the default stays; reused is a choice
        self.assertEqual((lean(w)["repeat_reads"], lean(w)["cap_output_chars"]), ("block", 8000))
        self.assertEqual(pool.settings(_w("worktree:\n  mode: reused\n"))["mode"], "reused")

    def test_a_ticket_started_in_its_own_worktree_finishes_there(self):
        from agentickit import pool, holds
        from agentickit.worktrees import ensure_worktree
        w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        (w / ".agentickit").mkdir(exist_ok=True)
        self.assertIsNone(pool.own_fresh(w, "E1-T1"))
        wt = ensure_worktree(w, "ticket-E1-T1")
        self.assertEqual(pool.own_fresh(w, "E1-T1"), wt)
        import inspect
        from agentickit import native
        self.assertIn("_pool.own_fresh(self.workdir, ticket_id)", inspect.getsource(native))
        self.assertIn("pool.own_fresh(w, ticket)", inspect.getsource(holds))

    def test_schema_matches(self):
        from agentickit.settings_schema import FIELDS
        by = {f["path"]: f for f in FIELDS}
        self.assertEqual(by["pipeline.manager_tiers"]["default"], [])
        self.assertEqual(by["pipeline.gap_tests"]["default"], "coder")
        self.assertIs(by["pipeline.language_lens_sessions"]["default"], False)
        self.assertIs(by["security_default_globs"]["default"], True)
        self.assertEqual(by["worktree.mode"]["default"], "fresh")


class ReviewerOnSonnet(unittest.TestCase):
    def _table(self, v, reviewer="@heavy", coder="sonnet"):
        d = Path(tempfile.mkdtemp())
        p = d / ".agentickit" / "models.json"
        p.parent.mkdir(parents=True)
        t = json.loads(json.dumps(MR.DEFAULT_TABLE))
        t["v"] = v
        t["roles"]["reviewer"]["standard"] = reviewer
        t["roles"]["coder"]["standard"] = coder
        p.write_text(json.dumps(t))
        return d, p

    def test_default(self):
        self.assertEqual(MR.TABLE_VERSION, 25)
        self.assertEqual(MR.DEFAULT_TABLE["roles"]["reviewer"], {"light": "sonnet", "standard": "sonnet", "full": "@heavy"})

    def test_untouched_v24_moves(self):
        d, p = self._table(24)
        r = MR.resolve(d, "standard", plan_snapshot=NOPLAN)
        self.assertEqual(r["roles"]["reviewer"], "sonnet")
        self.assertEqual(MR.resolve(d, "full", plan_snapshot=NOPLAN)["roles"]["reviewer"], "opus")
        self.assertEqual(json.loads(p.read_text())["v"], 25)
        self.assertTrue((d / ".agentickit" / "models.v24.json").exists())

    def test_your_choice_stays_and_v24_coder_is_not_touched_again(self):
        d, p = self._table(24, reviewer="opus", coder="@heavy")     # coder put back on the heavy model after v24
        r = MR.resolve(d, "standard", plan_snapshot=NOPLAN)
        self.assertEqual((r["roles"]["reviewer"], r["roles"]["coder"]), ("opus", "opus"))

    def test_v23_takes_both(self):
        d, p = self._table(23, coder="@heavy")
        r = MR.resolve(d, "standard", plan_snapshot=NOPLAN)
        self.assertEqual((r["roles"]["reviewer"], r["roles"]["coder"]), ("sonnet", "sonnet"))


class SecurityOnlyWhereItMatters(unittest.TestCase):
    def test_builtin_paths(self):
        s = security_settings(_w())
        self.assertEqual((s["own_globs"], s["security_globs"]), (False, DEFAULT_SECURITY_GLOBS))
        for p in ("src/auth/login.ts", "app/services/payment_service.py", "db/migrations/0004_add.sql", ".env.local",
                  "Dockerfile", ".github/workflows/ci.yml", "api/middleware/cors.go", "lib/tokens.rb"):
            self.assertTrue(SEC.match_globs(p, s["security_globs"]), p)
        for p in ("src/ui/Button.tsx", "docs/readme.md", "game/level/loader.cpp", "tests/unit/test_cart.py"):
            self.assertFalse(SEC.match_globs(p, s["security_globs"]), p)

    def test_your_list_wins_and_the_old_behaviour_is_a_switch(self):
        s = security_settings(_w("security_globs: ['api/**']\n"))
        self.assertEqual((s["own_globs"], s["security_globs"]), (True, ["api/**"]))
        self.assertEqual(security_settings(_w("security_default_globs: false\n"))["security_globs"], [])
        self.assertEqual(security_settings(_w())["audit"]["surface_globs"], [])    # the weekly audit: your globs only

    def test_looked_at_again_once_there_is_a_diff(self):
        w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        (w / ".agentickit").mkdir()
        git(w, "checkout", "-q", "-b", "ticket")
        line = "not required (no matching paths)"
        self.assertEqual(PL.security_now(w, w, "main", line), line)
        (w / "src").mkdir(); (w / "src" / "auth_guard.py").write_text("x = 1\n", encoding="utf-8")
        git(w, "add", "-A"); git(w, "commit", "-qm", "guard")
        self.assertEqual(PL.security_now(w, w, "main", line), "REQUIRED (src/auth_guard.py)")
        self.assertEqual(PL.security_now(w, w, "main", "REQUIRED (x)"), "REQUIRED (x)")

    def test_risk_words(self):
        self.assertEqual(PL.risk_words("Add a refund button to the billing page"), ["billing", "refund"])
        self.assertEqual(PL.risk_words("Rename the level loader"), [])
        r = PL.risk(_w(), "E1-T1", "Fix the login redirect", "REQUIRED (risk words: login)")
        self.assertEqual(r, ["risky words: login"])                              # not also "touches security paths"

    def test_run_start_line_uses_the_ticket_text(self):
        import inspect
        from agentickit import native
        src = inspect.getsource(native)
        self.assertIn('"REQUIRED (risk words: "', src)
        self.assertIn("_plr.risk_words(_plr.own_ticket(self.workdir, ticket_id))", src)


class PipelineStages(unittest.TestCase):
    """The scripted pipeline of test_v028: which sessions a ticket pays for."""

    def test_the_coder_writes_the_missing_tests_and_nothing_reviews_them_again(self):
        import test_v028 as V
        with V._td() as d:
            w = init_repo(Path(d))
            r = V.Runner(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                             "security-auditor": ["FINAL: PASS"],
                             "qa": ["TEST-GAP: undo after reload — tests/store.test.js\nFINAL: PASSED"]})
            real, n = r._commit, []

            def commit(cwd, rel, msg):          # the coder's second commit is the tests QA asked for
                n.append(rel)
                return real(cwd, "tests/store.test.js" if len(n) == 2 else rel, msg)
            r._commit = commit
            out = asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, V.ROUTING, "## ticket E1-T1", "REQUIRED (src/)", "dev"))
            self.assertEqual(out["kind"], "result")
            self.assertNotIn("test-writer", r.calls)
            self.assertEqual((r.calls.count("coder"), r.calls.count("reviewer"), r.calls.count("security-auditor")), (2, 1, 1))
            self.assertIn("undo after reload", r.prompts["coder"][-1])
            self.assertIn("carried from", V._ledger(w))

    def test_gaps_off_are_notes(self):
        import test_v028 as V
        with V._td() as d:
            w = init_repo(Path(d)); V._cfg(w, "pipeline:\n  gap_tests: 'off'\n")
            out, r = V._run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                                "security-auditor": ["FINAL: PASS"], "qa": ["TEST-GAP: x\nFINAL: PASSED"]})
            self.assertEqual((out["kind"], r.calls.count("coder")), ("result", 1))
            self.assertIn("NOTE: test gap (not written", V._ledger(w))

    def test_language_checks_ride_in_the_code_review(self):
        import test_v028 as V
        with V._td() as d:
            w = init_repo(Path(d)); V._install_agents(w)
            out, r = V._run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                                "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertFalse([c for c in r.calls if c.startswith("lang-")])
            self.assertIn("## Also check (javascript)", r.prompts["reviewer"][0])

    def test_security_joins_once_the_diff_touches_a_listed_path(self):
        import test_v028 as V
        with V._td() as d:
            w = init_repo(Path(d))
            r = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                             "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            real = r._commit
            r._commit = lambda cwd, rel, msg: real(cwd, "src/auth/session.js", msg)      # the coder edits an auth file
            out = asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, V.ROUTING, "## ticket E1-T1",
                                     "not required (no matching paths)", "dev"))
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.calls.count("security-auditor"), 1)
            r2 = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
        with V._td() as d:
            w = init_repo(Path(d))
            r2 = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            out = asyncio.run(PL.run(r2, V._Task(), "E1-T1", w, {}, V.ROUTING, "## ticket E1-T1",
                                     "not required (no matching paths)", "dev"))
            self.assertEqual((out["kind"], r2.calls.count("security-auditor")), ("result", 0))


class CheckpointsFromCommits(unittest.TestCase):
    def test_resume_block_lists_the_branch_commits(self):
        from agentickit.native import branch_commits
        from agentickit.slices import ticket_package
        w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        (w / ".agentickit").mkdir(exist_ok=True)
        (w / ".agentickit" / "config.yaml").write_text("git:\n  integration_branch: main\n", encoding="utf-8")
        (w / "BACKLOG.md").write_text("## E1 — e\n- E1-T1 | todo | P1 | a | deps: -\n", encoding="utf-8")
        git(w, "checkout", "-q", "-b", "afk/E1-T1")
        for i, msg in enumerate(("feat: parser reads ranges", "test: range edge cases")):
            (w / f"f{i}.txt").write_text("x", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", msg)
        head = git(w, "rev-parse", "HEAD")
        got = branch_commits(w, head)
        self.assertEqual([c.split(" ", 1)[1] for c in got], ["test: range edge cases", "feat: parser reads ranges"])
        self.assertEqual(branch_commits(w, ""), [])
        text = ticket_package(w, "E1-T1", resume={"handoffs": 1, "cap": 3, "reason": "usage limit", "commit": head[:12],
                                                  "commits": got}, security_line="", merge_mode="kit")
        self.assertIn("Done so far (the ticket branch's commits, newest first):", text)
        self.assertIn("test: range edge cases", text)

    def test_the_coder_is_not_asked_for_a_checkpoint_call(self):
        root = Path(__file__).resolve().parents[2]
        md = (root / "claude_templates" / "agents" / "coder.md").read_text(encoding="utf-8")
        self.assertNotIn("afk_report.py checkpoint", md)
        self.assertIn("resumes from your", md)
        self.assertIn("needs-input", md)


class OutputCap(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_long_output_is_head_and_tail_with_the_file(self):
        from agentickit.plugins.lean_context.shorten import cap
        text = "\n".join(f"line {i} " + "x" * 60 for i in range(1000))
        short, full = cap(text, "find . -name '*.py' | xargs cat", self.d, 8000)
        self.assertLess(len(short), 9000)
        self.assertIn("line 0 ", short); self.assertIn("line 999 ", short); self.assertNotIn("line 500 ", short)
        self.assertIn("lines cut", short)
        self.assertEqual(Path(full).read_text(encoding="utf-8"), text)

    def test_left_alone(self):
        from agentickit.plugins.lean_context.shorten import cap
        big = "y" * 50000
        self.assertIsNone(cap("short", "ls", self.d, 8000))
        self.assertIsNone(cap("z\n" * 4500, "ls", self.d, 8000))                 # within a quarter over: not worth a file
        for cmd in ("git diff main..HEAD", "git -C wt show abc123", "cd x && git log -p", "git.exe diff"):
            self.assertIsNone(cap(big, cmd, self.d, 8000), cmd)
        self.assertIsNone(cap(big, "cat big.txt", self.d, 0))
        short, _ = cap(big, "cat big.txt", self.d, 8000)                          # one long line: cut by characters
        self.assertLess(len(short), 9000)

    def test_hook_reply(self):
        from agentickit.plugins.lean_context.services import shorten_reply
        text = "\n".join(f"row {i} " + "x" * 60 for i in range(1000))
        p = {"tool_name": "Bash", "tool_input": {"command": "python dump.py"},
             "tool_response": {"stdout": text, "stderr": "", "interrupted": False}}
        r = shorten_reply(self.d, p, None)
        self.assertIn("long output", r["stdout"])
        (self.d / ".agentickit").mkdir(exist_ok=True)
        (self.d / ".agentickit" / "config.yaml").write_text("lean:\n  cap_output_chars: 0\n", encoding="utf-8")
        self.assertIsNone(shorten_reply(self.d, p, None))


class PlanReadingFromBeforeTheReset(unittest.TestCase):
    def iso(self, s):
        return datetime.fromtimestamp(time.time() + s, timezone.utc).isoformat()

    def test_expired_window_counts_as_zero(self):
        now = time.time()
        ws = [{"key": "7d", "label": "Weekly", "pct": 97.0, "sev": "red", "resets_at": self.iso(-3600)},
              {"key": "5h", "label": "Session", "pct": 40.0, "sev": "ok", "resets_at": self.iso(3600)}]
        out, changed = PLAN.settle(ws, now - 86400)
        self.assertTrue(changed)
        self.assertEqual((out[0]["pct"], out[0]["sev"], out[0]["expired"], out[0]["resets_at"]), (0.0, "ok", True, None))
        self.assertEqual(out[1]["pct"], 40.0)
        self.assertEqual(ws[0]["pct"], 97.0)                                   # the cached reading is not changed

    def test_a_reading_after_the_reset_stands(self):
        ws = [{"key": "7d", "pct": 97.0, "resets_at": self.iso(-3600)}]
        self.assertEqual(PLAN.settle(ws, time.time() - 60), (ws, False))

    def test_a_runs_event_for_one_window_does_not_refresh_the_others(self):
        old = dict(PLAN._cache)
        try:
            PLAN._cache.update(at=time.time() - 232500, error=None, data={
                "windows": [{"key": "7d", "label": "Weekly", "pct": 97.0, "sev": "red", "resets_at": self.iso(-30000)}],
                "worst": {"key": "7d", "pct": 97.0}})
            with unittest.mock.patch.object(PLAN, "_save_shared", lambda *a, **k: None), \
                    unittest.mock.patch.object(PLAN, "_sample", lambda *a, **k: None), \
                    unittest.mock.patch.object(PLAN, "_rl_windows", lambda info: [("five_hour", 20.0, self.iso(9000))]):
                self.assertTrue(PLAN.observe({"rate_limit_info": {"x": 1}}))
            by = {w["key"]: w for w in PLAN.snapshot()["windows"]}
            self.assertEqual((by["5h"]["pct"], by["7d"]["pct"], by["7d"].get("expired")), (20.0, 0.0, True))
        finally:
            PLAN._cache.clear(); PLAN._cache.update(old)

    def test_snapshot_uses_it(self):
        old = dict(PLAN._cache)
        try:
            PLAN._cache.update(at=time.time() - 232500, error=None, data={
                "windows": [{"key": "7d", "label": "Weekly", "pct": 97.0, "sev": "red", "resets_at": self.iso(-30000)},
                            {"key": "5h", "label": "Session", "pct": 12.0, "sev": "ok", "resets_at": self.iso(-200000)}],
                "worst": {"key": "7d", "pct": 97.0}})
            s = PLAN.snapshot()
            self.assertEqual([w["pct"] for w in s["windows"]], [0.0, 0.0])
            self.assertEqual(s["worst"]["pct"], 0.0)
            self.assertTrue(s["stale"])
        finally:
            PLAN._cache.clear(); PLAN._cache.update(old)


class TurnsAndKilledRuns(unittest.TestCase):
    def runner(self):
        from agentickit.events import EventLog
        from agentickit.native import NativeRunner, FleetState
        w = Path(tempfile.mkdtemp())
        (w / ".agentickit").mkdir()
        fleet = FleetState()
        r = NativeRunner(EventLog(w / "e.db"), w, fleet)
        fleet.start("t1", "E1-T1: x", str(w))
        return r

    def block(self, mid, block, sess="s1", out=8):
        return {"type": "assistant", "session_id": sess, "message": {
            "id": mid, "model": "claude-sonnet-5-5", "content": [block],
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 0, "output_tokens": out}}}

    def turns(self, r):
        from agentickit.models import EventType
        return [e.data for e in r.log.events_for_task("t1", types=[EventType.agent_turn])]

    def test_output_is_what_the_model_wrote_and_logged_when_the_message_is_complete(self):
        r, su = self.runner(), {"in": 0, "out": 0, "cost": 0.0}
        r._accrue_usage("t1", self.block("m1", {"type": "thinking", "thinking": "t" * 700}), su)
        r._accrue_usage("t1", self.block("m1", {"type": "tool_use", "input": {"file_path": "a.py", "content": "c" * 2800}}), su)
        self.assertEqual(self.turns(r), [])                                     # m1 not complete yet
        r._accrue_usage("t1", self.block("m2", {"type": "text", "text": "done"}, sess="other"), su)
        self.assertEqual(self.turns(r), [])                                     # another session's turn doesn't close it
        r._accrue_usage("t1", self.block("m3", {"type": "text", "text": "ok"}), su)
        t = self.turns(r)
        self.assertEqual(len(t), 1)
        self.assertTrue(950 < t[0]["out"] < 1100 and t[0]["out_est"], t[0])     # ~3500 characters, not 8
        self.assertEqual((t[0]["cr"], t[0]["inst"]), (1000, "manager"))
        r._flush_turns("t1")
        self.assertEqual(len(self.turns(r)), 3)
        r._flush_turns("t1")
        self.assertEqual(len(self.turns(r)), 3)                                 # once each
        self.assertGreater(r.fleet.runs["t1"]["tokens_out"], 950)

    def test_reported_output_wins_when_larger(self):
        r, su = self.runner(), {"in": 0, "out": 0, "cost": 0.0}
        r._accrue_usage("t1", self.block("m1", {"type": "text", "text": "hi"}, out=420), su)
        r._flush_turns("t1")
        self.assertEqual((self.turns(r)[0]["out"], self.turns(r)[0]["out_est"]), (420, False))

    def test_killed_run_cost_is_the_estimate(self):
        import inspect
        from agentickit import native
        src = inspect.getsource(native.NativeRunner)
        self.assertIn('session_usage["cost_source"] = "estimate"', src)
        r = self.runner()
        s = native.NativeRunner._usage_summary(r, None, {"cost_est": 1.25, "agents": {}},
                                               {"tokens_in": 5, "tokens_out": 6, "cost_usd": 1.25}, 0)
        self.assertEqual((s["cost_usd"], s["cost_source"]), (1.25, "estimate"))
        s = native.NativeRunner._usage_summary(r, None, {"cost_est": 1.25, "agents": {}},
                                               {"tokens_in": 5, "tokens_out": 6, "cost_usd": 2.0}, 0)
        self.assertEqual(s["cost_source"], "claude")


if __name__ == "__main__":
    unittest.main()
