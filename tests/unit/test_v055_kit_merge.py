"""v0.55 kit merge fixes (seen live, 2026-10-28):
- a ticket branch that commits its own run ledger / follow-ups no longer collides with the kit's copy in the main
  checkout ("untracked working tree files would be overwritten"): both sides' lines are kept;
- a failed merge records git's reason (stderr), not an empty string;
- a merge git refuses because of the main checkout asks once (NEEDS YOU), it is not handed off 3 times.
"""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import KitRepo, board_status, git, tempdir, write

from agentickit.merges import merge_failure_kind
from agentickit.slices import SliceState
from agentickit.config_file import slices_settings

DOCS = {"docs/notes.md": "just docs\n"}
LEDGER = ["- code | PASS | {sha} | go test ./... green", "- review | PASS | {sha} | reviewer read the diff"]
FOLLOWUPS = ".brain/wiki/epics/E9/followups.md"


class KitMergeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.kit = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.kit.close()
        self._tmp.cleanup()

    def _result(self, task) -> dict:
        return self.kit.log.get_task(task.id).artifacts.get("result") or {}

    def _handoffs(self) -> int:
        return SliceState(self.kit.repo, self.kit.ticket, slices_settings(self.kit.repo)["state_dir"]).handoffs

    def test_branch_committing_ledger_and_followups_merges_and_keeps_both_sides(self):
        k = self.kit
        write(k.repo / FOLLOWUPS, "- kit: follow-up the kit wrote in the checkout\n")       # untracked, kit's copy
        k.work({**DOCS, ".brain/runs/E9-T1.md": "- coder: built it (agent's own ledger line)\n",
                FOLLOWUPS: "- coder: a follow-up from the branch\n"}, LEDGER)
        task = k.complete()
        self.assertTrue(k.merged(), self._result(task))
        self.assertEqual(self._result(task).get("outcome"), "complete")
        ledger = k.ledger()
        self.assertIn("agent's own ledger line", ledger)
        self.assertIn("go test ./... green", ledger)                       # the kit's verdict lines survived
        fu = (k.repo / FOLLOWUPS).read_text(encoding="utf-8")
        self.assertIn("a follow-up from the branch", fu)
        self.assertIn("follow-up the kit wrote", fu)
        # the union is in the merge commit itself, the checkout is clean, nothing left aside
        self.assertEqual(git(k.repo, "status", "--porcelain", "--", ".brain"), "")
        self.assertIn("go test ./... green", git(k.repo, "show", "HEAD:.brain/runs/E9-T1.md"))
        self.assertIn("Merge branch", git(k.repo, "log", "-1", "--format=%s"))
        self.assertFalse(any((k.repo / ".agentickit" / "merge-aside").glob("*/**/*.md")))

    def test_tracked_followups_with_local_kit_lines_merge(self):
        k = self.kit
        write(k.repo / FOLLOWUPS, "- first follow-up\n")
        git(k.repo, "add", FOLLOWUPS); git(k.repo, "commit", "-qm", "followups on dev")
        git(k.wt, "merge", "-q", "dev")
        write(k.repo / FOLLOWUPS, "- first follow-up\n- kit: added in the checkout during the run\n")   # local lines
        k.work({**DOCS, FOLLOWUPS: "- first follow-up\n- coder: added on the branch\n"}, LEDGER)
        task = k.complete()
        self.assertTrue(k.merged(), self._result(task))
        fu = git(k.repo, "show", f"HEAD:{FOLLOWUPS}")
        self.assertIn("added on the branch", fu)
        self.assertIn("added in the checkout during the run", fu)
        self.assertEqual(fu.count("- first follow-up"), 1)

    def test_refused_merge_records_git_reason_and_asks_once(self):
        k = self.kit
        k.work({"docs/new.md": "from the branch\n"}, LEDGER)
        write(k.repo / "docs" / "new.md", "the owner's untracked file\n")      # not kit-owned: never moved
        task = k.complete()
        self.assertFalse(k.merged())
        res = self._result(task)
        self.assertEqual(res.get("outcome"), "blocked", res)
        self.assertTrue(res.get("escalated"))
        self.assertIn("untracked working tree files would be overwritten", res.get("reason", ""))
        self.assertIn("not the ticket's code", res["questions"][0])
        self.assertIn(k.branch, res["questions"][0])
        self.assertEqual(res.get("branch"), k.branch)                      # checks/rerun can merge it again later
        self.assertEqual(self._handoffs(), 0)                              # not counted as a handoff
        self.assertEqual(board_status(k.repo, k.ticket), "blocked")
        hist = k.merges.history()[0]
        self.assertIn("would be overwritten", hist["result"]["error"])
        self.assertEqual(hist["result"]["failure"], "checkout")
        self.assertEqual((k.repo / "docs" / "new.md").read_text(encoding="utf-8"), "the owner's untracked file\n")

    def _lock_after_checks(self):
        """Another git process takes index.lock after the gate's checks passed, right before the merge (E21-T7)."""
        k = self.kit
        lock = Path(git(k.repo, "rev-parse", "--absolute-git-dir")) / "index.lock"
        orig = k.merges._aside_kit_files

        def aside(*a):
            lock.write_text("", encoding="utf-8")
            return orig(*a)
        k.merges._aside_kit_files = aside
        return lock

    def test_failed_merge_never_records_an_empty_reason(self):
        k = self.kit
        k.work(DOCS, LEDGER)
        lock = self._lock_after_checks()                                   # kept: the retry fails too
        try:
            task = k.complete()
        finally:
            lock.unlink(missing_ok=True)
        res = self._result(task)
        self.assertEqual(res.get("outcome"), "blocked", res)
        self.assertIn("index.lock", res.get("reason", ""))
        self.assertIn("index.lock", k.merges.history()[0]["result"]["error"])

    def test_index_lock_released_during_the_retry_merges(self):
        from unittest import mock
        k = self.kit
        k.work(DOCS, LEDGER)
        lock = self._lock_after_checks()
        with mock.patch("agentickit.merges.time.sleep", lambda s: lock.unlink(missing_ok=True)):
            task = k.complete()
        self.assertTrue(k.merged(), self._result(task))

    def test_a_gate_that_lands_later_follows_the_same_rules(self):
        k = self.kit
        from agentickit.models import Task
        task = Task(title=f"{k.ticket}: t", initial_agent="manager", initial_prompt="p")
        k.log.upsert_task(task)
        k.runner.kit_merge_landed(k.ticket, "failed", None,
                                  "error: The following untracked working tree files would be overwritten by merge:\n\tx",
                                  task.id)
        self.assertEqual(self._handoffs(), 0)
        self.assertEqual(board_status(k.repo, k.ticket), "blocked")
        k.runner.kit_merge_landed(k.ticket, "failed", None, "CONFLICT (content): Merge conflict in a.go\n"
                                  "Automatic merge failed; fix conflicts and then commit the result.", task.id)
        self.assertEqual(self._handoffs(), 1)                               # a conflict is the branch's to fix
        self.assertEqual(board_status(k.repo, k.ticket), "handoff")


