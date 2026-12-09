"""v0.80.22 batch C: updates (old agent templates, hook re-pin, every dashboard found), housekeeping (event log pruned
while running sparing open work, old check logs / brief files, bounded merge history, SSE from threads, a stopped
daemon no longer holds the PC cap)."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from agentickit import agents_sync, coord, housekeep, kitupdate, registry
from agentickit.events import EventLog
from agentickit.models import Event, EventType
from agentickit.paths import templates_dir


class AgentTemplates(unittest.TestCase):
    def test_every_shipped_template_is_known(self):
        # a template change must add the new digest, so the next change still recognises this one as unedited
        for f in (templates_dir() / "agents").glob("*.md"):
            self.assertIn(agents_sync.digest(f.read_bytes()), agents_sync.KNOWN.get(f.name, set()), f.name)

    def test_old_versions_after_v027_are_known(self):
        self.assertIn("4899d98848dffe14", agents_sync.KNOWN["coder.md"])
        self.assertIn("e8952cf0c2affe0c", agents_sync.KNOWN["qa.md"])
        self.assertIn("test-writer.md", agents_sync.KNOWN)

    def test_unedited_old_file_is_updated_edited_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "tpl" / "agents"; src.mkdir(parents=True)
            (src / "coder.md").write_text("new coder\n")
            (src / "qa.md").write_text("new qa\n")
            dst = Path(d) / "proj" / ".claude" / "agents"; dst.mkdir(parents=True)
            old = b"old coder"
            (dst / "coder.md").write_bytes(old)
            (dst / "qa.md").write_text("mine\n")
            known = dict(agents_sync.KNOWN)
            try:
                agents_sync.KNOWN["coder.md"] = set(known["coder.md"]) | {agents_sync.digest(old)}
                rows = {r["name"]: r["action"] for r in agents_sync.plan(Path(d) / "proj", Path(d) / "tpl")}
            finally:
                agents_sync.KNOWN.clear(); agents_sync.KNOWN.update(known)
            self.assertEqual(rows, {"coder.md": "update", "qa.md": "customized"})


class HookRepin(unittest.TestCase):
    def test_agents_sync_repins_hook_commands(self):
        from click.testing import CliRunner
        from agentickit.cli import main
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / ".claude" / "hooks").mkdir(parents=True)
            (p / ".claude" / "agents").mkdir(parents=True)
            cmd = '"C:/old/venv/Scripts/python.exe" "$CLAUDE_PROJECT_DIR/.claude/hooks/afk_gate.py"'
            (p / ".claude" / "settings.json").write_text(json.dumps(
                {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd}]}]}}))
            cwd = os.getcwd()
            os.chdir(d)
            try:
                r = CliRunner().invoke(main, ["agents", "sync"])
            finally:
                os.chdir(cwd)
            self.assertEqual(r.exit_code, 0, r.output)
            got = json.loads((p / ".claude" / "settings.json").read_text())["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
            self.assertIn(Path(sys.executable).as_posix(), got)
            self.assertIn("afk_gate.py", got)
            self.assertIn("pin", r.output)


class Dashboards(unittest.TestCase):
    def test_found_from_the_core_registry(self):
        reg = registry.registry_path()
        try:
            registry.register(reg, 7891, "/tmp/proj-a", 1)
            registry.register(reg, 7892, "/tmp/proj-b", 2)
            ports = {b["port"]: b["name"] for b in kitupdate.dashboards("/tmp/proj-a")}
            self.assertEqual(ports.get(7891), "proj-a")
            self.assertEqual(ports.get(7892), "proj-b")
        finally:
            registry.deregister(reg, 7891); registry.deregister(reg, 7892)


class Prune(unittest.TestCase):
    def test_spare_keeps_open_work(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            log = EventLog(Path(d) / "e.db")
            for i in range(30):
                log.append(Event(task_id="keep" if i < 5 else f"t{i}", type=EventType.agent_thought, data={"i": i}))
            r = log.prune(max_events=10, max_tasks=500, spare={"keep"})
            self.assertGreater(r["events"], 0)
            self.assertEqual(len(log.list_events("keep")), 5)
            self.assertEqual(len(log.list_events("t6")), 0)
            log.close()   # Windows: the folder can't go while SQLite holds the file


class ThreadFanOut(unittest.TestCase):
    def test_event_from_another_thread_wakes_the_subscriber(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            log = EventLog(Path(d) / "e.db")

            async def go():
                got = []

                async def sub():
                    async for ev in log.subscribe():
                        got.append(ev)
                        return
                t = asyncio.create_task(sub())
                await asyncio.sleep(0.05)
                threading.Thread(target=lambda: log.append(Event(task_id="x", type=EventType.agent_thought, data={}))).start()
                await asyncio.wait_for(t, 3)
                return got
            got = asyncio.run(go())
            log.close()
            self.assertEqual(got[0].task_id, "x")


class History(unittest.TestCase):
    def test_merge_history_is_bounded(self):
        from agentickit import merges
        with tempfile.TemporaryDirectory() as d:
            m = merges.MergeCoordinator.__new__(merges.MergeCoordinator)
            m.history_path = Path(d) / ".agentickit" / "merge_history.jsonl"
            m.history_path.parent.mkdir(parents=True)
            m.history_path.write_text("\n".join(json.dumps({"id": f"g{i}", "time": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}"})
                                                for i in range(merges.HISTORY_MAX + 50)) + "\n")
            m.meta = {"z": {"history": {"id": "gz", "time": "2027-01-01T00:00:00"}}}
            m._history_write()
            rows = [json.loads(x) for x in m.history_path.read_text().splitlines() if x.strip()]
            self.assertEqual(len(rows), merges.HISTORY_MAX)
            self.assertEqual(rows[-1]["id"], "gz")


class StoppedDaemon(unittest.TestCase):
    def test_dead_pid_is_not_fresh(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        self.assertFalse(coord._alive(p.pid))
        self.assertFalse(coord._fresh({"at": time.time(), "pid": p.pid}))
        self.assertTrue(coord._fresh({"at": time.time(), "pid": os.getpid()}))
        self.assertTrue(coord._alive(None))


class OldFiles(unittest.TestCase):
    def test_old_logs_and_briefs_go_live_ones_stay(self):
        with tempfile.TemporaryDirectory() as d:
            w = Path(d)
            ck = w / ".agentickit" / "checks"; ck.mkdir(parents=True)
            br = w / ".agentickit" / "briefs"; br.mkdir(parents=True)
            old = time.time() - 20 * 86400
            for f in (ck / "t1-test.log", ck / "live-test.log", br / "t1-coder.md", ck / "new.log", br / "new.md"):
                f.write_text("x")
            for f in (ck / "t1-test.log", ck / "live-test.log", br / "t1-coder.md"):
                os.utime(f, (old, old))
            n = housekeep.old_files(w, {"live"})
            self.assertEqual(n, 2)
            self.assertEqual(sorted(x.name for x in ck.iterdir()), ["live-test.log", "new.log"])
            self.assertEqual([x.name for x in br.iterdir()], ["new.md"])

    def test_never_outside_the_project(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
            w = Path(d); (w / ".agentickit").mkdir()
            (w / ".agentickit" / "config.yaml").write_text(f"checks:\n  log_dir: {Path(out).as_posix()}\n")
            f = Path(out) / "a.log"; f.write_text("x")
            old = time.time() - 30 * 86400; os.utime(f, (old, old))
            housekeep.old_files(w)
            self.assertTrue(f.exists())


class StallNotices(unittest.TestCase):
    def test_notices_are_not_questions_and_tickets_are_named_once(self):
        from agentickit import stall
        ac = {"settings": {"enabled": True, "lanes": {"main": [], "small": []}}, "state": "active", "fill": {"ids": []}}
        d = stall.diagnose(live_runs=0, left=3, ac=ac, questions=[{"ticket": "T5", "kind": "info"}, {"ticket": "T5", "kind": "info"}])
        self.assertEqual(d["key"], "nothing")
        self.assertEqual(d["also"], [])
        d = stall.diagnose(live_runs=0, left=3, ac=ac, questions=[{"ticket": "T6", "kind": "question"}, {"ticket": "T6", "kind": ""}])
        self.assertEqual(d["key"], "you")
        self.assertEqual(d["also"], ["2 question(s) wait for your answer: T6"])


class FeatureOffUI(unittest.TestCase):
    def test_settings_drop_fields_and_empty_tabs_of_off_features(self):
        from agentickit import settings_schema as ss
        on = ss.public_schema(set())
        off = ss.public_schema({"brain", "learnings", "extensions"})
        self.assertTrue(any(f["path"].startswith("brain.") for f in on["fields"]))
        self.assertFalse(any(f["path"].startswith(("brain.", "skill_audit.")) for f in off["fields"]))
        tabs_off = {t["id"] for t in off["tabs"]}
        for t in tabs_off:   # no tab left that had fields and lost them all
            had = [f for f in on["fields"] if f["tab"] == t]
            if had:
                self.assertTrue(any(f["tab"] == t for f in off["fields"]), t)

    def test_dashboard_closes_the_brain_column_and_the_afk_mode(self):
        html = (Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("body.no-brain #d1main", html)
        self.assertIn("classList.toggle('no-brain', off.has('brain'))", html)
        self.assertIn('#ch-mode button[data-m="kit"]', html)
        self.assertIn("#ac-strip { flex-wrap: wrap; }", html)
        self.assertIn("#deck #d1main #d1left #d1row2 > .hud.hud { grid-column: 1 / -1 !important; }", html)
        self.assertIn("minmax(min(380px, 100%), 1fr)", html)
        self.assertIn("grid-template-rows: minmax(0, 30%) minmax(0, 1fr)", html)
        self.assertIn("function payToday()", html)
        self.assertEqual(html.count("m.ticket && m.result && m.result.moved && new Date(m.time)"), 2)


class StallPcCap(unittest.TestCase):
    def test_the_pc_cap_is_named(self):
        from agentickit import stall
        ac = {"settings": {"enabled": True, "lanes": {"main": ["T4"], "small": []}}, "state": "active",
              "next": {"main": {"id": "T4"}}, "skipped": [], "pc_held": "the PC is at its cap of 2 runs across projects (shop-app 2)"}
        d = stall.diagnose(live_runs=0, left=3, ac=ac)
        self.assertEqual(d["key"], "pc")
        self.assertIn("shop-app 2", d["text"])

    def test_status_carries_the_hold(self):
        src = (Path(__file__).resolve().parents[2] / "src" / "agentickit" / "autocontinue.py").read_text(encoding="utf-8")
        self.assertIn('"pc_held":', src)
        self.assertIn("self._pc_held = (why, time.time()) if why else None", src)


if __name__ == "__main__":
    unittest.main()
