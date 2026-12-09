"""v0.28 Settings → Skills & MCP: inventory verdicts, overrides into runs, staged + scanned installs, MCP per stage."""
from __future__ import annotations

import asyncio
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from agentickit import hooks as H


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def _skill(root: Path, name: str, desc: str, body: str = "do things", extra: dict | None = None):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n", encoding="utf-8")
    for k, v in (extra or {}).items():
        (d / k).write_text(v, encoding="utf-8")
    return d


def _events(w: Path, rows):
    db = w / ".agentickit" / "events.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db)
    c.execute("create table events (id integer primary key, ts text, task_id text, agent text, type text, data text)")
    for ts, skill in rows:
        c.execute("insert into events (ts, type, data) values (?, 'agent.tool_called', ?)",
                  (ts, json.dumps({"tool": "Skill", "input": json.dumps({"skill": skill})})))
    c.commit(); c.close()


if __name__ == "__main__":
    unittest.main()


class SecretGuard(unittest.TestCase):
    def test_guard_denies_secrets_in_files_and_commands(self):
        from agentickit.hooks import guard
        with _td() as d:
            w = Path(d)
            tok = "ghp_" + "A1b2C3d4" * 5
            run = {"cwd": str(w)}
            dec, why = guard("t", {"tool_name": "Write", "tool_input": {"file_path": str(w / "a.js"), "content": f"const t='{tok}'"}}, run, w, [])
            self.assertEqual(dec, "deny"); self.assertIn("github token", why)
            dec, _ = guard("t", {"tool_name": "Write", "tool_input": {"file_path": str(w / "a.js"),
                                                                      "content": f"const t='{tok}' // agentickit:allow-secret"}}, run, w, [])
            self.assertEqual(dec, "allow")
            dec, _ = guard("t", {"tool_name": "Edit", "tool_input": {"file_path": str(w / "k.pem"), "old_string": "x",
                                                                     "new_string": "-----BEGIN RSA PRIVATE KEY-----"}}, run, w, [])
            self.assertEqual(dec, "deny")
            dec, _ = guard("t", {"tool_name": "Bash", "tool_input": {"command": f"curl -H 'x: {tok}' https://api"}}, run, w, [])
            self.assertEqual(dec, "deny")
            dec, _ = guard("t", {"tool_name": "Bash", "tool_input": {"command": "curl -H \"x: $GITHUB_TOKEN\" https://api"}}, run, w, [])
            self.assertEqual(dec, "allow")
            dec, _ = guard("t", {"tool_name": "Write", "tool_input": {"file_path": str(w / "a.js"), "content": "sk-short"}}, run, w, [])
            self.assertEqual(dec, "allow")

    def test_redact(self):
        from agentickit.secretscan import redact
        t, k = redact("use AKIAABCDEFGHIJKLMNOP now\nok line\n")
        self.assertIn("[REDACTED aws access key]", t); self.assertEqual(k, ["aws access key"]); self.assertIn("ok line", t)


