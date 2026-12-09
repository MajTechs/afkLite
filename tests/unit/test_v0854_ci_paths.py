"""v0.85.4 what a clean CI machine showed: no git identity, and Windows temp folders in their 8.3 short form
(C:/Users/RUNNER~1/...) that resolve to a different (long) path. A symlinked folder behaves the same way on any OS."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from _support import git


@unittest.skipIf(os.name == "nt", "symlinks need admin rights on Windows")
class ShortAndLongPaths(unittest.TestCase):
    def setUp(self):
        self.real = Path(tempfile.mkdtemp())
        self.link = Path(tempfile.mkdtemp()) / "short"
        self.link.symlink_to(self.real, target_is_directory=True)
        self.assertNotEqual(str(self.link), str(self.link.resolve()))

    def test_readiness_sees_a_file_of_the_project_under_its_other_name(self):
        from agentickit import readiness as RD
        self.assertEqual(RD.rules(self.link, f"Edit {self.link}/src/app.py")[0], "ready")
        self.assertEqual(RD.rules(self.link, f"Edit {self.real}/src/app.py")[0], "ready")

    def test_leftovers_found_when_the_process_started_in_the_other_name(self):
        try:
            import psutil  # noqa: F401
        except ImportError:
            self.skipTest("psutil not installed")
        from agentickit.leftovers import find_leftovers
        wt_real = self.real / ".agentickit" / "worktrees" / "ticket-x"
        wt_real.mkdir(parents=True)
        wt_link = self.link / ".agentickit" / "worktrees" / "ticket-x"
        a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=str(wt_link))
        try:
            time.sleep(0.5)
            self.assertIn(a.pid, [p.pid for p in find_leftovers(wt_link)])
            self.assertIn(a.pid, [p.pid for p in find_leftovers(wt_real)])
        finally:
            a.kill(); a.wait()


class NoGitIdentity(unittest.TestCase):
    def test_the_helper_commits_without_a_global_identity(self):
        d = Path(tempfile.mkdtemp())
        env = {"HOME": str(d), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            os.environ.pop(k, None)
        git(d, "init", "-q", "-b", "main", env=env)
        (d / "a.txt").write_text("a")
        git(d, "add", "-A", env=env)
        git(d, "commit", "-qm", "base", env=env)   # raised "Author identity unknown" before v0.85.4
        self.assertEqual(git(d, "log", "--format=%an", env=env), "kit-test")


if __name__ == "__main__":
    unittest.main()
