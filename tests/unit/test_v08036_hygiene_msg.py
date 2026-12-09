"""v0.80.36: the hygiene hook names the sleep once ("`sleep 90`", not "`sleep sleep 90`")."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[2] / "claude_templates" / "hooks" / "afk_hygiene.py"


def _run(cmd: str):
    env = dict(os.environ, AGENTICKIT_TASK_ID="t1")
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_input": {"command": cmd}}),
                       capture_output=True, text=True, env=env, timeout=30)
    return p.returncode, p.stderr


class HygieneMessage(unittest.TestCase):
    def test_sleep_named_once(self):
        rc, err = _run("sleep 90; echo done")
        self.assertEqual(rc, 2)
        self.assertIn("`sleep 90` exceeds 60s", err)
        self.assertNotIn("sleep sleep", err)

    def test_minutes_form(self):
        rc, err = _run("sleep 5m")
        self.assertEqual(rc, 2)
        self.assertIn("`sleep 5m`", err)

    def test_short_sleep_passes(self):
        self.assertEqual(_run("sleep 10")[0], 0)

    def test_messages_ascii(self):
        for cmd in ("sleep 90", "Start-Sleep 90", "Start-Sleep -Milliseconds 90000", "timeout /t 90"):
            rc, err = _run(cmd)
            self.assertEqual(rc, 2, cmd)
            err.encode("ascii")  # raises if a message has non-ASCII text


if __name__ == "__main__":
    unittest.main()
