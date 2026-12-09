"""v0.83.0 attention metric: your touches per merged ticket (auto-approved merges aren't touches)."""
from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace as E

from agentickit import features
from agentickit.plugins.attention.services import compute

T = date(2026, 12, 8)


def ev(t, day, **data):
    return E(type=t, ts=f"2026-12-{day:02d}T10:00:00+00:00", data=data)


class Compute(unittest.TestCase):
    def test_touches_per_merged_ticket_and_the_week_before(self):
        evs = [ev("merge.completed", 7, gate="g1", ticket="A"),                              # by hand
               ev("merge.auto_approved", 7, gate="g2"), ev("merge.completed", 7, gate="g2", ticket="B"),
               ev("needs_human.answered", 6, id="c1"), ev("needs_human.answered", 5, id="c2"),
               ev("handoff.approved", 4), ev("escalation.answered", 3),
               ev("merge.completed", 30 - 30 + 1, gate="g0", ticket="Z"),                     # 1 Dec: last week
               ev("needs_human.answered", 1, id="c0")]
        r = compute(evs, today=T)
        self.assertEqual((r["merged"], r["touches"]), (2, 5))
        self.assertEqual(r["by_kind"], {"answers": 3, "merges": 1, "handoffs": 1})
        self.assertEqual(r["per_ticket"], 2.5)
        self.assertEqual((r["prev_merged"], r["prev_per_ticket"]), (1, 2.0))

    def test_nothing_merged_is_none_not_zero(self):
        r = compute([ev("needs_human.answered", 7)], today=T)
        self.assertIsNone(r["per_ticket"])
        self.assertEqual(r["touches"], 1)

    def test_feature_registered(self):
        self.assertIn("attention", [f.id for f in features.FEATURES])


if __name__ == "__main__":
    unittest.main()
