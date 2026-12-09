"""v0.58.2: a review PASS survives commits that only add notes / ledger lines, and a verdict a run writes in its
worktree reaches the gates without a branch commit (seen live: recording the PASS on the branch moved HEAD, which
voided the PASS, until the handoff cap parked the ticket)."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import KitRepo, commit, git, tempdir, write

from agentickit.donegate import DoneGate
from agentickit.native import sync_run_ledger
from agentickit.resultblock import reviewed_commits

LEDGER = ".brain/runs/E9-T1.md"


class LedgerCommits(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.k = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.k.close()
        self._tmp.cleanup()

    def _gate(self, head: str) -> tuple[str, str, list]:
        k = self.k
        k.fleet.start("t1", "backend", str(k.wt))
        k.fleet.update("t1", current_ticket=k.ticket)
        msg = (f"Done.\n\nRESULT: COMPLETE\nTICKET: {k.ticket}\nBRANCH: {k.branch}\nCOMMIT: {head}\nSUMMARY: unit")
        return DoneGate(k.repo, k.log, k.fleet).evaluate_complete("t1", msg)

    def _reviewed(self) -> str:
        sha = commit(self.k.wt, "E9-T1: the data", {"data/rows.json": "[1]\n"})
        write(self.k.repo / LEDGER, f"- code | PASS | {sha[:7]} | tests green\n- review | PASS | {sha[:7]} | reviewer read the diff\n")
        return sha

    def test_ledger_only_commits_after_a_pass_keep_the_gate_green(self):
        k = self.k
        x = self._reviewed()
        y = commit(k.wt, "ledger: review PASS", {LEDGER: f"- review | PASS | {x[:7]} | recorded on the branch\n"})
        z = commit(k.wt, "notes", {".brain/reports/E9-T1/01.md": "report\n",
                                   ".brain/wiki/epics/E9/followups.md": "- later\n"})
        self.assertEqual(reviewed_commits(k.wt, z)[:3], [z, y, x])
        dec, why, checks = self._gate(z)
        self.assertEqual(dec, "allow", why)
        self.assertIn(f"given for {x[:12]}", next(c for c in checks if c["id"] == "review")["detail"])

    def test_a_code_commit_after_the_pass_needs_a_new_verdict(self):
        k = self.k
        x = self._reviewed()
        code = commit(k.wt, "more code", {"src/app.py": "print(1)\n"})
        dec, why, _ = self._gate(code)
        self.assertEqual(dec, "block")
        self.assertIn("no review PASS", why)
        y = commit(k.wt, "ledger only", {LEDGER: "- note\n"})               # notes on top of unreviewed code
        self.assertNotIn(x, reviewed_commits(k.wt, y))
        dec, why, _ = self._gate(y)
        self.assertEqual(dec, "block")
        self.assertIn("no review PASS", why)
        # a commit that edits data next to a ledger line is code too
        z = commit(k.wt, "mixed", {LEDGER: "- more\n", "data/rows.json": "[2]\n"})
        self.assertEqual(reviewed_commits(k.wt, z), [z])

    def test_verdict_in_the_worktree_reaches_both_gates_without_a_branch_commit(self):
        k = self.k
        sha = commit(k.wt, "E9-T1: docs", {"docs/notes.md": "just docs\n"})
        k.sha = sha
        # the run writes its verdicts at the ledger's relative path inside its worktree; nothing in the main checkout
        write(k.wt / LEDGER, f"- code | PASS | {sha[:7]} | go test ./... green\n"
                             f"- review | PASS | {sha[:7]} | reviewer read the diff\n")
        self.assertFalse((k.repo / LEDGER).exists())
        dec, why, _ = self._gate(sha)
        self.assertEqual(dec, "allow", why)                                  # done-gate reads the run's copy
        self.assertEqual(git(k.wt, "rev-parse", "HEAD"), sha)                # no commit was needed
        task = k.complete()                                                  # the kit's post-run: sync, checks, merge
        self.assertTrue(k.merged(), (k.log.get_task(task.id).artifacts or {}).get("result"))
        self.assertIn("reviewer read the diff", k.ledger())                  # copied into the main checkout's ledger
        self.assertEqual([c["agent"] for c in k.calls if c["agent"] == "reviewer"], [])   # no extra review run

    def test_agent_config_after_the_pass_needs_a_new_verdict(self):
        k = self.k
        x = self._reviewed()
        y = commit(k.wt, "hooks", {".claude/settings.json": "{}\n"})       # changes how agents run: not a note
        self.assertEqual(reviewed_commits(k.wt, y), [y])
        dec, why, _ = self._gate(y)
        self.assertEqual(dec, "block")

    def test_sync_copies_only_missing_lines(self):
        k = self.k
        write(k.repo / LEDGER, "- a\n- b\n")
        write(k.wt / LEDGER, "- a\n- b\n- c\n")
        self.assertEqual(sync_run_ledger(k.repo, k.wt, k.ticket), 1)
        self.assertEqual(sync_run_ledger(k.repo, k.wt, k.ticket), 0)
        self.assertEqual((k.repo / LEDGER).read_text(encoding="utf-8"), "- a\n- b\n- c\n")
        self.assertEqual(sync_run_ledger(k.repo, k.repo, k.ticket), 0)       # a run in the main checkout: nothing


if __name__ == "__main__":
    unittest.main()