class FailureKind(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(merge_failure_kind("CONFLICT (content): Merge conflict in a.go"), "conflict")
        self.assertEqual(merge_failure_kind("error: Your local changes to the following files would be overwritten"), "checkout")
        self.assertEqual(merge_failure_kind("fatal: Unable to create '.git/index.lock': File exists."), "checkout")
        self.assertEqual(merge_failure_kind(""), "checkout")


if __name__ == "__main__":
    unittest.main()


class LockWording(unittest.TestCase):
    def test_every_git_wording_of_a_held_index_lock(self):
        from agentickit.merges import _LOCK_RE
        for m in ("fatal: Unable to create '/r/.git/index.lock': File exists.", "error: Unable to write index.",
                  "fatal: unable to write .git/index", "fatal: unable to write new index file", "fatal: unable to write C:\\r\\.git\\index"):
            self.assertTrue(_LOCK_RE.search(m), m)
        self.assertFalse(_LOCK_RE.search("CONFLICT (content): Merge conflict in index.ts"))


class PartialMerge(unittest.TestCase):
    def test_undo_what_a_lock_failed_merge_wrote_but_never_your_changes(self):
        """git 2.5x writes the branch's files, then fails on the index lock with no MERGE_HEAD: the retry met
        'untracked working tree files would be overwritten' (seen on the preview's CI)."""
        import subprocess, tempfile
        from pathlib import Path
        from agentickit.merges import MergeCoordinator as MergeController
        r = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (r / "a.txt").write_text("1\n"); (r / "mine.txt").write_text("1\n"); g("add", "-A"); g("commit", "-qm", "b")
        g("checkout", "-qb", "feat"); (r / "docs").mkdir(); (r / "docs" / "notes.md").write_text("n\n")
        (r / "a.txt").write_text("2\n"); (r / "mine.txt").write_text("2\n"); g("add", "-A"); g("commit", "-qm", "f")
        g("checkout", "-q", "main")
        (r / "mine.txt").write_text("my edit\n")                       # yours, dirty before the merge
        before = MergeController._branch_paths_state(str(r), "feat")
        (r / "docs").mkdir(); (r / "docs" / "notes.md").write_text("n\n"); (r / "a.txt").write_text("2\n")   # what git wrote
        done = MergeController._undo_partial_merge(str(r), "feat", before)
        self.assertEqual(sorted(done), ["a.txt", "docs/notes.md"])
        self.assertFalse((r / "docs" / "notes.md").exists())
        self.assertEqual((r / "a.txt").read_text(), "1\n")
        self.assertEqual((r / "mine.txt").read_text(), "my edit\n")
