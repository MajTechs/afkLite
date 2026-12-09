"""v0.47 Phase F: best-of-N per ticket, idle automations on a schedule (opt-in, idle only)."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agentickit import automations, pipeline
from agentickit.scheduler import Scheduler


def _w(cfg: str = "", backlog: str = ""):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    if cfg:
        (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    if backlog:
        (w / "BACKLOG.md").write_text(backlog, encoding="utf-8")
    return w


class BestOf(unittest.TestCase):
    def test_parse_and_cap(self):
        w = _w(backlog="# Backlog\n\n## E1 — app\n- E1-T1 | todo | P1 | Pricing page | deps: -\n  best_of: 5\n  module: web\n"
                       "- E1-T2 | todo | P1 | Other | deps: -\n")
        self.assertEqual(pipeline.best_of(w, "E1-T1", 3), 3)
        self.assertEqual(pipeline.best_of(w, "E1-T1", 9), 5)
        self.assertEqual(pipeline.best_of(w, "E1-T2"), 1)
        self.assertEqual(pipeline.best_of(w, "E9-T9"), 1)
        self.assertNotIn("best_of", pipeline.hub_query(w, "E1-T1"))


class Automations(unittest.TestCase):
    def test_off_by_default(self):
        w = _w()
        self.assertEqual(automations.schedules(w), [])
        self.assertEqual(len(automations.schedules(w, include_disabled=True)), 3)
        sch = Scheduler(SimpleNamespace(config={}), w)
        self.assertFalse([s for s in sch.load_schedules() if s.get("kind", "").startswith("automation:")])

    def test_enabled_builds_read_only_run(self):
        w = _w("automations:\n  architecture_scan:\n    enabled: true\n    cron: '0 3 * * *'\n")
        sch = Scheduler(SimpleNamespace(config={}), w)
        s = next(s for s in sch.load_schedules() if s["kind"] == "automation:architecture_scan")
        self.assertEqual(s["cron"], "0 3 * * *"); self.assertTrue(s["idle_only"]); self.assertTrue(s["local"])
        spec = sch._build(s)
        self.assertIn("READ ONLY", spec["prompt"]); self.assertIn(".brain/wiki/system/architecture-scan/", spec["prompt"])
        self.assertEqual(spec["model"], "sonnet"); self.assertTrue(spec["native"])

    def test_idle_only_waits(self):
        w = _w("automations:\n  dead_code:\n    enabled: true\n    cron: '* * * * *'\n")
        sch = Scheduler(SimpleNamespace(config={}), w)
        fired = []
        async def fake_fire(s, full=False):
            fired.append(s["name"])
        sch.fire = fake_fire
        sch._state = {"dead-code": "2000-01-01T00:00:00"}
        sch.is_busy = lambda: True
        asyncio.run(sch._tick())
        self.assertEqual(fired, [])
        self.assertEqual(sch._state["dead-code"], "2000-01-01T00:00:00")   # still due
        sch.is_busy = lambda: False
        asyncio.run(sch._tick())
        self.assertEqual(fired, ["dead-code"])


if __name__ == "__main__":
    unittest.main()
