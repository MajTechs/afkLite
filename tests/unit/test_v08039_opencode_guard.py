"""v0.80.39: the kit's guard inside opencode (both plugin formats), opencode 2's tool names, `--standalone` on opencode 2."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentickit import cliagents, hookbridge, toolguard

ROOT = Path(__file__).resolve().parents[2]


class ToolNames(unittest.TestCase):
    def test_opencode2_names(self):
        self.assertEqual(cliagents.opencode_tool("shell", {"command": "ls"}), ("Bash", {"command": "ls"}))
        nm, inp = cliagents.opencode_tool("edit", {"path": "a.py", "oldString": "x", "newString": "y"})
        self.assertEqual((nm, inp), ("Edit", {"file_path": "a.py", "old_string": "x", "new_string": "y"}))
        self.assertEqual(cliagents.opencode_tool("write", {"path": "n.txt", "content": "c"}), ("Write", {"file_path": "n.txt", "content": "c"}))
        self.assertEqual(cliagents.opencode_tool("subagent", {"agent": "x"})[0], "Task")

    def test_opencode1_names(self):
        self.assertEqual(cliagents.opencode_tool("bash", {"command": "ls"})[0], "Bash")
        self.assertEqual(cliagents.opencode_tool("read", {"filePath": "a"}), ("Read", {"file_path": "a"}))

    def test_search_path_stays_a_path(self):   # grep/glob's `path` is a folder to search, not a file being changed
        self.assertEqual(cliagents.opencode_tool("grep", {"pattern": "x", "path": "src"}), ("Grep", {"pattern": "x", "path": "src"}))

    def test_stream_shell_is_seen_as_bash(self):
        """The partly-guarded watch reads translated events: opencode 2's `shell` must arrive as Bash (it arrived as
        `shell` and the watch never saw a command)."""
        tr = cliagents.Translator("opencode", "")
        ev = tr.feed({"type": "tool_use", "sessionID": "s", "part": {"callID": "c1", "tool": "shell",
                                                                     "state": {"status": "completed", "input": {"command": "git push"}, "output": ""}}})
        uses = [b for e in ev for b in ((e.get("message") or {}).get("content") or []) if isinstance(b, dict) and b.get("type") == "tool_use"]
        self.assertEqual(uses[0]["name"], "Bash")
        self.assertEqual(uses[0]["input"]["command"], "git push")


class Bridge(unittest.TestCase):
    def test_normalise_patch_per_file(self):
        p = {"tool_name": "patch", "tool_input": {"patchText": "*** Begin Patch\n*** Add File: a.py\n+K=1\n*** Update File: b.py\n+x\n*** End Patch"}}
        out = hookbridge.normalise("opencode", "PreToolUse", p)
        self.assertEqual([(q["tool_name"], q["tool_input"]["file_path"]) for q in out], [("Write", "a.py"), ("Write", "b.py")])

    def test_normalise_shell(self):
        out = hookbridge.normalise("opencode", "PreToolUse", {"tool_name": "shell", "tool_input": {"command": "rm -rf /"}, "cwd": "/w"})
        self.assertEqual(out[0]["tool_name"], "Bash")
        self.assertEqual(out[0]["cwd"], "/w")

    def test_reply_format(self):
        out, code = hookbridge.reply("opencode", "PreToolUse", "deny", "no push", "")
        self.assertEqual((json.loads(out), code), ({"decision": "deny", "reason": "no push"}, 0))
        self.assertEqual(json.loads(hookbridge.reply("opencode", "PreToolUse", "allow", "", "")[0])["decision"], "allow")

    def test_deny_from_daemon(self):
        ask = mock.Mock(return_value={"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "agents don't push"}})
        v, why, _ = hookbridge.decide("opencode", "PreToolUse", {"tool_name": "shell", "tool_input": {"command": "git push"}},
                                      env={"AGENTICKIT_TASK_ID": "t", "AGENTICKIT_URL": "http://x"}, ask=ask)
        self.assertEqual((v, why), ("deny", "agents don't push"))
        self.assertEqual(ask.call_args[0][3]["tool_name"], "Bash")

    def test_bridge_process_end_to_end(self):
        """The plugin runs `python -m agentickit.hookbridge opencode PreToolUse`: the canary is refused in its format."""
        env = {"AGENTICKIT_GUARD_CANARY": "AFKCANARYtest", "PYTHONPATH": str(ROOT / "src"), "SYSTEMROOT": "C:\\Windows", "PATH": ""}
        r = subprocess.run([sys.executable, "-m", "agentickit.hookbridge", "opencode", "PreToolUse"],
                           input=json.dumps({"tool_name": "shell", "tool_input": {"command": "echo AFKCANARYtest"}}),
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["decision"], "deny")


class Plugin(unittest.TestCase):
    def test_both_formats(self):
        v2, v1 = toolguard.opencode_plugin(2), toolguard.opencode_plugin(1)
        self.assertIn('ctx.tool.hook("execute.before"', v2)
        self.assertIn('id: "agentickit.guard"', v2)
        self.assertIn('"tool.execute.before"', v1)
        for t in (v2, v1):
            self.assertIn('"-m", "agentickit.hookbridge", "opencode", "PreToolUse"', t)
            self.assertIn(json.dumps(Path(sys.executable).as_posix()), t)
            self.assertIn("AGENTICKIT_TASK_ID", t)          # outside a kit run it never asks
            self.assertIn("the call is held", t)            # a bridge that fails refuses (fails closed)

    @unittest.skipIf(not shutil.which("node"), "needs node")
    def test_plugin_is_valid_js(self):
        with tempfile.TemporaryDirectory() as d:
            for i, t in enumerate((toolguard.opencode_plugin(2), toolguard.opencode_plugin(1))):
                f = Path(d) / f"p{i}.mjs"
                f.write_text(t, encoding="utf-8")
                r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipIf(not shutil.which("git"), "needs git")
    def test_written_and_excluded(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            paths = toolguard.write_opencode_guard(d)
            self.assertTrue((d / toolguard.OC_V2_DIR / "index.js").exists())
            self.assertTrue((d / toolguard.OC_V1_FILE).exists())
            self.assertEqual(len(paths), 2)
            ex = (d / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertIn(toolguard.OC_V2_DIR + "/", ex)
            self.assertIn(toolguard.OC_V1_FILE, ex)
            st = subprocess.run(["git", "-C", str(d), "status", "--porcelain"], capture_output=True, text=True).stdout
            self.assertNotIn("agentickit-guard", st)
            toolguard.write_opencode_guard(d)   # twice: no duplicate exclude lines
            ex2 = (d / ".git" / "info" / "exclude").read_text(encoding="utf-8")
            self.assertEqual(ex2.count(toolguard.OC_V1_FILE), 1)

    def test_listed_and_signed(self):
        self.assertIn("opencode", toolguard.TOOLS)
        self.assertIn("agentickit.guard", toolguard.hook_text("opencode"))
        self.assertTrue(toolguard.status("opencode", version="opencode v2.3.0")["installed"])


class Standalone(unittest.TestCase):
    def setUp(self):
        cliagents._OC_MAJOR.clear()

    def tearDown(self):
        cliagents._OC_MAJOR.clear()

    def test_v2_gets_standalone(self):
        with mock.patch.object(cliagents, "opencode_major", return_value=2):
            a = cliagents._opencode_args("do it", "google/x", "")
            self.assertEqual(a[:2], ["run", "--standalone"])
            with mock.patch.object(cliagents, "find_bin", return_value="opencode"):
                ro, _ = cliagents.readonly_command("opencode", "q")
            self.assertIn("--standalone", ro)
            self.assertIn("plan", ro)

    def test_v1_unchanged(self):
        with mock.patch.object(cliagents, "opencode_major", return_value=1):
            self.assertEqual(cliagents._opencode_args("p", "", ""), ["run", "--format", "json", "p"])

    def test_major_from_version(self):
        r = mock.Mock(stdout="opencode v2.3.0\n", stderr="")
        with mock.patch.object(cliagents.subprocess, "run", return_value=r):
            self.assertEqual(cliagents.opencode_major("/x/opencode"), 2)
        cliagents._OC_MAJOR.clear()
        r = mock.Mock(stdout="1.14.2\n", stderr="")
        with mock.patch.object(cliagents.subprocess, "run", return_value=r):
            self.assertEqual(cliagents.opencode_major("/x/opencode"), 1)


class Wiring(unittest.TestCase):
    def test_native_writes_the_plugin(self):
        src = (ROOT / "src" / "agentickit" / "native.py").read_text(encoding="utf-8")
        self.assertIn('if _cli["tool"] in ("codex", "cursor", "opencode"):', src)
        self.assertIn("_tg.write_opencode_guard(cwd)", src)

    def test_first_run_says_verify(self):
        src = (ROOT / "src" / "agentickit" / "cliagents.py").read_text(encoding="utf-8")
        self.assertIn('if tool in ("codex", "cursor", "opencode"):   # v0.80.29', src)


if __name__ == "__main__":
    unittest.main()


class WatchSkipsWhatTheGuardDecided(unittest.TestCase):
    """A guarded tool's call that the guard already refused never ran: the stream watch must not also stop the stage
    for it (seen live: the plugin refused a Write outside the worktree, then the watch held the ticket for it)."""

    def _evt(self, path):
        return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "c", "name": "Write",
                                                               "input": {"content": "marker", "file_path": path}}]}}

    def test_skip_checked_keep_unseen(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d) / "proj"
            cwd = w / ".agentickit" / "worktrees" / "pool-1"
            cwd.mkdir(parents=True)
            outside = str(Path(d) / "outside.txt")
            self.assertTrue(cliagents.watch(w, cwd, self._evt(outside)))                       # unseen: still caught
            seen = {cliagents.call_key("Write", {"file_path": outside, "content": "marker"})}
            self.assertEqual(cliagents.watch(w, cwd, self._evt(outside), seen), [])            # the guard decided it
            other = str(Path(d) / "other.txt")
            self.assertTrue(cliagents.watch(w, cwd, self._evt(other), seen))                   # a different call: caught

    def test_key_same_from_hook_and_stream(self):
        hook = hookbridge.normalise("opencode", "PreToolUse", {"tool_name": "write", "tool_input": {"path": "F:\\x\\a.txt", "content": "c"}})[0]
        nm, inp = cliagents.opencode_tool("write", {"path": "F:\\x\\a.txt", "content": "c"})
        self.assertEqual(cliagents.call_key(hook["tool_name"], hook["tool_input"]), cliagents.call_key(nm, inp))

    def test_wiring(self):
        d = (ROOT / "src" / "agentickit" / "daemon.py").read_text(encoding="utf-8")
        self.assertIn('if run is not None and payload.get("source_tool"):', d)
        n = (ROOT / "src" / "agentickit" / "native.py").read_text(encoding="utf-8")
        self.assertIn('.get("guard_seen") or []) if _guarded else None)', n)
