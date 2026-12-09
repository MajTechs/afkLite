"""v0.54 G4: project rules as diff checks, worktree environment provisioning."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from agentickit import provision as PV, rulechecks as RC

from _support import init_repo, git

DOC = """# Rules
- Never call `eval(` anywhere.
- Don't use `console.log` in src/ — use the logger.
- No `print(` in `app/`
- Use `pathlib` for paths.
- afk-check: forbid `/password\\s*=\\s*['"]/` in src/** — no literal passwords
```
- never `rm -rf` in examples (inside a code block: ignored)
```
"""


class Rules(unittest.TestCase):
    def test_extract(self):
        rs = RC.extract(DOC, "CLAUDE.md")
        by = {r["pattern"]: r for r in rs}
        self.assertIn("eval(", by); self.assertEqual(by["eval("]["glob"], "")
        self.assertEqual(by["console.log"]["glob"], "src/")
        self.assertEqual(by["print("]["glob"], "app/")
        self.assertNotIn("pathlib", by)            # not a prohibition
        self.assertNotIn("rm -rf", by)             # code block
        ex = [r for r in rs if r["kind"] == "explicit"][0]
        self.assertTrue(ex["regex"]); self.assertEqual(ex["glob"], "src/**")

    def test_scan(self):
        rs = RC.extract(DOC, "CLAUDE.md")
        diff = ("+++ b/src/a.js\n@@ -0,0 +1,3 @@\n+const x = 1;\n+console.log(x)\n+const password = 'hunter2'\n"
                "+++ b/lib/b.js\n@@ -1,0 +2 @@\n+console.log('fine here')\n"
                "+++ b/tests/test_a.py\n@@ -0,0 +1 @@\n+eval('1')\n"
                "+++ b/app/m.py\n@@ -3,0 +4 @@\n+print('x')\n")
        h = RC.scan_diff(diff, rs)
        self.assertTrue(any(x.startswith("src/a.js:2 uses `console.log`") for x in h), h)
        self.assertTrue(any("src/a.js:3" in x and "password" in x for x in h), h)
        self.assertFalse(any(x.startswith("lib/") for x in h))
        self.assertFalse(any(x.startswith("tests/") for x in h))      # tests skipped unless the rule names them
        self.assertTrue(any(x.startswith("app/m.py:4") for x in h))

    def test_gate_row(self):
        with tempfile.TemporaryDirectory() as d:
            r = init_repo(Path(d) / "r", "main")
            (r / "CLAUDE.md").write_text("- Never call `eval(` in src/\n", encoding="utf-8")
            git(r, "add", "-A"); git(r, "commit", "-qm", "rules")
            git(r, "checkout", "-qb", "t1")
            (r / "src").mkdir(); (r / "src" / "a.py").write_text("x = eval('1')\n", encoding="utf-8")
            git(r, "add", "-A"); git(r, "commit", "-qm", "w"); git(r, "checkout", "-q", "main")
            row = RC.gate_row(r, r, "t1")
            self.assertTrue(row["ok"] and row["warn"]); self.assertIn("src/a.py:1", row["detail"])


class Provision(unittest.TestCase):
    def _setup(self, d, cfg):
        main = init_repo(Path(d) / "main", "main")
        (main / ".gitignore").write_text(".env*\nnode_modules/\n", encoding="utf-8")
        git(main, "add", "-A"); git(main, "commit", "-qm", "gi")
        (main / ".env").write_text("A=1\n", encoding="utf-8")
        (main / "node_modules" / "x").mkdir(parents=True)
        (main / ".agentickit").mkdir()
        (main / ".agentickit" / "secrets.env").write_text("S=1\n", encoding="utf-8")
        (main / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
        wt = Path(d) / "wt"
        git(main, "worktree", "add", "-q", str(wt), "-b", "t1")
        return main, wt

    def test_suggest_once(self):
        with tempfile.TemporaryDirectory() as d:
            main, wt = self._setup(d, "worktree:\n  provision:\n    mode: suggest\n")
            self.assertEqual(PV.missing(main, wt), {"files": [".env"], "dirs": ["node_modules"]})
            n = PV.apply(main, wt)
            self.assertEqual(len(n), 1); self.assertIn(".env", n[0]); self.assertIn("node_modules/", n[0])
            self.assertEqual(PV.apply(main, wt), [])        # once
            self.assertFalse((wt / ".env").exists())

    def test_on(self):
        with tempfile.TemporaryDirectory() as d:
            main, wt = self._setup(d, "worktree:\n  provision:\n    mode: on\n    copy: ['.env', '.agentickit/secrets.env']\n"
                                       "    link: [node_modules]\n    run: ['echo hi > ran.txt']\n")
            n = PV.apply(main, wt)
            self.assertIn("copied .env", n)
            self.assertFalse((wt / ".agentickit" / "secrets.env").exists())
            self.assertTrue((wt / "node_modules" / "x").is_dir())
            self.assertTrue((wt / "ran.txt").exists())
            (wt / "ran.txt").unlink()
            PV.apply(main, wt)                               # same lockfile state: not run again
            self.assertFalse((wt / "ran.txt").exists())


if __name__ == "__main__":
    unittest.main()
