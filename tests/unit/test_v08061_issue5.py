"""v0.80.61 preview issue #5 (Windows, unattended runs): a read-only Grep of the project stalled an overnight run on a
permission card; Claude Code's temp folder on an 8.3 short path or inside the project."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentickit.hooks import read_inside_project as R


class ReadsNeedNoOne(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        self.wt = self.w / ".agentickit" / "worktrees" / "ticket-e1-t1"
        (self.wt / "src").mkdir(parents=True)
        (self.w / "src").mkdir()
        (self.w / ".agentickit" / "worktrees" / "ticket-e1-t2").mkdir(parents=True)

    def test_main_checkout_and_own_worktree(self):
        cwd = str(self.wt)
        self.assertTrue(R("Grep", {"pattern": "foo", "path": str(self.w / "src")}, cwd, self.w))
        self.assertTrue(R("Grep", {"pattern": "foo", "path": str(self.w)}, cwd, self.w))
        self.assertTrue(R("Read", {"file_path": str(self.w / "BACKLOG.md")}, cwd, self.w))
        self.assertTrue(R("Glob", {"pattern": "**/*.py"}, cwd, self.w))                       # no path: the cwd
        self.assertTrue(R("Glob", {"pattern": str(self.w / "src") + "/**/*.py"}, cwd, self.w))
        self.assertTrue(R("Read", {"file_path": "src/a.py"}, str(self.wt / "src"), self.w))   # relative to a subfolder
        self.assertTrue(R("LS", {"path": str(self.wt / "src")}, cwd, self.w))

    def test_not_outside_not_kit_state_not_secrets_not_writes(self):
        cwd = str(self.wt)
        self.assertFalse(R("Grep", {"pattern": "x", "path": str(self.w.parent)}, cwd, self.w))
        self.assertFalse(R("Read", {"file_path": str(Path.home() / ".ssh" / "id_rsa")}, cwd, self.w))
        self.assertFalse(R("Read", {"file_path": str(self.w / ".agentickit" / "secrets.env")}, cwd, self.w))
        self.assertFalse(R("Read", {"file_path": str(self.wt / ".agentickit" / "secrets.env")}, cwd, self.w))
        self.assertFalse(R("Read", {"file_path": str(self.w / ".agentickit" / "config.yaml")}, cwd, self.w))
        self.assertFalse(R("Grep", {"pattern": "x", "path": str(self.w / ".agentickit" / "worktrees" / "ticket-e1-t2")}, cwd, self.w))
        self.assertFalse(R("Read", {"file_path": str(self.w / "src" / ".." / ".." / "x")}, cwd, self.w))
        self.assertFalse(R("Edit", {"file_path": str(self.w / "src" / "a.py")}, cwd, self.w))
        self.assertFalse(R("Bash", {"command": "cat src/a.py"}, cwd, self.w))
        self.assertFalse(R("Glob", {"pattern": str(self.w.parent) + "/**/*.py"}, cwd, self.w))

    def test_daemon_uses_it_before_the_card(self):
        import inspect
        from agentickit import daemon
        src = inspect.getsource(daemon)
        i, j = src.index("_hooks.read_inside_project("), src.index('cid = f"perm-{task_id[:8]}')
        self.assertLess(i, j)


class WindowsTemp(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        self.longs = {r"C:\Users\FIRSTN~1\AppData\Local\Temp": r"C:\Users\First Name\AppData\Local\Temp"}
        self.lp = lambda p: self.longs.get(str(p), str(p))

    def test_short_name_gets_its_long_form(self):
        from agentickit.config_file import win_tmpdir
        env = {"TEMP": r"C:\Users\FIRSTN~1\AppData\Local\Temp"}
        self.assertEqual(win_tmpdir(self.w, env, self.lp), r"C:\Users\First Name\AppData\Local\Temp")

    def test_normal_temp_left_alone(self):
        from agentickit.config_file import win_tmpdir
        self.assertEqual(win_tmpdir(self.w, {"TEMP": r"C:\Temp"}, self.lp), "")
        self.assertEqual(win_tmpdir(self.w, {}, self.lp), "")

    def test_temp_inside_the_project_moves_out(self):
        from agentickit.config_file import win_tmpdir
        env = {"TEMP": str(self.w / ".agentickit" / "tmp"), "LOCALAPPDATA": str(Path(tempfile.gettempdir()) / "la")}
        self.assertEqual(win_tmpdir(self.w, env, self.lp), str(Path(env["LOCALAPPDATA"]) / "Temp"))
        self.assertEqual(win_tmpdir(self.w, {"TEMP": str(self.w / "tmp")}, self.lp), "")   # nowhere better to go: leave it

    def test_only_on_windows_and_yours_wins(self):
        import inspect
        from agentickit import config_file
        src = inspect.getsource(config_file.claude_env)
        self.assertIn('"CLAUDE_CODE_TMPDIR" not in out and not os.environ.get("CLAUDE_CODE_TMPDIR")', src)
        self.assertLess(src.index('os.name == "nt"'), src.index("win_tmpdir("))


if __name__ == "__main__":
    unittest.main()
