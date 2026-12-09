"""v0.81.0 R1 measure: every stage call leaves one `stage.usage` event — tokens by kind, that call's own cost, turns,
wall time, model, effort and advisor calls — so a benchmark (and you) can see where a ticket's tokens went per step."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from agentickit.native import stage_usage_data, STAGE_BRIEFS
from agentickit.models import EventType


def _runner():
    from agentickit.events import EventLog
    from agentickit.native import NativeRunner, FleetState
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    return NativeRunner(EventLog(w / "e.db"), w, FleetState()), w


def _result(sid="s1", total=0.25, advisor=0):
    its = [{"type": "message"}] + [{"type": "advisor_message"}] * advisor
    return {"type": "result", "session_id": sid, "total_cost_usd": total, "num_turns": 7,
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 4000, "cache_creation_input_tokens": 900,
                      "output_tokens": 350, "iterations": its},
            "modelUsage": {"claude-sonnet-5-5": {"costUSD": 0.2}, "claude-opus-5-5": {"costUSD": 0.05}}}


class Data(unittest.TestCase):
    def test_numbers_from_the_envelope_and_the_brief(self):
        d = stage_usage_data(_result(advisor=2), {"stage": "coder", "model": "sonnet", "effort": "high",
                                                  "started": time.time() - 30, "resumed": False}, 0.25)
        self.assertEqual((d["in"], d["cr"], d["cw"], d["out"], d["turns"]), (10, 4000, 900, 350, 7))
        self.assertEqual((d["stage"], d["model"], d["effort"], d["advisor_calls"]), ("coder", "sonnet", "high", 2))
        self.assertAlmostEqual(d["cost"], 0.25)
        self.assertGreaterEqual(d["seconds"], 29)
        self.assertEqual(d["models"], {"claude-sonnet-5-5": 0.2, "claude-opus-5-5": 0.05})
        self.assertFalse(d["estimated"]) ; self.assertFalse(d["error"])

    def test_advisor_cost_from_the_other_model(self):
        d = stage_usage_data(_result(), {"stage": "coder", "model": "sonnet", "started": time.time()}, 0.25)
        self.assertAlmostEqual(d["advisor_cost"], 0.05)
        one = dict(_result(), modelUsage={"claude-sonnet-5-5": {"costUSD": 0.2}, "claude-haiku-5-5": {"costUSD": 0.01}})
        self.assertEqual(stage_usage_data(one, {"model": "sonnet"}, 0.2)["advisor_cost"], 0)
        self.assertEqual(stage_usage_data(_result(), {}, 0.2)["advisor_cost"], 0)

    def test_missing_fields_never_raise(self):
        d = stage_usage_data({"type": "result"}, {}, 0)
        self.assertEqual((d["in"], d["out"], d["turns"], d["advisor_calls"], d["cost"]), (0, 0, 0, 0, 0))
        self.assertIsNone(d["seconds"])
        self.assertEqual(d["models"], {})
        d = stage_usage_data({"usage": "x", "modelUsage": [1], "num_turns": None}, {"started": 0}, None)
        self.assertEqual(d["models"], {})


class Event(unittest.TestCase):
    def test_a_stage_result_writes_one_event_with_its_own_cost(self):
        r, w = _runner()

        class T:
            id = "t-su"
            title = "x"
        STAGE_BRIEFS[T.id] = {"stage": "coder", "model": "sonnet", "effort": "medium", "started": time.time() - 5, "resumed": False}
        usage = {"in": 0, "out": 0, "cost": 0.0}
        r._stage_event(T, _result("s9", 0.30, advisor=1), "stage:coder", None, [], [], None, usage)
        # the same session resumed: only the increase is this call's cost
        STAGE_BRIEFS[T.id] = dict(STAGE_BRIEFS[T.id], resumed=True)
        r._stage_event(T, _result("s9", 0.42), "stage:coder", None, [], [], None, usage)
        ev = r.log.events_for_task(T.id, types=[EventType.stage_usage.value])
        self.assertEqual(len(ev), 2)
        first, second = (e.data if hasattr(e, "data") else e["data"] for e in ev)
        self.assertEqual(first["stage"], "coder")
        self.assertEqual(first["effort"], "medium")
        self.assertEqual(first["advisor_calls"], 1)
        self.assertAlmostEqual(first["cost"], 0.30)
        self.assertAlmostEqual(second["cost"], 0.12, places=5)
        self.assertTrue(second["resumed"])
        self.assertAlmostEqual(usage["cost"], 0.42, places=5)


if __name__ == "__main__":
    unittest.main()
