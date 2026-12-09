"""Regression tests for the v0.22 P0 fixes (audit 2026-10-20). One test per bug, named after it."""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agentickit import config_file as C
from agentickit import needs_human as NH
from agentickit import resultblock as RB
from agentickit.checks import ChecksRunner
from agentickit.cli import pin_hook_interpreter
from agentickit.daemon import webhook_argv
from agentickit.events import EventLog
from agentickit.models import Event, EventType, Task
from agentickit.native import _run_ticket_id, build_manager_prompt

from _support import init_repo, git, write

REPO = Path(__file__).resolve().parents[2]


class TicketRouting(unittest.TestCase):
    """#1: audits / epic reviews were post-processed as ticket runs."""

    def test_non_ticket_runs(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d)
            write(w / "BACKLOG.md", "## E5 — x\n- E5-T1 | todo | P1 | real | deps: -\n")
            audit = Task(title="weekly-security-audit 2026-10-20", initial_agent="manager", initial_prompt="x",
                         artifacts={"kind": "security-audit"})
            review = Task(title="E5-review: whole-feature review", initial_agent="manager", initial_prompt="x",
                          artifacts={"kind": "epic-review"})
            bogus = Task(title="weekly-sweep run", initial_agent="manager", initial_prompt="x")
            real = Task(title="E5-T1: real", initial_agent="manager", initial_prompt="x")
            self.assertIsNone(_run_ticket_id(w, audit))
            self.assertIsNone(_run_ticket_id(w, review))
            self.assertIsNone(_run_ticket_id(w, bogus))          # title-shaped but not on the board
            self.assertEqual(_run_ticket_id(w, real), "E5-T1")


class ManagerPrompt(unittest.TestCase):
    """#3: every non-auto run was told a human approves each stage (that approval no longer exists)."""

    def test_no_react_mode(self):
        for auto in (False, True):
            p = build_manager_prompt(None, None, autonomous=auto)
            self.assertNotIn("MODE: react", p)
            self.assertNotIn("approves before you dispatch", p)


class Webhook(unittest.TestCase):
    """#4: shell injection through ticket titles / agent output."""

    def test_payload_is_one_literal_argument(self):
        body = json.dumps({"title": "E1-T1: $(touch /tmp/pwned) `id`"})
        argv = webhook_argv("notify --flag 'two words'", body)
        self.assertEqual(argv[:3], ["notify", "--flag", "two words"] if sys.platform != "win32" else argv[:3])
        self.assertEqual(argv[-1], body)


