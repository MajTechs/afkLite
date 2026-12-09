"""v0.82.1: a ticket's worktree that git can't create (Windows' 260-character path limit on a deep repo) is retried with
core.longpaths, and when it still fails the run stops with git's message instead of running in the main checkout, where
the guard held every write (three runs in a row burned on a deep repo)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentickit import worktrees as W
from _support import git


def _repo(d):
    w = Path(d)
    git(w, "init", "-q", "-b", "main")
    (w / "a.txt").write_text("a\n", encoding="utf-8")
    git(w, "add", "-A")
    git(w, "commit", "-qm", "base")
    return w


class Longpaths(unittest.TestCase):
    def test_failure_raises_with_gits_message(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            real = W._run

            def fake(cmd, cwd):
                if cmd[:3] == ["git", "worktree", "add"]:
                    return 128, "error: unable to create file x/y: Filename too long\nfatal: Could not reset index file"
                return real(cmd, cwd)
            with mock.patch.object(W, "_run", side_effect=fake), mock.patch.object(W, "_windows", return_value=False):
                with self.assertRaises(W.WorktreeError) as cm:
                    W.ensure_worktree(w, "ticket-E1-T1")
            self.assertIn("Filename too long", str(cm.exception))

    def test_windows_retries_with_core_longpaths(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            real = W._run
            calls = []

            def fake(cmd, cwd):
                calls.append(cmd)
                if cmd[:3] == ["git", "worktree", "add"] and not any("longpaths" in " ".join(c) for c in calls[:-1]):
                    return 128, "error: unable to create file x: Filename too long"
                return real(cmd, cwd)
            with mock.patch.object(W, "_run", side_effect=fake), mock.patch.object(W, "_windows", return_value=True):
                wt = W.ensure_worktree(w, "ticket-E1-T1")
            self.assertTrue((wt / "a.txt").exists())
            self.assertEqual(git(w, "config", "core.longpaths").strip(), "true")

    def test_normal_repo_unchanged(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            wt = W.ensure_worktree(w, "ticket-E1-T2")
            self.assertTrue((wt / "a.txt").exists())
            self.assertEqual(W.ensure_worktree(w, "ticket-E1-T2"), wt)


if __name__ == "__main__":
    unittest.main()
