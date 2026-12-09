"""v0.80.65 the pipeline sized to the ticket: on our test project 7-9 stage sessions ran for a two-line function
($0.37-0.55, 3-4 min). Docs / chore tickets without risk run lean; small ones get no architect and one review session
(code + security + language checks) on Sonnet. Risky words, security paths, tier: full or an earlier failure: full pipeline."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL

from _support import init_repo
from test_v028 import Runner, _Task, ROUTING, _ledger

SMALL = ("## E1-T1 | todo | P1 | add count_digits | deps: -\n  kind: feature\n"
         "  • new file src/digits.py; count_digits(text) returns the number of 0-9\n"
         "  • tests cover empty and mixed text\n")
BIG = SMALL + "".join(f"  • rule {i}: something else to do\n" for i in range(5))
ROUTING2 = {**ROUTING, "roles": {**ROUTING["roles"], "architect": "sonnet"}}


def _go(w, ticket, script, sec="REQUIRED"):   # no security globs set: every ticket
    r = Runner(w, script)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING2, ticket, sec, "dev"))
    return out, r


class Helpers(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(PL.acceptance_items(SMALL), 2)
        self.assertEqual(PL.ticket_kind(SMALL), "feature")
        cfg = PL.DEFAULTS
        self.assertTrue(PL.small_ticket(SMALL, cfg))
        self.assertFalse(PL.small_ticket(BIG, cfg))
        self.assertFalse(PL.small_ticket("## E1-T1 | todo | P1 | x | deps: -\n", cfg))   # no items: we can't tell
        self.assertFalse(PL.small_ticket(SMALL + "x" * 2000, cfg))
        self.assertEqual((cfg["lean_kinds"], cfg["small_items"], cfg["small_review_model"]), (["docs", "chore"], 3, "sonnet"))


class OwnTicket(unittest.TestCase):
    def test_reads_the_board_not_the_package(self):
        w = Path(tempfile.mkdtemp())
        (w / "BACKLOG.md").write_text("## E1 — e\n- E1-T1 | todo | P1 | add x | deps: -\n  kind: feature\n  • one\n  - two\n", encoding="utf-8")
        own = PL.own_ticket(w, "E1-T1")
        self.assertEqual((PL.acceptance_items(own), PL.ticket_kind(own)), (2, "feature"))
        self.assertTrue(PL.small_ticket(own, PL.DEFAULTS))
        package = own + "\n## Rules\n" + "never commit a password or secret; " * 80     # the kit's own text: not the ticket's
        self.assertTrue(PL.risk(w, "E1-T1", package))
        self.assertFalse(PL.risk(w, "E1-T1", own))
        self.assertEqual(PL.own_ticket(w, "E9-T9"), "")


class Sized(unittest.TestCase):
    def test_small_ticket_one_review_no_architect(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = init_repo(Path(d))
            out, r = _go(w, SMALL, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertNotIn("architect", r.calls)
            self.assertNotIn("security-auditor", r.calls)
            self.assertEqual(r.calls.count("reviewer"), 1)
            self.assertEqual(r.models["reviewer"], "sonnet")
            self.assertIn("Also check (security)", r.prompts["reviewer"][0])
            led = _ledger(w)
            self.assertIn("SIZE: small", led)
            self.assertIn("review+security: PASS", led)                 # the merge gate reads both stages from it

    def test_big_or_risky_ticket_full_pipeline(self):
        for t in (BIG, SMALL.replace("count_digits(text)", "the password reset token")):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
                w = init_repo(Path(d))
                out, r = _go(w, t, {"architect": ["FINAL: DESIGNED"], "coder": ["FINAL: BUILT <sha>"],
                                    "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
                self.assertIn("architect", r.calls)
                self.assertIn("security-auditor", r.calls)
                self.assertNotIn("SIZE: small", _ledger(w))

    def test_security_paths_full_pipeline(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = init_repo(Path(d))
            out, r = _go(w, SMALL, {"architect": ["FINAL: DESIGNED"], "coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                                    "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]}, sec="REQUIRED (src/auth/)")
            self.assertIn("security-auditor", r.calls)
            self.assertIn("architect", r.calls)

    def test_docs_ticket_runs_lean(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = init_repo(Path(d))
            out, r = _go(w, SMALL.replace("kind: feature", "kind: docs"), {"coder": ["FINAL: BUILT <sha>"], "security-auditor": ["FINAL: PASS"]})
            self.assertEqual(r.calls, ["coder", "security-auditor"])          # lean keeps its security review
            self.assertIn("ROUTE: lean — kind docs", _ledger(w))
            self.assertTrue(PL.lean_routed(w, "E1-T1"))

    def test_lean_fix_rounds_stay_on_the_lean_model(self):
        class BlockOnce:
            n = 0

            def evaluate_complete(self, task_id, text):
                self.n += 1
                return ("block", "something small", []) if self.n == 1 else ("allow", "", [])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = init_repo(Path(d))
            r = Runner(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"], "security-auditor": ["FINAL: PASS"]}, BlockOnce())
            asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING2, SMALL.replace("kind: feature", "kind: docs"), "REQUIRED", "dev"))
            self.assertEqual(r.calls.count("coder"), 2)
            self.assertEqual(r.models["coder"], "sonnet")                     # was the escalation model (opus)

    def test_done_gate_waives_review_for_lean(self):
        import inspect
        from agentickit import donegate
        src = inspect.getsource(donegate)
        self.assertIn("lean route: no review stage", src)
        self.assertLess(src.index("_lr(self.workdir, ticket)"), src.index('at = stage_pass("review")'))

    def test_merge_gate_accepts_review_plus_security(self):
        from agentickit.merges import _PAIR_VERDICT, _line_verdict
        ln = "- 2026-11-26 10:00 review+security: PASS abcdef123456 (kit pipeline)"
        self.assertEqual(_line_verdict(ln), "pass")


if __name__ == "__main__":
    unittest.main()
