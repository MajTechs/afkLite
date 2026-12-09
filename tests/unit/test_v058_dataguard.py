"""v0.58 data classification + PII guard."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path


def _td() -> Path:
    d = Path(tempfile.mkdtemp())
    (d / ".agentickit").mkdir()
    return d


class Hooks(unittest.TestCase):
    def test_read_matcher_waits_long(self):
        from agentickit import hooks as H
        w = _td()
        d = json.loads(H.settings_for_run(w, "t1", "http://127.0.0.1:7777").read_text(encoding="utf-8"))
        pre = d["hooks"]["PreToolUse"]
        rd = [m for m in pre if "Read" in m["matcher"].split("|")]
        wr = [m for m in pre if "Write" in m["matcher"].split("|")]
        self.assertEqual(len(rd), 1); self.assertEqual(len(wr), 1)
        self.assertGreaterEqual(rd[0]["hooks"][0]["timeout"], H.DATA_WAIT_S)
        self.assertLess(wr[0]["hooks"][0]["timeout"], 60)

_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def _aadhaar(n11: str) -> str:
    """A Verhoeff-valid 12-digit number for tests (n11 = the first 11 digits)."""
    c = 0
    for i, x in enumerate(reversed([int(ch) for ch in n11])):
        c = DT._D[c][DT._P[(i + 1) % 8][x]]
    return n11 + str(_INV[c])


if __name__ == "__main__":
    unittest.main()
