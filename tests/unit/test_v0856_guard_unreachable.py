"""v0.85.6 the guard when the daemon doesn't answer: Claude Code lets a tool call through when an http hook times out,
can't connect or gets a non-2xx answer, unless the hook says onFailure: block (Claude Code 2.1.295+)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agentickit import claudebin, hooks


def _w(cfg: str = "") -> Path:
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    if cfg:
        (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


def _settings(w: Path) -> dict:
    p = hooks.settings_for_run(w, "task-1", "http://127.0.0.1:7777")
    return json.loads(p.read_text(encoding="utf-8"))


class OnFailure(unittest.TestCase):
    def setUp(self):
        hooks._WARNED.clear()

    def test_new_claude_code_blocks_on_the_guard_hooks_only(self):
        w = _w()
        with mock.patch.object(claudebin, "version", lambda exe=None: (2, 1, 302)):
            doc = _settings(w)
        pre = [hk for e in doc["hooks"]["PreToolUse"] for hk in e["hooks"]]
        self.assertTrue(pre and all(hk.get("onFailure") == "block" for hk in pre))
        post = [hk for e in doc["hooks"]["PostToolUse"] for hk in e["hooks"]]
        self.assertTrue(all("onFailure" not in hk for hk in post))   # observe-only hooks never stop a run

    def test_old_or_unknown_claude_code_is_left_as_it_was_and_alerts_once(self):
        from agentickit import alerts
        for v in ((2, 1, 200), None):
            hooks._WARNED.clear()
            w = _w()
            with mock.patch.object(claudebin, "version", lambda exe=None, v=v: v):
                doc = _settings(w)
                _settings(w)
            pre = [hk for e in doc["hooks"]["PreToolUse"] for hk in e["hooks"]]
            self.assertTrue(all("onFailure" not in hk for hk in pre))
            a = [x for x in alerts.open_alerts(w) if "guard lets tool calls through" in x.get("title", "")]
            self.assertEqual(len(a), 1, v)

    def test_allow_turns_it_off(self):
        w = _w("security:\n  guard_unreachable: allow\n")
        with mock.patch.object(claudebin, "version", lambda exe=None: (2, 1, 302)):
            doc = _settings(w)
            ok, why = hooks.guard_fails_closed(w)
        self.assertFalse(ok)
        self.assertIn("allow", why)
        pre = [hk for e in doc["hooks"]["PreToolUse"] for hk in e["hooks"]]
        self.assertTrue(all("onFailure" not in hk for hk in pre))


class Version(unittest.TestCase):
    def test_reads_and_caches(self):
        claudebin._VER.clear()
        calls = {"n": 0}
        class R:
            stdout = "2.1.302 (Claude Code)\n"
        def run(*a, **k):
            calls["n"] += 1
            return R()
        with mock.patch.object(claudebin.subprocess, "run", run):
            self.assertEqual(claudebin.version("x-claude"), (2, 1, 302))
            self.assertEqual(claudebin.version("x-claude"), (2, 1, 302))
        self.assertEqual(calls["n"], 1)

    def test_unreadable_is_none(self):
        claudebin._VER.clear()
        def run(*a, **k):
            raise FileNotFoundError("no claude")
        with mock.patch.object(claudebin.subprocess, "run", run):
            self.assertIsNone(claudebin.version("y-claude"))


if __name__ == "__main__":
    unittest.main()
