"""Change 4: merge detection by kit records + branch ancestry, not by commit-message grep."""
from __future__ import annotations

import json
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from _support import OLD_DATE, commit, git, init_repo, tempdir, write

from agentickit import native
from agentickit.merges import history_landed


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MergeLandedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.repo = init_repo(Path(self._tmp.name) / "repo")
        # the run "started" after the seed commit
        self.since = _now()
        time.sleep(1.1)                      # git dates have 1 s resolution

    def tearDown(self):
        self._tmp.cleanup()

    def landed(self, ticket, branch=None, since=None):
        return native._merge_landed(self.repo, ticket, since or self.since, branch=branch,
                                    integration="dev")

    def _branch_with_work(self, branch, ticket, merge=False, message=None):
        git(self.repo, "checkout", "-q", "-b", branch, "dev")
        commit(self.repo, f"{ticket}: work on {branch}")
        git(self.repo, "checkout", "-q", "dev")
        if merge:
            git(self.repo, "merge", "--no-ff", "-q", branch, "-m",
                message or f"Merge branch '{branch}' into dev — {ticket}: title")

    # --- the field false positive ---
    def test_backlog_commit_mentioning_two_tickets_is_not_a_merge(self):
        """A plain commit on the integration branch that names E5-T1 and E5-T2 (the backlog
        edit that marked both done) is not a merge of either ticket."""
        self._branch_with_work("afk/E5-T1", "E5-T1")          # real work, NOT merged
        commit(self.repo, "backlog: plan E5-T1 and E5-T2 (follow-ups)", {"BACKLOG.txt": "x\n"})
        self.assertFalse(self.landed("E5-T1"))
        self.assertFalse(self.landed("E5-T2"))                       # no branch at all
        # the old grep (§33 --no-merges fallback) WOULD have matched this commit
        hits = git(self.repo, "log", "dev", "--no-merges", "--fixed-strings",
                   "--grep=E5-T2", f"--since={self.since}", "--format=%H")
        self.assertTrue(hits, "fixture should reproduce the old false positive")

    def test_no_ff_merge_of_the_ticket_branch_is_detected(self):
        self._branch_with_work("afk/E5-T3", "E5-T3", merge=True)
        self.assertTrue(self.landed("E5-T3"))

    def test_result_branch_is_authoritative(self):
        self._branch_with_work("feature/uptime", "E5-T4", merge=True)
        self.assertTrue(self.landed("E5-T4", branch="feature/uptime"))
        self._branch_with_work("feature/other", "E5-T5")              # unmerged
        self.assertFalse(self.landed("E5-T5", branch="feature/other"))

    def test_unmerged_default_branch_beats_a_mentioning_merge_commit(self):
        """AgenticKit/<ticket> exists and is not merged -> not merged, even when another
        ticket's merge commit names this ticket in its subject."""
        self._branch_with_work("afk/E5-T6", "E5-T6")
        self._branch_with_work("afk/E5-T7", "E5-T7", merge=True,
                               message="Merge branch 'afk/E5-T7' into dev — E5-T7: follow-up to E5-T6")
        self.assertFalse(self.landed("E5-T6"))
        self.assertTrue(self.landed("E5-T7"))

    def test_empty_branch_cut_from_the_integration_tip_is_not_merged(self):
        """A branch with no commits of its own sits on the integration line; even when that
        tip's subject names the ticket, it predates the run, so it is not this run's merge."""
        commit(self.repo, "backlog: add E5-T8", {"BACKLOG.txt": "y\n"}, date=OLD_DATE)
        git(self.repo, "branch", "afk/E5-T8", "dev")
        self.assertFalse(self.landed("E5-T8"))

    def test_fast_forward_merge_made_during_the_run_is_detected(self):
        git(self.repo, "checkout", "-q", "-b", "afk/E5-T9", "dev")
        commit(self.repo, "E5-T9: fast-forwarded work")
        git(self.repo, "checkout", "-q", "dev")
        git(self.repo, "merge", "--ff-only", "-q", "afk/E5-T9")
        self.assertTrue(self.landed("E5-T9"))

    # --- last-resort grep: merge commits only, merged branch must name the ticket ---
    def test_grep_fallback_needs_a_merge_commit_naming_the_ticket(self):
        """No ticket branch to check (deleted after merging): a merge commit since the run
        started whose merged branch names the ticket still counts."""
        self._branch_with_work("e5-t10/uptime", "E5-T10", merge=True,
                               message="Merge branch 'e5-t10/uptime' into dev")
        git(self.repo, "branch", "-D", "e5-t10/uptime")
        self.assertTrue(self.landed("E5-T10"))              # case-insensitive branch name
        self.assertFalse(self.landed("E5-T1"))              # E5-T10 is not E5-T1
        self.assertFalse(self.landed("E5-T10", since=_later()))  # older than the run

    def test_grep_fallback_reads_the_kit_merge_message(self):
        self._branch_with_work("feature/probe", "E5-T16", merge=True,
                               message="Merge branch 'feature/probe' into dev — E5-T16: probe")
        git(self.repo, "branch", "-D", "feature/probe")
        self.assertTrue(self.landed("E5-T16"))
        self.assertFalse(self.landed("E5-T17"))

    def test_plain_commit_naming_the_ticket_never_counts_without_a_branch(self):
        commit(self.repo, "E5-T18: squash-like commit straight on dev")
        self.assertFalse(self.landed("E5-T18"))

    def test_slice_suffix_is_not_the_epic(self):
        self._branch_with_work("afk/E5-T11.2", "E5-T11.2", merge=True)
        git(self.repo, "branch", "-D", "afk/E5-T11.2")
        self.assertFalse(self.landed("E5-T11"))
        self.assertTrue(self.landed("E5-T11.2"))

    # --- the kit's own merge record ---
    def test_merge_history_record_is_preferred(self):
        self._branch_with_work("afk/E5-T12", "E5-T12", merge=True)
        git(self.repo, "branch", "-D", "afk/E5-T12")
        git(self.repo, "commit", "-q", "--amend", "-m", "Merge (renamed, names nothing)")
        merge_commit = git(self.repo, "rev-parse", "HEAD")
        rows = [
            {"id": "h1", "gate": "g0001", "time": _now(), "decided": _now(), "finished": _now(),
             "ticket": "E5-T12", "kind": "integration", "into": "dev", "how": "auto",
             "result": {"commit": merge_commit[:12], "moved": True}},
            {"id": "h2", "gate": "g0002", "time": _now(), "finished": _now(), "ticket": "E5-T13",
             "kind": "sync", "into": "afk/E5-T13", "result": {"commit": merge_commit[:12], "moved": True}},
        ]
        write(self.repo / ".agentickit" / "merge_history.jsonl", "\n".join(json.dumps(r) for r in rows) + "\n")
        self.assertIsNotNone(history_landed(self.repo, "E5-T12", self.since, "dev"))
        self.assertTrue(self.landed("E5-T12"))
        self.assertIsNone(history_landed(self.repo, "E5-T13", self.since, "dev"))   # sync merge
        self.assertFalse(self.landed("E5-T13"))
        self.assertIsNone(history_landed(self.repo, "E5-T12", _later(), "dev"))      # before the run

    def test_history_commit_no_longer_on_the_integration_branch_does_not_count(self):
        rows = [{"id": "h1", "time": _now(), "finished": _now(), "ticket": "E5-T14",
                 "kind": "integration", "into": "dev",
                 "result": {"commit": "0123456789ab", "moved": True}}]
        write(self.repo / ".agentickit" / "merge_history.jsonl", json.dumps(rows[0]) + "\n")
        self.assertIsNone(history_landed(self.repo, "E5-T14", self.since, "dev"))

    def test_integration_branch_read_from_config(self):
        write(self.repo / ".agentickit" / "config.yaml", "git:\n  integration_branch: dev\n")
        self._branch_with_work("afk/E5-T15", "E5-T15", merge=True)
        git(self.repo, "checkout", "-q", "-b", "elsewhere", "dev~1")   # main checkout off dev
        self.assertTrue(native._merge_landed(self.repo, "E5-T15", self.since))


def _later() -> str:
    from datetime import timedelta
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


if __name__ == "__main__":
    unittest.main()
