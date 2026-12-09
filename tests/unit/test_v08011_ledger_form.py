"""v0.80.11: the done gate says when a PASS it accepts is not in the form the merge reads (seen live: "Reviewer PASS
(SPEC OK) on <commit>" passed the gate, the merge did not read it, the kit ran review and security a second time).
Warn-first for one release: the run is still allowed."""
from __future__ import annotations

import unittest
from pathlib import Path

from _support import KitRepo, commit, tempdir, write

from agentickit.donegate import DoneGate

LEDGER = ".brain/runs/E9-T1.md"


class LedgerForm(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir(); self.k = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.k.close(); self._tmp.cleanup()

    def _gate(self, text):
        k = self.k
        sha = commit(k.wt, "E9-T1: the data", {"data/rows.json": "[1]\n"})
        write(k.repo / LEDGER, text.replace("SHA", sha[:7]))
        k.fleet.start("t1", "backend", str(k.wt)); k.fleet.update("t1", current_ticket=k.ticket)
        msg = f"Done.\n\nRESULT: COMPLETE\nTICKET: {k.ticket}\nBRANCH: {k.branch}\nCOMMIT: {sha}\nSUMMARY: unit"
        return DoneGate(k.repo, k.log, k.fleet).evaluate_complete("t1", msg)

    def test_free_text_pass_is_allowed_with_a_warning(self):
        dec, why, checks = self._gate("Reviewer PASS (SPEC OK) on SHA\n")
        self.assertEqual(dec, "allow", why)
        w = [c for c in checks if c["id"] == "review_line"]
        self.assertEqual(len(w), 1); self.assertIsNone(w[0]["ok"]); self.assertIn("- review | PASS | <commit>", w[0]["detail"])
        notes = [e for e in self.k.log.list_events("t1") if str(getattr(e.type, "value", e.type)) == "run.notification"]
        self.assertTrue(any("review PASS is not in the form" in (e.data or {}).get("text", "") for e in notes))

    def test_the_table_form_has_no_warning(self):
        dec, why, checks = self._gate("- review | PASS | SHA | read the diff\n")
        self.assertEqual(dec, "allow", why)
        self.assertFalse([c for c in checks if c["id"] == "review_line"])

    def test_the_pair_form_has_no_warning(self):
        dec, why, checks = self._gate("review PASS SHA; qa PASS SHA\n")
        self.assertEqual(dec, "allow", why)
        self.assertFalse([c for c in checks if c["id"] == "review_line"])


if __name__ == "__main__":
    unittest.main()
