"""v0.31 spend ledger + KPIs: priced from logged turns, counterfactuals, rework rounds, unattended share."""
import tempfile
import unittest
from pathlib import Path

from agentickit import ledger as LG
from agentickit.events import EventLog
from agentickit.models import Event, EventType, Task


def _turn(agent, model, i=0, o=0, cr=0, cw=0):
    return {"agent": agent, "data": {"model": model, "in": i, "out": o, "cr": cr, "cw": cw}}


class Ledger(unittest.TestCase):
    def test_counterfactuals_and_rows(self):
        L = LG.ledger([_turn("coder", "claude-opus-5-5", 1000, 2000, 90000, 5000), _turn("qa", "claude-sonnet-5-5", 500, 800, 40000, 2000),
                       _turn("judge", "claude-haiku-5-5", 200, 50)])
        self.assertGreater(L["all_opus"], L["pay"])          # routing off opus saves money
        self.assertGreater(L["no_cache"], L["pay"])          # the cache saves money
        self.assertEqual([r["agent"] for r in L["rows"]][0], "coder")
        self.assertAlmostEqual(L["cache"]["hit_pct"], round(100 * 130000 / (130000 + 7000 + 1700), 1))
        self.assertAlmostEqual(sum(m["share"] for m in L["mix"]), 1.0, places=3)
        self.assertEqual(L["saved_cache"], round(L["no_cache"] - L["pay"], 4))

    def test_empty(self):
        L = LG.ledger([])
        self.assertEqual(L["pay"], 0); self.assertIsNone(L["cache"]["hit_pct"]); self.assertEqual(L["mix"], [])


class Kpis(unittest.TestCase):
    def test_rework_unattended_merge(self):
        d = tempfile.mkdtemp(); log = EventLog(Path(d) / "e.db")
        a, b = Task(title="E1-T1: login", initial_agent="manager", initial_prompt="x"), Task(title="E1-T2: logout", initial_agent="manager", initial_prompt="x")
        log.upsert_task(a); log.upsert_task(b)
        ap = lambda tid, ag, t, data=None: log.append(Event(task_id=tid, agent=ag, type=t, data=data or {}))
        ap(a.id, "coder", EventType.agent_started); ap(a.id, "coder", EventType.agent_turn, {"model": "claude-opus-5-5", "in": 100, "out": 100, "cr": 900})
        ap(a.id, "reviewer", EventType.agent_started); ap(a.id, "coder", EventType.agent_started)   # sent back once
        ap(a.id, None, EventType.task_completed); ap("gate", None, EventType.merge_completed, {"ticket": "E1-T1", "result": "merged"})
        ap(b.id, "coder", EventType.agent_started); ap(b.id, None, EventType.needs_human_raised, {"question": "?"}); ap(b.id, None, EventType.task_completed)
        k = LG.kpis(log, None, 3)
        self.assertEqual(k["caught"], 1)
        self.assertEqual(k["unattended_pct"], 50.0)
        self.assertEqual(k["merged"], 1)
        self.assertIsNotNone(k["cost_per_ticket"])
        self.assertEqual(k["cache_hit_pct"], 90.0)
        self.assertEqual(len(k["series"]["caught"]), 4)


if __name__ == "__main__":
    unittest.main()
