"""v0.39: phone pairing (QR + one-time code), PIN before removing a device, suggested answers."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path

from agentickit import suggest as SG


def _w():
    w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir(); return w


class Suggest(unittest.TestCase):
    def test_options_are_free_haiku_otherwise_cached(self):
        w = _w()
        calls = []
        async def runner(cmd):
            calls.append(cmd)
            return json.dumps({"result": 'Sure:\n```json\n["Leave them out.", "Include them with a deleted_at column.", "Leave them out."]\n```', "total_cost_usd": 0.0011})
        r = asyncio.run(SG.suggest(w, {"id": "a", "question": "Which format?", "options": ["ISO 8601", "locale"]}, runner=runner))
        self.assertEqual((r["source"], r["items"], calls), ("options", ["ISO 8601", "locale"], []))
        card = {"id": "b", "question": "Include deleted outages in the CSV?", "ticket": "", "options": []}
        r = asyncio.run(SG.suggest(w, card, runner=runner))
        self.assertEqual(r["items"], ["Leave them out.", "Include them with a deleted_at column."]); self.assertEqual(r["cost"], 0.0011)
        self.assertIn("haiku", calls[0]); self.assertEqual(calls[0][calls[0].index("--tools") + 1], "")
        asyncio.run(SG.suggest(w, card, runner=runner)); self.assertEqual(len(calls), 1)   # cached
        self.assertEqual(asyncio.run(SG.suggest(w, {"id": "c", "question": "fyi", "kind": "info"}, runner=runner))["items"], [])
        self.assertEqual(SG.parse("no json here"), [])


if __name__ == "__main__":
    unittest.main()
