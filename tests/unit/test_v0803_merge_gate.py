"""v0.80.3 (audit R4): what may merge — strict verdicts, the checked commit, holds beat the timer, one decision."""
from __future__ import annotations

import inspect
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from _support import KitRepo, commit, git, tempdir

from agentickit import merges as MG
from agentickit import prflow
from agentickit.merges import _ledger_verdicts, _line_verdict

DOCS = {"docs/notes.md": "just docs\n"}
LEDGER = ["- code | PASS | {sha} | go test ./... green", "- review | PASS | {sha} | reviewer read the diff"]


class Verdicts(unittest.TestCase):
    def test_the_verdict_place_decides(self):
        self.assertEqual(_line_verdict("- code | FAIL | abc1234 | 3 passed, 1 failed"), "fail")
        self.assertEqual(_line_verdict("- code | PASS | abc1234 | kit pre-merge checks: tests (0 failed)"), "pass")
        self.assertEqual(_line_verdict("- review | BLOCKED | abc1234 | password check bypass"), "fail")
        self.assertEqual(_line_verdict("- review | CHANGES | abc1234 | see findings"), "fail")
        self.assertEqual(_line_verdict("- 2026-11-10 qa: PASS abc1234 (kit pipeline)"), "pass")
        self.assertEqual(_line_verdict("- 2026-11-10 security: FAIL abc1234 (kit pipeline)"), "fail")
        self.assertEqual(_line_verdict("the bypass passed review"), "")

    def test_a_pass_needs_its_commit(self):
        self.assertEqual(_line_verdict("- code | PASS |  | kit pre-merge checks: tests"), "")
        self.assertEqual(_line_verdict("- review | PASS | looks fine to me"), "")
        self.assertEqual(_line_verdict("- review: PASS"), "")
        self.assertEqual(_line_verdict("- review | FAIL |  | no commit needed to fail"), "fail")

    def test_fail_text_with_the_word_pass_is_not_a_pass(self):
        v = _ledger_verdicts(["- code | FAIL | abc1234 | 12 passed, 2 failed", "- review | PASS | abc1234 | ok"], security_required=False)
        self.assertFalse(v["passed"]["code"]); self.assertIn("code", v["open_fail"]); self.assertTrue(v["passed"]["review"])
        v = _ledger_verdicts(["- code | FAIL | abc1234 | red", "- code | PASS | def5678 | green now"], security_required=False)
        self.assertTrue(v["passed"]["code"]); self.assertNotIn("code", v["open_fail"])


