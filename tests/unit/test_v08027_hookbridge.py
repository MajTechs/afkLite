"""v0.80 hook bridge: other tools' hook payloads → the kit guard → each tool's reply format."""
import json
import unittest

from agentickit import hookbridge as HB

ENV = {"AGENTICKIT_TASK_ID": "t1", "AGENTICKIT_URL": "http://127.0.0.1:9"}
DENY = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "no push"}}


class Normalise(unittest.TestCase):
    def test_codex_bash_and_patch(self):  # v0.80.27 a patch is one Write check per file, with what it adds
        q = HB.normalise("codex", "PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": "/w"})
        self.assertEqual(q[0]["tool_name"], "Bash"); self.assertEqual(q[0]["tool_input"]["command"], "git push")
        patch = "*** Begin Patch\n*** Update File: a.py\n@@\n*** Add File: ../outside.py\n*** End Patch"
        q = HB.normalise("codex", "PreToolUse", {"tool_name": "apply_patch", "tool_input": {"command": patch}})
        self.assertEqual([x["tool_input"]["file_path"] for x in q], ["a.py", "../outside.py"])

    def test_cursor_and_copilot(self):
        q = HB.normalise("cursor", "beforeShellExecution", {"command": "rm -rf /", "cwd": "/w"})
        self.assertEqual((q[0]["tool_name"], q[0]["tool_input"]["command"]), ("Bash", "rm -rf /"))
        q = HB.normalise("copilot", "preToolUse", {"toolName": "shell", "toolArgs": json.dumps({"command": "git push"})})
        self.assertEqual((q[0]["tool_name"], q[0]["tool_input"]["command"]), ("Bash", "git push"))


class Decide(unittest.TestCase):
    def test_outside_a_run_allows(self):
        self.assertEqual(HB.decide("codex", "PreToolUse", {}, env={})[0], "allow")

    def test_deny_and_fail_closed(self):
        p = {"tool_name": "Bash", "tool_input": {"command": "git push"}}
        self.assertEqual(HB.decide("codex", "PreToolUse", p, env=ENV, ask=lambda *a: DENY)[:2], ("deny", "no push"))
        self.assertEqual(HB.decide("codex", "PreToolUse", p, env=ENV, ask=lambda *a: {})[0], "allow")
        def boom(*a):
            raise OSError("down")
        self.assertEqual(HB.decide("codex", "PreToolUse", p, env=ENV, ask=boom)[0], "deny")
        self.assertEqual(HB.decide("codex", "PreToolUse", p, env={"AGENTICKIT_TASK_ID": "t1"})[0], "deny")

    def test_replies_per_tool(self):
        out, code = HB.reply("codex", "PreToolUse", "deny", "x", "")
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny"); self.assertEqual(code, 0)
        self.assertEqual(json.loads(HB.reply("cursor", "beforeShellExecution", "deny", "x", "")[0])["permission"], "deny")
        self.assertEqual(json.loads(HB.reply("copilot", "preToolUse", "deny", "x", "")[0])["permissionDecision"], "deny")
        self.assertEqual(HB.reply("codex", "PreToolUse", "allow", "", "")[0], "")


if __name__ == "__main__":
    unittest.main()
