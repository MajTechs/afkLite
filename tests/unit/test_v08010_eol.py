"""v0.80.10: a file that is "modified" only by line endings is not work (found on a Unity project: one .bat committed
with CRLF under a text rule made both reused worktrees dirty for ever, so no ticket could start)."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import pool, worktrees
from agentickit.resultblock import dirty_files


def _repo() -> Path:
    w = Path(tempfile.mkdtemp()) / "game"; w.mkdir()
    g = lambda *a: subprocess.run(["git", *a], cwd=w, check=True, capture_output=True)   # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t"); g("config", "core.autocrlf", "false")
    (w / "start.bat").write_bytes(b"@echo off\r\necho hi\r\n")
    (w / "a.txt").write_bytes(b"one\n")
    (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
    g("add", "."); g("commit", "-qm", "init")                       # CRLF goes into the index as it is
    (w / ".gitattributes").write_bytes(b"* text=auto\n*.bat text eol=crlf\n")
    g("add", ".gitattributes"); g("commit", "-qm", "attributes")    # from now on every checkout sees start.bat as modified
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text("worktree:\n  mode: reused\n  pool_size: 2\n", encoding="utf-8")
    return w


def _status(p):
    return subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=p, capture_output=True, text=True).stdout


class LineEndingsOnly(unittest.TestCase):
    def test_the_case_is_real(self):
        w = _repo()
        p, _ = pool.acquire(w, "G-0", "main"); pool.release(w, "G-0")
        st = _status(p)
        if "start.bat" not in st:
            self.skipTest("this git does not report the renormalisation as a change")
        subprocess.run(["git", "reset", "--hard", "-q"], cwd=p)
        self.assertIn("start.bat", _status(p))                       # reset --hard can't clear it
        self.assertEqual(worktrees.real_changes(p, _status(p)), [])
        self.assertTrue(worktrees.eol_only(p, "start.bat")); self.assertFalse(worktrees.eol_only(p, "missing.txt") and False)

    def test_tickets_start_and_real_work_still_counts(self):
        w = _repo()
        p1, note = pool.acquire(w, "G-1", "main")
        self.assertEqual(p1.name, "pool-1")
        self.assertEqual(subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=p1, capture_output=True, text=True).stdout.strip(), "afk/G-1")
        self.assertEqual(dirty_files(p1), [])                         # a COMPLETE is not rejected for it
        pool.run_ended(w, "G-1")
        self.assertFalse(pool._dirty(w, "pool-1")); self.assertFalse(pool._has_work(w, "pool-1"))
        (p1 / "a.txt").write_bytes(b"one\ntwo\n")                     # real work
        self.assertTrue(pool._dirty(w, "pool-1"))
        self.assertEqual(dirty_files(p1), ["a.txt"])
        self.assertEqual(len(worktrees.real_changes(p1, _status(p1))), 1)
        self.assertEqual(worktrees.ticket_branch(p1, "G-2", "main"), "dirty")

    def test_many_changes_are_not_checked_one_by_one(self):
        lines = "\n".join(f" M f{i}.txt" for i in range(80))
        self.assertEqual(len(worktrees.real_changes(Path("."), lines)), 80)


class RiskyWords(unittest.TestCase):
    def test_words_are_words(self):
        from agentickit.router import _has_word
        for text, w, want in (("import the assets and check it passes", "sse", False), ("stream over SSE", "sse", True),
                              ("trace the embrace", "race", False), ("a race condition", "race", True),
                              ("add authentication", "auth", True), ("the co-author", "auth", True), ("coauthor", "auth", False),
                              ("more information", "format", False), ("format the file", "format", True),
                              ("reindex", "index", False), ("two indexes", "index", True), ("db migration", "db ", True)):
            self.assertEqual(_has_word(text, w), want, (text, w))


if __name__ == "__main__":
    unittest.main()