class HookInterpreter(unittest.TestCase):
    """#6: hooks said `python`, which does not exist on stock macOS / Ubuntu."""

    def test_pins_only_kit_hooks_idempotently(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            p = Path(d) / "settings.json"
            shutil.copy(REPO / "claude_templates" / "settings.json", p)
            data = json.loads(p.read_text())
            data["hooks"].setdefault("PreToolUse", []).append({"matcher": "X", "hooks": [{"type": "command", "command": "python my_own_hook.py"}]})
            p.write_text(json.dumps(data))
            n = pin_hook_interpreter(p)
            self.assertGreaterEqual(n, 4)
            self.assertEqual(pin_hook_interpreter(p), 0)
            txt = p.read_text()
            self.assertIn(Path(sys.executable).as_posix(), txt)
            self.assertIn('"python my_own_hook.py"', txt)       # the project's own hooks untouched


class EventQueries(unittest.TestCase):
    """#7: list_events() returns the OLDEST 1000 events — costs and the librarian read it as 'all'."""

    def test_latest_per_task_beyond_1000_events(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            log = EventLog(Path(d) / "e.db")
            for i in range(1100):
                log.append(Event(task_id=f"t{i % 3}", type=EventType.agent_thought, data={"text": "x"}))
            log.append(Event(task_id="late", type=EventType.usage_recorded, data={"cost_usd": 1.25}))
            self.assertEqual(log.latest_per_task(EventType.usage_recorded.value)["late"].data["cost_usd"], 1.25)
            self.assertEqual(log.max_event_id(), 1101)
            self.assertEqual(log.max_event_id(ignore_types=("usage.recorded",)), 1100)
            self.assertEqual(log.max_event_id_for("late"), 1101)
            self.assertEqual(len(log.events_for_task("t0", types=[EventType.usage_recorded])), 0)


class Config(unittest.TestCase):
    """#11: list defaults became {}; save_config froze every default into config.yaml."""

    def test_list_defaults_stay_lists_and_save_writes_only_changes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d); f = write(w / ".agentickit" / "config.yaml", "# mine\ngit:\n  integration_branch: dev\n")
            cfg = C.load_config(w)
            self.assertIsInstance(cfg["security_globs"], list)
            cfg.setdefault("queue", {})["paused"] = True
            C.save_config(w, cfg)
            txt = f.read_text()
            self.assertIn("# mine", txt)
            self.assertIn("paused: true", txt)
            self.assertNotIn("run_ceiling", txt)                 # defaults not frozen in
            self.assertTrue(C.load_config(w)["queue"]["paused"])


    def test_list_sections_in_the_file_load(self):
        # caught on the scratch daemon: with deep-copied list defaults, a project's own list sections
        # hit `.update` and the WHOLE config fell back to defaults
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d)
            write(w / ".agentickit" / "config.yaml", "security_globs: ['src/auth/**']\npost_edit:\n  - glob: '*.py'\n    cmd: x\ngit:\n  integration_branch: dev\n")
            cfg = C.load_config(w)
            self.assertEqual(cfg["security_globs"], ["src/auth/**"])
            self.assertEqual(cfg["post_edit"][0]["glob"], "*.py")
            self.assertEqual(cfg["git"]["integration_branch"], "dev")


class NeedsHumanIds(unittest.TestCase):
    """#13: card id = (path, line) — a line inserted above an answered card resurrected it."""

    def test_answer_survives_ledger_edits(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d)
            led = write(w / ".brain" / "runs" / "E1-T1.md", "2026-10-20 run 1 | done\n2026-10-20 run 1 | NEEDS HUMAN: [DECISION] Which db? | OPTIONS: pg | sqlite\n")
            nh = NH.NeedsHuman(EventLog(w / "e.db"), w)
            cards = [c for c in nh.scan() if c["source"] == "ledger"]
            self.assertEqual(len(cards), 1)
            nh.answer(cards[0]["id"], "pg")
            led.write_text("2026-10-19 run 0 | inserted above\n" + led.read_text())
            self.assertEqual([c for c in NH.NeedsHuman(EventLog(w / "e.db"), w).scan() if c["source"] == "ledger"], [])


class DirtyFiles(unittest.TestCase):
    """#15: a git rename's ORIGINAL path was reported as an uncommitted file."""

    def test_rename_reports_new_path_only(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            r = init_repo(Path(d) / "r")
            write(r / "a.txt", "x\n"); git(r, "add", "a.txt"); git(r, "commit", "-qm", "a")
            git(r, "mv", "a.txt", "b.txt")
            self.assertEqual(RB.dirty_files(r), ["b.txt"])


class SmokeCheck(unittest.TestCase):
    """#2: the done-gate smoke check spun a loop inside the daemon's running loop and never ran."""

    def test_run_one_works_from_a_worker_thread_of_a_running_loop(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = Path(d)
            cr = ChecksRunner(EventLog(w / "e.db"), w)
            entry = {"name": "smoke", "cmd": f'"{sys.executable}" -c "print(42)"', "timeout_minutes": 1}

            async def inside_daemon():
                return await asyncio.to_thread(cr.run_one, entry, {"worktree": str(w), "workdir": str(w)})
            res = asyncio.run(inside_daemon())
            self.assertTrue(res["ok"], res)


if __name__ == "__main__":
    unittest.main()