class Gate(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()

    def tearDown(self):
        self.kit.close(); self._tmp.cleanup()

    def _pending(self, auto=False):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=auto)
        k.work(DOCS, LEDGER)
        task = k.complete()
        gid = (k.log.get_task(task.id).artifacts["result"]["merge"]).get("gate")
        return k, gid

    def test_branch_moved_after_the_checks_is_not_merged(self):
        k, gid = self._pending()
        self.assertEqual(k.merges.meta[gid]["sha"], git(k.repo, "rev-parse", k.branch))
        commit(k.wt, "sneaked in after the checks", {"docs/late.md": "x\n"})
        r = k.merges.decide(gid, True)
        self.assertEqual(r["status"], "pending"); self.assertIn("moved", r["error"])
        self.assertFalse(k.merged())
        self.assertEqual(k.gates.get(gid)["status"], "pending")                     # waits again, with fresh checks
        self.assertEqual(k.merges.meta[gid]["sha"], git(k.repo, "rev-parse", k.branch))
        self.assertNotIn(str(k.repo), [d for d, g in k.merges.locks.items() if g == gid])

    def test_approve_once_and_no_reject_after_merge(self):
        k, gid = self._pending()
        out = []
        ts = [threading.Thread(target=lambda: out.append(k.merges.decide(gid, True))) for _ in range(2)]
        [t.start() for t in ts]; [t.join(60) for t in ts]
        self.assertEqual(sorted(r["ok"] for r in out), [False, True])
        self.assertEqual(len([e for e in k.log.list_events_of_type(["merge.completed"], limit=20)]), 1)
        r = k.merges.decide(gid, False, "changed my mind")
        self.assertFalse(r["ok"]); self.assertIn("roll the ticket back", r["error"])
        self.assertTrue(k.merged())

    def test_reject_blocks_the_ticket_with_the_reason(self):
        from _support import board_status
        k, gid = self._pending()
        self.assertEqual(k.merges.decide(gid, False)["status"], "rejected")          # v0.80.15: no note → parked; a note → sent back
        self.assertEqual(board_status(k.repo, k.ticket), "blocked")
        ev = [e for e in k.log.list_events_of_type(["run.result"], limit=20) if (e.data or {}).get("outcome") == "blocked"]
        self.assertTrue(ev and "rejected by you" in ev[-1].data["reason"])

    def test_the_timer_never_passes_a_hold(self):
        k, gid = self._pending()
        m = k.merges.meta[gid]
        held = [{"id": "policy", "ok": False, "detail": "policy: needs your merge — billing/"}]
        with mock.patch.object(k.merges, "_checks", return_value=held), mock.patch.object(k.merges, "_details", return_value={}):
            r = k.merges.pass_check(gid)
        self.assertEqual((r["status"], r["held"]), ("pending", "policy"))
        self.assertGreater(m["pass_at"], time.time() + 500); self.assertFalse(k.merged())
        auto = [{"id": "autonomy", "ok": True, "warn": True, "hold": True, "detail": "L1"}]
        with mock.patch.object(k.merges, "_checks", return_value=auto), mock.patch.object(k.merges, "_details", return_value={}):
            self.assertEqual(k.merges.pass_check(gid)["held"], "autonomy")
        with mock.patch.object(k.merges, "_checks", return_value=[{"id": "pipeline", "ok": True, "detail": "ok"}]), \
                mock.patch.object(k.merges, "_details", return_value={}):
            r = k.merges.pass_check(gid)                                            # a clean gate still passes its window
        self.assertEqual(r["status"], "merged"); self.assertTrue(k.merged())

    def test_landing_is_handled_once_on_auto_merge(self):
        self.kit = k = KitRepo(Path(self._tmp.name), auto_merge=True)
        calls = []
        real = k.runner._after_landed
        k.runner._after_landed = lambda *a, **kw: (calls.append(a[0]), real(*a, **kw))[1]
        k.work(DOCS, LEDGER)
        k.complete()
        self.assertTrue(k.merged()); self.assertEqual(calls, [k.ticket])
        self.assertEqual(len([e for e in k.log.list_events_of_type(["run.result"], limit=20) if (e.data or {}).get("outcome") == "complete"]), 1)


class BlockMeansBlock(unittest.TestCase):
    def test_unreadable_rows(self):
        mc = MG.MergeCoordinator.__new__(MG.MergeCoordinator)
        mc.workdir = Path(".")
        with mock.patch("agentickit.testguard.settings", return_value="block"):
            r = mc._unread_row("testguard", "tests", RuntimeError("boom"))
        self.assertEqual((r["ok"], r["hold"]), (False, True)); self.assertIn("could not be read", r["detail"])
        with mock.patch("agentickit.testguard.settings", return_value="warn"):
            r = mc._unread_row("testguard", "tests", RuntimeError("boom"))
        self.assertEqual((r["ok"], r["hold"], r["warn"]), (True, False, True))
        with mock.patch("agentickit.testguard.settings", return_value="off"):
            self.assertIsNone(mc._unread_row("testguard", "tests", RuntimeError("boom")))
        src = inspect.getsource(MG.MergeCoordinator._checks)
        self.assertIn("policy could not be read", src); self.assertIn("the autonomy tier could not be read", src)


