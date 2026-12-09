"""v0.80.72 two things the kit counted wrong. Claude Code's result reports a session's running total, and the kit added
every stage's report — a resumed session (rework, a continued coder, QA's missing tests) was counted again each time.
And a later run's reviews read the whole ticket again, though the ledger shows the commit each review already passed."""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from _support import init_repo, git

from agentickit import pipeline as PL

import test_v028 as V
import test_v08070_rerun as R


def _runner():
    from agentickit.events import EventLog
    from agentickit.native import NativeRunner, FleetState
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    return NativeRunner(EventLog(w / "e.db"), w, FleetState()), w


def _result(sid, total, cr=0, cw=0, out=3, model="claude-sonnet-5-5"):
    return {"type": "result", "session_id": sid, "total_cost_usd": total,
            "usage": {"input_tokens": 2, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw, "output_tokens": out,
                      "cache_creation": {"ephemeral_1h_input_tokens": cw, "ephemeral_5m_input_tokens": 0}},
            "modelUsage": {model: {"costUSD": total}}}


class CostOfACall(unittest.TestCase):
    def test_a_resumed_session_costs_only_its_increase(self):
        r, w = _runner()
        # the three calls measured on one session
        self.assertAlmostEqual(r._call_cost(_result("s1", 0.0973137)), 0.0973137)
        self.assertAlmostEqual(r._call_cost(_result("s1", 0.1921157), True), 0.094802)
        self.assertAlmostEqual(r._call_cost(_result("s1", 0.212138), True), 0.0200223, places=5)
        self.assertAlmostEqual(r._call_cost(_result("s2", 0.05)), 0.05)           # another session: its own total

    def test_remembered_across_a_restart(self):
        r, w = _runner()
        r._call_cost(_result("s1", 0.10))
        from agentickit.native import NativeRunner, FleetState
        from agentickit.events import EventLog
        r2 = NativeRunner(EventLog(w / "e2.db"), w, FleetState())
        self.assertAlmostEqual(r2._call_cost(_result("s1", 0.13), True), 0.03)

    def test_resumed_with_no_earlier_report_is_priced_from_its_own_tokens(self):
        r, w = _runner()
        c = r._call_cost(_result("old", 0.50, cr=40203, cw=3992), True)            # the total carries the earlier calls
        self.assertAlmostEqual(c, (40203 * 0.1 + 3992 * 4.0 + 2 * 2.0 + 3 * 10.0) / 1e6, places=5)
        self.assertLess(c, 0.05)
        self.assertAlmostEqual(r._call_cost(_result("new", 0.50, cr=1, cw=1)), 0.50)   # a first call: its report stands

    def test_another_tools_stage_is_left_alone(self):
        r, w = _runner()
        e = dict(_result("c1", 0.02), billing="plan")
        self.assertEqual((r._call_cost(e), r._call_cost(e, True)), (0.02, 0.02))

    def test_both_result_paths_use_it(self):
        import inspect
        from agentickit import native
        src = inspect.getsource(native.NativeRunner)
        self.assertEqual(src.count("self._call_cost(evt"), 2)
        self.assertNotIn('session_usage["cost"] + result_cost(evt)', src)


class LedgerPass(unittest.TestCase):
    def test_last_pass_line_and_only_commits_still_in_the_branch(self):
        w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        a = git(w, "rev-parse", "HEAD")
        PL.ledger_append(w, "E1-T1", [f"review+acceptance: PASS {a[:12]} (kit pipeline)", "qa: FAIL x",
                                      f"security: PASS {a[:12]} (lean)", "review+acceptance: PASS 0000000000ab (kit pipeline)"])
        self.assertEqual(PL.ledger_pass(w, "E1-T1", ["security"], w), a)
        self.assertEqual(PL.ledger_pass(w, "E1-T1", ["qa"], w), "")
        self.assertEqual(PL.ledger_pass(w, "E1-T1", ["review+acceptance"], w), "")      # that commit isn't in the branch
        self.assertEqual(PL.ledger_pass(w, "E1-T2", ["security"], w), "")
        (w / "x").write_text("1"); git(w, "add", "-A"); git(w, "commit", "-qm", "more")
        self.assertEqual(PL.ledger_pass(w, "E1-T1", ["security"], w), a)                # an ancestor still counts


