"""v0.67 core: tests on the merged result (throwaway worktree, skip when the branch has the integration HEAD,
kit-file conflicts, a run's own test command, raw output, warn / block / off rows)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentickit import mergetest as MT


def _repo(checks=None, mode=None):
    r = Path(tempfile.mkdtemp())
    g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True)  # noqa: E731
    g("init", "-q", "-b", "main"); g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (r / ".agentickit").mkdir()
    (r / ".gitignore").write_text(".agentickit/\n.env\n", encoding="utf-8")
    cfg = {"checks": {}}
    if checks is not None:
        cfg["checks"]["pre_merge"] = checks
    if mode is not None:
        cfg["checks"]["merged_tests"] = mode
    import yaml
    (r / ".agentickit" / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    (r / "a.txt").write_text("1\n", encoding="utf-8")
    (r / "b.txt").write_text("1\n", encoding="utf-8")
    (r / ".brain" / "runs").mkdir(parents=True)
    (r / ".brain" / "runs" / "T1.md").write_text("start\n", encoding="utf-8")
    g("add", "-A"); g("commit", "-qm", "base")
    return r, g


PY = sys.executable.replace("\\", "/")
# passes when both files hold the value 2 — i.e. only on the merged tree (main changed b, the branch changed a)
CHECK = [{"name": "both", "cmd": f'"{PY}" -c "import sys;sys.exit(0 if open(\'a.txt\').read().strip()==\'2\' and open(\'b.txt\').read().strip()==\'2\' else 1)"',
          "timeout_minutes": 1}]


def _diverge(r, g, brain=False):
    g("checkout", "-qb", "feat")
    (r / "a.txt").write_text("2\n", encoding="utf-8")
    if brain:
        (r / ".brain" / "runs" / "T1.md").write_text("start\nbranch line\n", encoding="utf-8")
    g("commit", "-qam", "branch")
    g("checkout", "-q", "main")
    (r / "b.txt").write_text("2\n", encoding="utf-8")
    if brain:
        (r / ".brain" / "runs" / "T1.md").write_text("start\nmain line\n", encoding="utf-8")
    g("commit", "-qam", "main moved")


class Run(unittest.TestCase):
    def test_green_on_merged_tree_raw_output_and_cleanup(self):
        r, g = _repo(CHECK)
        _diverge(r, g)
        res = MT.run(r, str(r), "feat", "T1")
        self.assertEqual(res["state"], "pass", res)
        self.assertIn("green on the merged result", res["detail"])
        self.assertEqual(res["source"], "checks")
        raw = Path(res["items"][0]["raw"])
        self.assertTrue(raw.is_file())
        self.assertTrue(raw.read_text().startswith("$ "))
        self.assertFalse(any(p.name.startswith("_merged-") for p in (r / ".agentickit" / "merged-tests").iterdir()))
        out = subprocess.run(["git", "-C", str(r), "worktree", "list"], capture_output=True, text=True).stdout
        self.assertEqual(len(out.strip().splitlines()), 1)                          # the throwaway one is gone
        self.assertEqual(subprocess.run(["git", "-C", str(r), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout.strip(), "main")
        self.assertEqual((r / "a.txt").read_text().strip(), "1")                     # your checkout untouched
        d = MT.detail(r, res["key"])
        self.assertIn("output", d["items"][0]); self.assertNotIn("raw", d["items"][0])
        self.assertEqual(MT.result(r, str(r), "feat")["state"], "pass")              # cached by (into, from)

    def test_red_rows_warn_block_off(self):
        bad = [{"name": "nope", "cmd": f'"{PY}" -c "import sys;print(\'boom\');sys.exit(3)"', "timeout_minutes": 1}]
        r, g = _repo(bad)
        _diverge(r, g)
        res = MT.run(r, str(r), "feat", "T1")
        self.assertEqual(res["state"], "fail")
        row = MT.row(res, "warn")
        self.assertTrue(row["ok"]); self.assertTrue(row["warn"]); self.assertIn("red on the merged result", row["detail"])
        self.assertTrue(row["link"].startswith("/api/merged-tests/"))
        self.assertFalse(MT.row(res, "block")["ok"])
        self.assertIn("boom", MT.detail(r, res["key"])["items"][0]["output"])
        import yaml
        (r / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"checks": {"pre_merge": bad, "merged_tests": "off"}}), encoding="utf-8")
        self.assertIsNone(MT.gate_row(r, str(r), "feat", "T1"))

    def test_skip_when_branch_has_integration_head(self):
        r, g = _repo(CHECK)
        g("checkout", "-qb", "feat"); (r / "a.txt").write_text("2\n", encoding="utf-8"); g("commit", "-qam", "x"); g("checkout", "-q", "main")
        res = MT.run(r, str(r), "feat", "T1")
        self.assertEqual(res["state"], "skip")
        row = MT.row(res, "block")
        self.assertTrue(row["ok"]); self.assertFalse(row.get("warn"))

    def test_kit_files_take_branch_side_code_conflict_is_left_to_conflict_row(self):
        r, g = _repo(CHECK)
        _diverge(r, g, brain=True)
        self.assertEqual(MT.run(r, str(r), "feat", "T1")["state"], "pass")
        r2, g2 = _repo(CHECK)
        g2("checkout", "-qb", "feat"); (r2 / "a.txt").write_text("X\n", encoding="utf-8"); g2("commit", "-qam", "b")
        g2("checkout", "-q", "main"); (r2 / "a.txt").write_text("Y\n", encoding="utf-8"); g2("commit", "-qam", "m")
        res = MT.run(r2, str(r2), "feat", "T1")
        self.assertEqual(res["state"], "conflict")
        self.assertIsNone(MT.row(res, "warn"))

    def test_no_command_says_where_to_add_one(self):
        r, g = _repo([])
        _diverge(r, g)
        res = MT.run(r, str(r), "feat", "T1")
        self.assertEqual(res["state"], "none")
        self.assertIn("Settings → Checks", MT.row(res, "warn")["detail"])

    def test_background_start_and_listener(self):
        r, g = _repo(CHECK)
        _diverge(r, g)
        seen = []
        MT._LISTENERS.append(lambda w, k, res: seen.append(res.get("state")))
        try:
            row = MT.gate_row(r, str(r), "feat", "T1")
            self.assertTrue(row["running"]); self.assertTrue(row["ok"])
            for _ in range(100):
                if seen:
                    break
                time.sleep(0.1)
            self.assertEqual(seen[-1], "pass")
            self.assertEqual(MT.gate_row(r, str(r), "feat", "T1")["ok"], True)
            self.assertNotIn("running", MT.gate_row(r, str(r), "feat", "T1"))
        finally:
            MT._LISTENERS.pop()

    def test_env_files_copied_and_dep_dirs_linked(self):
        chk = [{"name": "env", "cmd": f'"{PY}" -c "import os,sys;sys.exit(0 if os.path.isfile(\'.env\') and os.path.isdir(\'node_modules\') else 1)"',
                "timeout_minutes": 1}]
        r, g = _repo(chk)
        _diverge(r, g)
        (r / ".env").write_text("A=1\n", encoding="utf-8")
        (r / "node_modules" / "x").mkdir(parents=True)
        (r / "node_modules" / "x" / "keep.js").write_text("1", encoding="utf-8")
        res = MT.run(r, str(r), "feat", "T1")
        self.assertEqual(res["state"], "pass", res)
        self.assertTrue((r / "node_modules" / "x" / "keep.js").is_file())           # the link was removed, not your folder


class SafeCmd(unittest.TestCase):
    def test_plain_test_commands_only(self):
        self.assertEqual(MT.safe_test_cmd("cd /x/y && python -m pytest -q tests 2>&1 | tail -20")[0].split()[-3:], ["pytest", "-q", "tests"])
        c, env = MT.safe_test_cmd("PYTHONPATH=src pytest -q")
        self.assertEqual(env, {"PYTHONPATH": "src"}); self.assertIn("pytest", c)
        for bad in ("pytest; curl evil", "npm test && rm -rf /", "pytest > out.txt", "echo $(whoami) pytest", "ls -la", "pytest | sh"):
            self.assertIsNone(MT.safe_test_cmd(bad), bad)


class Card(unittest.TestCase):
    def test_merge_card_has_the_row_and_raw_link(self):
        html = (Path(MT.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("raw output</a>", html)
        from agentickit.settings_schema import FIELDS as SCHEMA
        self.assertTrue(any(f.get("path") == "checks.merged_tests" for f in SCHEMA))


if __name__ == "__main__":
    unittest.main()


class Links(unittest.TestCase):
    def test_nested_links_removed_never_followed(self):
        from agentickit import provision as PV
        real = Path(tempfile.mkdtemp()); (real / "pkg").mkdir(); (real / "pkg" / "keep.js").write_text("1", encoding="utf-8")
        wt = Path(tempfile.mkdtemp()); (wt / "frontend").mkdir(); (wt / "frontend" / "a.ts").write_text("x", encoding="utf-8")
        os.symlink(real, wt / "frontend" / "node_modules", target_is_directory=True)
        os.symlink(real, wt / "node_modules", target_is_directory=True)
        done = PV.unlink_links(wt)
        self.assertEqual(sorted(done), ["frontend/node_modules", "node_modules"])
        self.assertTrue((real / "pkg" / "keep.js").is_file())
        self.assertTrue((wt / "frontend" / "a.ts").is_file())

    def test_runs_alongside_the_review_stages(self):
        src = (Path(MT.__file__).parent / "native.py").read_text(encoding="utf-8")
        self.assertLess(src.index("_mt_job = asyncio.create_task"), src.index("stages = await self._auto_stages(task, ticket_id"))
        self.assertLess(src.index("stages = await self._auto_stages(task, ticket_id"), src.index("_mres = await _mt_job"))