class PrFlow(unittest.TestCase):
    def _w(self):
        import tempfile
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        return w

    def test_no_check_yet_is_not_green(self):
        w = self._w()
        prflow.update(w, "E1-T1", number=7, branch="afk/E1-T1", status="open", opened=time.time(), last="")
        e = prflow.load(w)["E1-T1"]; e["ticket"] = "E1-T1"
        with mock.patch.object(prflow, "poll", return_value={"state": "green", "checks": 0}), mock.patch.object(prflow, "merge") as mg:
            a = prflow.step(w, e)
            self.assertEqual(a["do"], "wait"); self.assertIn("no CI check", a["detail"]); mg.assert_not_called()
        e["opened"] = time.time() - prflow.CI_GRACE_S - 5
        with mock.patch.object(prflow, "poll", return_value={"state": "green", "checks": 0}), \
                mock.patch.object(prflow, "merge", return_value={"ok": True, "commit": "abc"}):
            self.assertEqual(prflow.step(w, e)["do"], "landed")                     # a repo with no CI at all still lands
        self.assertEqual(prflow.classify({"state": "OPEN", "mergeable": "MERGEABLE", "statusCheckRollup": [{"name": "ci", "conclusion": "SUCCESS"}]}),
                         {"state": "green", "checks": 1})

    def test_the_kits_gate_holds_the_pr_merge(self):
        w = self._w()
        prflow.update(w, "E1-T1", number=7, branch="afk/E1-T1", status="open", opened=0, last="")
        e = prflow.load(w)["E1-T1"]; e["ticket"] = "E1-T1"
        with mock.patch.object(prflow, "poll", return_value={"state": "green", "checks": 2}), mock.patch.object(prflow, "merge") as mg:
            a = prflow.step(w, e, may_merge=lambda t, b: (False, "policy: needs your merge — billing/"))
            self.assertEqual((a["do"], a["held"], a["first"]), ("wait", True, True)); mg.assert_not_called()
            e2 = prflow.load(w)["E1-T1"]; e2["ticket"] = "E1-T1"
            self.assertFalse(prflow.step(w, e2, may_merge=lambda t, b: (False, "policy: needs your merge — billing/"))["first"])
            a = prflow.step(w, e2, may_merge=lambda t, b: (_ for _ in ()).throw(RuntimeError("x")))
            self.assertEqual(a["do"], "wait"); self.assertIn("could not be checked", a["detail"])

    def test_merge_kit_line_and_landed_event(self):
        self.assertEqual(prflow.ticket_mode("  merge: kit\n"), "kit")
        w = self._w(); (w / ".agentickit" / "config.yaml").write_text("pr:\n  enabled: true\n", encoding="utf-8")
        self.assertFalse(prflow.use_pr(w, "merge: kit"))
        from agentickit import native
        src = inspect.getsource(native.NativeRunner.pr_watch_once)
        self.assertIn("EventType.merge_completed", src); self.assertIn("may_merge=self._pr_gate", src)


class Misc(unittest.TestCase):
    def test_checks_rerun_uses_the_tickets_folder(self):
        from agentickit import daemon, worktrees
        src = inspect.getsource(daemon)
        self.assertIn("checks_runner.run_pre_merge(task_id, ticket, str(where), branch", src)
        self.assertNotIn("checks_runner.run_pre_merge(task_id, ticket, str(orch.workdir), branch", src)
        with tempdir() as d:
            k = KitRepo(Path(d))
            try:
                self.assertIsNone(worktrees.ticket_dir(k.repo, "E9-T1", k.branch, ""))     # no kit worktree for it: never main
                wt = k.repo / worktrees.WT_ROOT / "ticket-e9-t2"
                git(k.repo, "worktree", "add", "-q", "-b", "afk/E9-T2", str(wt), "dev")
                self.assertEqual(worktrees.ticket_dir(k.repo, "E9-T2"), wt)
                self.assertIsNone(worktrees.ticket_dir(k.repo, "E9-T2", "afk/other"))
            finally:
                k.close()

    def test_no_checks_configured_is_said_not_waited_on(self):
        from agentickit import native
        src = inspect.getsource(native.NativeRunner._kit_complete)
        self.assertIn("no checks configured (checks.pre_merge is empty)", src)
        self.assertIn("the branch moved during the review", inspect.getsource(native.NativeRunner._auto_stages))

    def test_decide_runs_off_the_event_loop_and_rollback_withdraws(self):
        from agentickit import daemon
        src = inspect.getsource(daemon)
        self.assertIn("asyncio.to_thread(merges.decide, gid", src)
        self.assertIn('merges.withdraw(_g["id"], how="rolled back")', src)


if __name__ == "__main__":
    unittest.main()
