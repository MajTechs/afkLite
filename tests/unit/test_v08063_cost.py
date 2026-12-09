"""v0.80.63 where the money went on two real projects (3 and 10 days of runs): the coder on opus was
75-80 % of all spend, at 130-160k context per turn. Standard-tier coder on sonnet; sessions compact at 100k."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentickit import model_routing as MR

NOPLAN = {"available": False}


class StandardCoderOnSonnet(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(MR.DEFAULT_TABLE["roles"]["coder"], {"light": "sonnet", "standard": "sonnet", "full": "@heavy"})
        self.assertGreaterEqual(MR.TABLE_VERSION, 24)

    def _v23(self, coder_standard):
        d = Path(tempfile.mkdtemp())
        p = d / ".agentickit" / "models.json"
        p.parent.mkdir(parents=True)
        t = json.loads(json.dumps(MR.DEFAULT_TABLE))
        t["v"] = 23
        t["roles"]["coder"]["standard"] = coder_standard
        p.write_text(json.dumps(t))
        return d, p

    def test_untouched_v23_table_moves_to_sonnet(self):
        d, p = self._v23("@heavy")
        r = MR.resolve(d, "standard", plan_snapshot=NOPLAN)
        self.assertEqual(r["roles"]["coder"], "sonnet")
        t = json.loads(p.read_text())
        self.assertEqual((t["v"], t["roles"]["coder"]["standard"]), (MR.TABLE_VERSION, "sonnet"))
        self.assertTrue((d / ".agentickit" / "models.v23.json").exists())      # the old table, kept
        self.assertEqual(MR.resolve(d, "full", plan_snapshot=NOPLAN)["roles"]["coder"], "opus")   # full keeps opus

    def test_your_choice_stays(self):
        d, p = self._v23("opus")
        self.assertEqual(MR.resolve(d, "standard", plan_snapshot=NOPLAN)["roles"]["coder"], "opus")
        self.assertEqual(json.loads(p.read_text())["roles"]["coder"]["standard"], "opus")


class CompactAt100k(unittest.TestCase):
    def test_default(self):
        from agentickit import ctxwindow as C
        from agentickit.config_file import DEFAULTS
        from agentickit.settings_schema import FIELDS
        self.assertEqual(C.COMPACT_AT, 100_000)
        self.assertEqual(DEFAULTS["context"]["compact_at"], 100000)
        self.assertEqual(next(f for f in FIELDS if f["path"] == "context.compact_at")["default"], 100000)


if __name__ == "__main__":
    unittest.main()
