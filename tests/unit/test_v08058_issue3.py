"""v0.80.58 preview issue #3 (Windows + gateway, 7 days): the Bash cwd-file line made ~12 % of Bash results read as
exit 1, and [FLAKY] cards weren't deduplicated (41 cards in 7 days on 3 checks, each proposing a new FLK id). Plus the
dashboard's guide for the agent that writes your tickets."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GHOST = "/usr/bin/bash: line 1: /d/proj/.agentickit/tmp/claude-1a2b3c-cwd: No such file or directory"


class CwdGhost(unittest.TestCase):
    def test_stripped_from_a_result(self):
        from agentickit.stuck import strip_cwd_ghost
        tr = {"stdout": " M src/a.go\n", "stderr": GHOST + "\nExit code 1", "interrupted": False, "isImage": False}
        out = strip_cwd_ghost(tr)
        self.assertEqual(out["stdout"].strip(), "M src/a.go")
        self.assertEqual(out["stderr"], "")
        self.assertEqual((out["interrupted"], out["isImage"]), (False, False))   # Bash's output shape is kept
        self.assertEqual(strip_cwd_ghost("Exit code 1\n" + GHOST + "\nok 12 tests").strip(), "ok 12 tests")
        self.assertIsNone(strip_cwd_ghost({"stdout": "fine", "stderr": ""}))
        self.assertIsNone(strip_cwd_ghost(GHOST + "\nExit code 1"))        # nothing else: leave it as it was

    def test_daemon_rewrites_and_explains(self):
        import inspect
        from agentickit import daemon
        src = inspect.getsource(daemon)
        self.assertIn("strip_cwd_ghost", src)
        self.assertIn('"hookEventName": "PostToolUseFailure", "additionalContext": _cwn', src)


class FlakyCards(unittest.TestCase):
    def _w(self, backlog=""):
        w = Path(tempfile.mkdtemp())
        (w / ".agentickit").mkdir()
        (w / "BACKLOG.md").write_text(backlog, encoding="utf-8")
        return w

    def test_stable_id_across_processes(self):
        from agentickit.failures import flk_id
        code = "import sys; sys.path.insert(0, %r); from agentickit.failures import flk_id; print(flk_id('msvc-debug'))" % str(ROOT / "src")
        ids = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              env=dict(os.environ, PYTHONHASHSEED=str(i))).stdout.strip() for i in (1, 2, 3)}
        self.assertEqual(ids, {flk_id("msvc-debug")})

    def test_one_card_per_test(self):
        from agentickit.failures import flaky_card_due, flk_id, RECARD_DAYS
        w = self._w()
        t0 = time.time()
        self.assertTrue(flaky_card_due(w, "msvc-debug", 2, now=t0)[0])
        self.assertFalse(flaky_card_due(w, "msvc-debug", 3, now=t0 + 3600)[0])          # already open
        self.assertTrue(flaky_card_due(w, "clang-gate", 2, now=t0 + 3600)[0])          # another test: its own card
        self.assertTrue(flaky_card_due(w, "msvc-debug", 9, now=t0 + RECARD_DAYS * 86400 + 1)[0])   # a week later, a reminder

    def test_fix_ticket_on_the_board_stops_cards_until_done(self):
        from agentickit.failures import flaky_card_due, flk_id
        fid = flk_id("msvc-debug")
        w = self._w(f"- {fid} | todo | P0 | Fix flaky test msvc-debug | deps: -\n")
        due, why = flaky_card_due(w, "msvc-debug", 5)
        self.assertFalse(due)
        self.assertIn(fid, why)
        (w / "BACKLOG.md").write_text(f"- {fid} | done | P0 | Fix flaky test msvc-debug | deps: -\n", encoding="utf-8")
        due, why = flaky_card_due(w, "msvc-debug", 6)
        self.assertTrue(due)
        self.assertIn("after", why)
        self.assertFalse(flaky_card_due(w, "msvc-debug", 7)[0])                        # once, not every flake

    def test_checks_write_one_card(self):
        from agentickit.checks import ChecksRunner
        w = self._w()
        r = ChecksRunner.__new__(ChecksRunner)
        r.workdir = w
        for tk in ("E1-T1", "E1-T2", "E1-T3", "E1-T4"):
            r._record_flaky("msvc-debug", tk)
        cards = sum((w / ".brain" / "runs" / f"{tk}.md").read_text(encoding="utf-8").count("[FLAKY]")
                    for tk in ("E1-T1", "E1-T2", "E1-T3", "E1-T4") if (w / ".brain" / "runs" / f"{tk}.md").exists())
        self.assertEqual(cards, 1)


class GuideUi(unittest.TestCase):
    def test_dashboard_dialog_and_generic_endpoint(self):
        html = (ROOT / "src" / "agentickit" / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function openAgentGuide(", html)
        self.assertIn("guide for your agent…", html)
        self.assertIn("/api/agent-guide", html)
        import inspect
        from agentickit import daemon
        self.assertIn("generic: int = 0", inspect.getsource(daemon))

    def test_ids_per_prefix(self):
        from agentickit import agentguide as G
        w = Path(tempfile.mkdtemp())
        (w / ".agentickit").mkdir()
        (w / "BACKLOG.md").write_text("- AB-114 | done | P1 | a | deps: -\n- AB-115 | todo | P1 | b | deps: -\n"
                                      "- BUGS-T19 | todo | P1 | c | deps: -\n- BUGS-T3 | done | P1 | d | deps: -\n"
                                      "- E2-T10 | todo | P1 | e | deps: -\n- E2-T9 | done | P1 | f | deps: -\n- E1-T30 | done | P1 | g | deps: -\n", encoding="utf-8")
        line = next(x for x in G._facts(w) if x.startswith("- Ticket ids"))
        self.assertIn("AB (highest `AB-115`)", line)
        self.assertIn("BUGS (highest `BUGS-T19`)", line)
        self.assertIn("E (highest `E2-T10`)", line)


if __name__ == "__main__":
    unittest.main()