class LaterRunReviews(unittest.TestCase):
    def go(self, w, r, sec="not required (no matching paths)"):
        with unittest.mock.patch("agentickit.pausenow.session_exists", lambda sid: True), \
                unittest.mock.patch.object(PL, "ticket_sig", lambda *a, **k: "same"):
            return asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, V.ROUTING, "## ticket E1-T1", sec, "dev"))

    def setup_rerun(self, d, passed: bool):
        w = init_repo(Path(d)); git(w, "checkout", "-q", "-b", "afk/E1-T1")
        (w / "src").mkdir(); (w / "src" / "a.js").write_text("1"); git(w, "add", "-A"); git(w, "commit", "-qm", "first run's work")
        first = git(w, "rev-parse", "HEAD")
        if passed:
            PL.ledger_append(w, "E1-T1", [f"review+acceptance: PASS {first[:12]} (kit pipeline)", f"qa: PASS {first[:12]} (kit pipeline)"])
        PL.kept_save(w, "E1-T1", sig="same", coder={"sid": "s", "cwd": str(w), "at": time.time(), "ctx": 1000, "head": first})
        return w, first

    def test_a_review_that_passed_reads_only_what_came_after(self):
        with V._td() as d:
            w, first = self.setup_rerun(d, passed=True)
            r = R.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["FINAL: PASS"]})
            out = self.go(w, r)
            self.assertIn("RESULT: COMPLETE", out["text"])
            p = r.prompts["reviewer"][0]
            self.assertIn("DELTA CHECK", p)
            self.assertIn(f"git diff {first[:12]}..", p)
            self.assertNotIn("qa", r.calls)                                       # QA passed in the earlier run

    def test_one_that_never_passed_reads_the_whole_ticket(self):
        with V._td() as d:
            w, first = self.setup_rerun(d, passed=False)
            r = R.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            out = self.go(w, r)
            self.assertIn("RESULT: COMPLETE", out["text"])
            p = r.prompts["reviewer"][0]
            self.assertIn("## Your stage: review", p)
            self.assertIn(git(w, "merge-base", "HEAD", "dev")[:12], p)
            self.assertIn("qa", r.calls)


class MergeModeDefault(unittest.TestCase):
    def w(self, cfg="", db=0):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
        if db:
            (w / ".agentickit" / "events.db").write_bytes(b"x" * db)
        return w

    def test_default_is_kit_and_your_choice_stays(self):
        from agentickit.config_file import merge_mode
        from agentickit.settings_schema import FIELDS
        self.assertEqual(merge_mode(self.w()), "kit")
        self.assertEqual(merge_mode(self.w("git:\n  merge_mode: agent\n")), "agent")
        self.assertEqual({f["path"]: f for f in FIELDS}["git.merge_mode"]["default"], "kit")

    def test_one_notice_for_a_project_that_moved(self):
        from agentickit.config_file import default_moved
        w = self.w(db=300_000)                                   # ran before, never set the mode
        self.assertTrue(default_moved(w)); self.assertFalse(default_moved(w))
        self.assertFalse(default_moved(self.w("git:\n  merge_mode: agent\n", db=300_000)))   # set by you
        self.assertFalse(default_moved(self.w("git:\n  merge_mode: kit\n", db=300_000)))
        self.assertFalse(default_moved(self.w()))                # a new project
        import inspect
        from agentickit import daemon
        self.assertIn("Merge mode is now kit", inspect.getsource(daemon))


class SkillNames(unittest.TestCase):
    def test_the_skill_a_stage_loads_is_recorded_by_name(self):
        from agentickit.native import _tool_detail, FleetState
        self.assertEqual(_tool_detail("Skill", {"skill": "adr-writing"}), "adr-writing")
        f = FleetState(); f.start("t1", "E1-T1: x", ".")
        f.agent_activity("t1", "architect", "Skill", _tool_detail("Skill", {"skill": "adr-writing"}))
        self.assertEqual(f.runs["t1"]["agents"]["architect"]["skills"], ["adr-writing"])


if __name__ == "__main__":
    unittest.main()
