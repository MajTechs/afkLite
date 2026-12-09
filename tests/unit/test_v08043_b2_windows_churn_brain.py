"""v0.80.43 (issue #1 items 2, 3, 7, 15): Git Bash drive paths on Windows, tool "errors" that aren't, `.brain` in
worktrees, and what to do when a kill by name is refused."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from _support import write

from agentickit import fsutil, provision
from agentickit.stuck import StuckDetector, benign_error

ROOT = Path(__file__).resolve().parents[2]


class WinPath(unittest.TestCase):
    def test_drive_forms(self):
        f = lambda x: fsutil.win_path(x, nt=True)   # noqa: E731
        self.assertEqual(f("/cygdrive/d/work/wt/x.log"), "D:/work/wt/x.log")
        self.assertEqual(f("/d/work/wt/x.log"), "D:/work/wt/x.log")
        self.assertEqual(f("/c"), "C:/")
        self.assertEqual(f("'/cygdrive/c/Users/a b/x'"), "C:/Users/a b/x")
        for same in ("D:/x", "relative/x", "/usr/bin/bash", "/tmp/x", "~/x"):
            self.assertEqual(f(same), same)

    def test_nothing_changes_off_windows(self):
        self.assertEqual(fsutil.win_path("/d/x", nt=False), "/d/x")

    def test_used_by_the_guard_and_firewall(self):
        h = (ROOT / "src/agentickit/hooks.py").read_text(encoding="utf-8")
        self.assertIn("fp_ = _wp(str(fp))", h)                          # Edit / Write target
        self.assertIn('d = _wp(m[-1].strip', h)                          # cd target
        self.assertIn('_g = _wp(gm[-1].strip', h)                        # git -C target
        self.assertIn("return win_path(t)", (ROOT / "src/agentickit/firewall.py").read_text(encoding="utf-8"))


class Benign(unittest.TestCase):
    GHOST = "/usr/bin/bash: line 1: /c/Users/u/AppData/Local/Temp/claude-9fd7-cwd: No such file or directory"

    def test_cwd_ghost_with_output_is_a_result(self):
        self.assertTrue(benign_error("Bash", {"command": "ls src"}, "a.py\nb.py\n" + self.GHOST + "\nExit code 1"))
        self.assertFalse(benign_error("Bash", {"command": "ls src"}, self.GHOST + "\nExit code 1"))   # nothing else came out

    def test_search_exit_1(self):
        self.assertTrue(benign_error("Bash", {"command": "grep -rn foo src"}, "Exit code 1"))
        self.assertTrue(benign_error("Bash", {"command": "git diff --stat main | head"}, "x | 2 +-\nExit code 1"))
        self.assertFalse(benign_error("Bash", {"command": "grep -rn foo src"}, "Exit code 2\ngrep: src: No such file"))
        self.assertFalse(benign_error("Bash", {"command": "go test ./..."}, "FAIL x\nExit code 1"))   # a real failure
        self.assertFalse(benign_error("Read", {"file_path": "x"}, "Exit code 1"))

    def test_benign_errors_dont_trip_same_error(self):
        d = StuckDetector({"same_action_error": 3, "same_action_result": 0})
        for _ in range(5):
            self.assertIsNone(d.on_tool_result("Bash", {"command": "grep -rn foo src"}, "Exit code 1", True))
        d2 = StuckDetector({"same_action_error": 3})
        with self.assertRaises(Exception) as cm:                         # a real repeated error still trips
            for _ in range(3):
                d2.on_tool_result("Bash", {"command": "go build ./..."}, "x.go:3: undefined: y\nExit code 1", True)
        self.assertIn("same action and error", str(cm.exception))


@unittest.skipIf(not shutil.which("git"), "needs git")
class Brain(unittest.TestCase):
    def _repo(self, ignore: bool, track: bool = False) -> tuple[Path, Path]:
        d = Path(tempfile.mkdtemp())
        main, wt = d / "main", d / "wt"
        main.mkdir()
        subprocess.run(["git", "init", "-q", str(main)], check=True)
        write(main / ".brain/wiki/index.md", "# index\n")
        if ignore:
            write(main / ".gitignore", ".brain/\n")
        write(main / "README.md", "x\n")
        subprocess.run(["git", "-C", str(main), "add", "-A"] + (["-f", ".brain"] if track else []), check=True)
        subprocess.run(["git", "-C", str(main), "-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "init"], check=True)
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(wt)], check=True)
        return main, wt

    def test_ignored_brain_is_linked(self):
        main, wt = self._repo(ignore=True)
        self.assertIn("linked .brain", provision.link_brain(main, wt))
        self.assertEqual((wt / ".brain/wiki/index.md").read_text(encoding="utf-8"), "# index\n")
        self.assertTrue(provision.is_link(wt / ".brain"))
        self.assertEqual(provision.link_brain(main, wt), "")           # once
        self.assertIn(".brain", provision.unlink_links(wt))             # removing the worktree never walks into it
        self.assertTrue((main / ".brain/wiki/index.md").exists())

    def test_tracked_or_unignored_brain_is_left_alone(self):
        main, wt = self._repo(ignore=False, track=True)
        self.assertEqual(provision.link_brain(main, wt), "")
        self.assertFalse(provision.is_link(wt / ".brain"))
        main2, wt2 = self._repo(ignore=False)
        subprocess.run(["git", "-C", str(main2), "rm", "-rq", "--cached", ".brain"], check=False)
        self.assertEqual(provision.link_brain(main2, wt2), "")

    def test_scaffold_epic(self):
        d = Path(tempfile.mkdtemp())
        write(d / "BACKLOG.md", "# b\n\n## E7 — epic\n- E7-T1 | todo | P1 | thing | deps: -\n")
        self.assertIn("followups.md", provision.scaffold_epic(d, "E7-T1"))
        self.assertTrue((d / ".brain/wiki/epics/E7/followups.md").exists())
        self.assertEqual(provision.scaffold_epic(d, "E7-T1"), "")

    def test_runner_links_in_any_mode(self):
        n = (ROOT / "src/agentickit/native.py").read_text(encoding="utf-8")
        self.assertIn("_prov.link_brain, self.workdir, Path(cwd)", n)
        self.assertIn("_sce, self.workdir, ticket_id", n)


class KillHint(unittest.TestCase):
    def test_kill_by_name_says_what_to_do(self):
        from agentickit import hooks
        w = Path(tempfile.mkdtemp())
        dec, why = hooks.guard("t1", {"tool_name": "Bash", "tool_input": {"command": "taskkill //IM vctip.exe //F"}},
                               {"cwd": str(w)}, w, [])
        self.assertEqual(dec, "deny")
        self.assertIn("FINAL: BLOCKED TOOLCHAIN", why)
        self.assertIn("checks.before", why)


if __name__ == "__main__":
    unittest.main()
