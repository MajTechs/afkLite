"""Change 2: in kit merge mode the kit runs the missing review / security stage itself
(checks.auto_stages), with the agent runner faked."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import KitRepo, board_status, tempdir

from agentickit import native
from agentickit.merges import _ledger_verdicts

HANDLER = {"backend/internal/handler/health.go": "package handler\n\nfunc Health() {}\n"}
DOCS = {"docs/notes.md": "just docs\n"}
SELF_CHECK_LEDGER = ["- code | PASS | {sha} | go test ./... green",
                     "- review | PASS | {sha} | self-check: manager read the diff"]


class AutoStageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()

    def tearDown(self):
        self.kit.close()
        self._tmp.cleanup()

    def make(self, **kw) -> KitRepo:
        self.kit = KitRepo(Path(self._tmp.name), **kw)
        return self.kit

    def test_missing_security_and_self_check_review_are_run_then_merged(self):
        kit = self.make()
        sha = kit.work(HANDLER, SELF_CHECK_LEDGER)
        task = kit.complete()
        self.assertEqual(sorted(c["agent"] for c in kit.calls), ["reviewer", "security-auditor"])
        for c in kit.calls:
            self.assertIn(f"git diff dev...{kit.branch}", c["prompt"])
            self.assertEqual(Path(c["cwd"]), kit.wt)
            self.assertEqual(c["ticket"], "E9-T1")
        self.assertIn("backend/internal/handler/health.go", next(
            c["prompt"] for c in kit.calls if c["agent"] == "security-auditor"))
        led = kit.ledger()
        self.assertIn(f"- review | PASS | {sha[:7]} | kit auto-stage: reviewer", led)
        self.assertIn(f"- security | PASS | {sha[:7]} | kit auto-stage: security-auditor", led)
        self.assertEqual(kit.merges.pipeline_check("E9-T1", True), (True, ""))
        res = task.artifacts["result"]
        self.assertEqual(res["outcome"], "complete")
        self.assertEqual(res["merge"]["how"], "kit")
        self.assertTrue(kit.merged())
        self.assertEqual(board_status(kit.repo, "E9-T1"), "done")

    def test_fail_hands_off_with_findings_in_the_brief_and_does_not_merge(self):
        kit = self.make()
        sha = kit.work(HANDLER, SELF_CHECK_LEDGER)
        kit.verdicts["security-auditor"] = (
            "NEEDS HUMAN: [MAJOR] password compared with == (backend/internal/handler/health.go:3)\n"
            "FINAL: BLOCK auth bypass via the health route")
        task = kit.complete()
        led = kit.ledger()
        self.assertIn(f"- security | FAIL | {sha[:7]} | kit auto-stage: security-auditor findings "
                      f"in the ticket brief", led)
        # the FAIL line must not read as a PASS ("password"/"bypass" stay out of the ledger)
        ok, why = kit.merges.pipeline_check("E9-T1", True)
        self.assertFalse(ok)
        self.assertIn("unresolved security", why)
        brief = (kit.repo / ".brain" / "briefs" / "E9-T1.md").read_text(encoding="utf-8")
        self.assertIn("Kit auto-stage FAIL", brief)
        self.assertIn("password compared with ==", brief)
        self.assertIn(f"git diff dev...{kit.branch}", brief)
        res = task.artifacts["result"]
        self.assertEqual(res["outcome"], "handoff")
        self.assertIn("kit auto-stage FAIL: security (security-auditor)", res["reason"])
        self.assertFalse(kit.merged())
        self.assertEqual(board_status(kit.repo, "E9-T1"), "handoff")
        self.assertEqual(kit.gates.all(), [], "no merge gate on a FAIL")

    def test_reviewer_rework_is_a_fail(self):
        kit = self.make()
        kit.work(DOCS, ["- code | PASS | {sha} | tests green"])
        kit.verdicts["reviewer"] = "BLOCKER: null deref\nFINAL: REWORK 1 blocker, 0 major"
        task = kit.complete()
        self.assertEqual([c["agent"] for c in kit.calls], ["reviewer"])   # security not required
        self.assertEqual(task.artifacts["result"]["outcome"], "handoff")
        self.assertFalse(kit.merged())

    def test_nothing_missing_dispatches_nothing(self):
        kit = self.make()
        kit.work(DOCS, ["- code | PASS | {sha} | tests green",
                        "- review | PASS | {sha} | no blocker/major"])
        task = kit.complete()
        self.assertEqual(kit.calls, [])
        self.assertEqual(task.artifacts["result"]["outcome"], "complete")
        self.assertTrue(kit.merged())

    def test_no_verdict_records_nothing_and_leaves_the_gate_pending(self):
        kit = self.make()
        kit.work(HANDLER, SELF_CHECK_LEDGER)
        kit.verdicts["security-auditor"] = RuntimeError("claude exited 1")
        task = kit.complete()
        led = kit.ledger()
        self.assertIn("- review | PASS |", led)
        self.assertNotIn("- security |", led)
        merge = task.artifacts["result"]["merge"]
        self.assertEqual(merge.get("pending"), "gate")
        self.assertFalse(kit.merged())
        stages = {s["stage"]: s for s in task.artifacts["auto_stages"]}
        self.assertIsNone(stages["security"]["verdict"])
        self.assertIn("claude exited 1", stages["security"]["error"])

    def test_auto_stages_off(self):
        kit = self.make(extra="checks:\n  auto_stages: false\n")
        kit.work(HANDLER, SELF_CHECK_LEDGER)
        task = kit.complete()
        self.assertEqual(kit.calls, [])
        self.assertEqual(task.artifacts["result"]["merge"].get("pending"), "gate")


class VerdictParsingTests(unittest.TestCase):
    def test_final_lines(self):
        v = native._stage_verdict
        self.assertEqual(v("x\nFINAL: PASS"), "PASS")
        self.assertEqual(v("**FINAL:** ACCEPTED"), "PASS")
        self.assertEqual(v("FINAL: CLEAN"), "PASS")
        self.assertEqual(v("FINAL: BLOCK 2 majors"), "FAIL")
        self.assertEqual(v("- FINAL: REWORK 1 blocker, 0 major"), "FAIL")
        self.assertEqual(v("FINAL: ISSUES see above"), "FAIL")
        self.assertEqual(v("FINAL: PASS\nre-checked\nFINAL: BLOCK late find"), "FAIL")   # last wins
        self.assertIsNone(v("looks fine to me"))
        self.assertIsNone(v(""))

    def test_self_check_review_does_not_count(self):
        v = _ledger_verdicts(["- review | PASS | abc1234 | self-check (no reviewer)"])
        self.assertTrue(v["passed"]["review"])
        self.assertTrue(v["review_self_check"])
        v = _ledger_verdicts(["- review | PASS | abc1234 | self-check",
                              "- review | PASS | abc1234 | reviewer: no blockers"])
        self.assertFalse(v["review_self_check"])
        v = _ledger_verdicts(["- review | PASS | abc1234 | reviewer ok",
                              "- review | FAIL | def5678 | rework",
                              "- review | PASS | def5678 | self check"])
        self.assertTrue(v["review_self_check"])


if __name__ == "__main__":
    unittest.main()
