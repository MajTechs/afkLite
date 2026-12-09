"""v0.73.15: a pre-merge check that rewrites tracked files (next build → tsconfig.json) or generates new ones
(next-env.d.ts) leaves the worktree as it found it — it used to fail the done-gate with "uncommitted file(s)"."""
import asyncio
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from _support import FakeLog

from agentickit.checks import ChecksRunner


class Clean(unittest.TestCase):
    def test_restores_and_removes_what_checks_changed(self):
        w = Path(tempfile.mkdtemp())
        g = lambda *a: subprocess.run(["git", "-C", str(w), *a], capture_output=True, text=True)  # noqa: E731
        g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
        (w / "tsconfig.json").write_text('{"a": 1}\n', encoding="utf-8")
        (w / "mine.txt").write_text("v1\n", encoding="utf-8")
        (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
        g("add", "-A"); g("commit", "-qm", "b")
        (w / "mine.txt").write_text("my uncommitted edit\n", encoding="utf-8")       # dirty BEFORE the checks: kept
        script = w / "_chk.py"
        script.write_text("import pathlib\npathlib.Path('tsconfig.json').write_text('{\"a\": 2}\\n')\n"
                          "pathlib.Path('next-env.d.ts').write_text('x')\n", encoding="utf-8")
        g("add", "_chk.py"); g("commit", "-qm", "s")
        (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"checks": {"pre_merge": [
            {"name": "build", "cmd": f'"{sys.executable}" _chk.py'}]}}), encoding="utf-8")
        r = asyncio.run(ChecksRunner(FakeLog(), w).run_pre_merge("t1", "E1-T1", str(w), "b"))
        self.assertTrue(r["ok"], r)
        self.assertEqual((w / "tsconfig.json").read_text(encoding="utf-8"), '{"a": 1}\n')
        self.assertFalse((w / "next-env.d.ts").exists())
        self.assertEqual((w / "mine.txt").read_text(encoding="utf-8"), "my uncommitted edit\n")


if __name__ == "__main__":
    unittest.main()
