"""v0.80.42 (BUGS-T10): a ledger block says which file it read, the commit it wants and what it saw — and points at
PASS lines sitting in a file nothing reads (seen live: agents wrote `<ticket>.ledger.md`, the block named neither file
nor commit, managers guessed, and the kit's own diagnosis notes then told later runs to use `.ledger.md`)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _support import KitRepo, commit, tempdir, write

from agentickit import diagnosis, suggest
from agentickit.donegate import DoneGate, correct_stray_advice, explain_ledger, ledger_fact, stray_ledgers
from agentickit.native import build_manager_prompt

LEDGER = ".brain/runs/E9-T1.md"
STRAY = ".brain/runs/E9-T1.ledger.md"


class GateMessage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.k = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.k.close()
        self._tmp.cleanup()

    def _gate(self, head: str):
        k = self.k
        k.fleet.start("t1", "backend", str(k.wt))
        k.fleet.update("t1", current_ticket=k.ticket)
        msg = f"Done.\n\nRESULT: COMPLETE\nTICKET: {k.ticket}\nBRANCH: {k.branch}\nCOMMIT: {head}\nSUMMARY: unit"
        return DoneGate(k.repo, k.log, k.fleet).evaluate_complete("t1", msg)

    def test_pass_only_in_a_stray_file_is_named_and_not_accepted(self):
        sha = commit(self.k.wt, "E9-T1: data", {"data/rows.json": "[1]\n"})
        write(self.k.repo / STRAY, f"- review | PASS | {sha} | reviewer\n- security | PASS | {sha} | auditor\n")
        write(self.k.repo / LEDGER, f"- code | PASS | {sha[:7]} | tests\n")
        dec, why, _ = self._gate(sha)
        self.assertEqual(dec, "block")
        self.assertIn("no review PASS", why)                       # the old wording stays (cards match on it)
        self.assertIn(f"`{LEDGER}` (main repo)", why)
        self.assertIn(sha, why)                                     # the full commit it wants
        self.assertIn(f"`{STRAY}`", why)
        self.assertIn("don't read", why)

    def test_pass_for_another_commit_is_listed_as_such(self):
        old = commit(self.k.wt, "first", {"src/a.py": "a = 1\n"})
        write(self.k.repo / LEDGER, f"- review | PASS | {old[:7]} | first review\n")
        new = commit(self.k.wt, "more code", {"src/a.py": "a = 2\n"})
        dec, why, _ = self._gate(new)
        self.assertEqual(dec, "block")
        self.assertIn(f"PASS for {old[:7]} (another commit)", why)
        self.assertIn(new, why)

    def test_fail_at_head_is_shown(self):
        sha = commit(self.k.wt, "code", {"src/a.py": "a = 1\n"})
        write(self.k.repo / LEDGER, f"- review | FAIL | {sha} | MAJOR left\n")
        _, why, _ = self._gate(sha)
        self.assertIn(f"FAIL for {sha[:12]}", why)
        self.assertNotIn("(another commit)", why)

    def test_missing_ledger_says_where_to_write(self):
        sha = commit(self.k.wt, "code", {"src/a.py": "a = 1\n"})
        dec, why, _ = self._gate(sha)
        self.assertEqual(dec, "block")
        self.assertIn("(main repo: missing)", why)
        self.assertIn(f"Write the line in `{LEDGER}`", why)

    def test_pass_at_head_in_the_right_file_still_passes(self):
        for form in (lambda s: s[:7], lambda s: s):                 # short and full SHA, worktree copy
            sha = commit(self.k.wt, "code", {"src/a.py": f"a = '{form('x')}'\n" + str(id(form))})
            write(self.k.wt / LEDGER, f"- code | PASS | {form(sha)} | ok\n- review | PASS | {form(sha)} | ok\n")
            dec, why, _ = self._gate(sha)
            self.assertEqual(dec, "allow", why)

    def test_merge_gate_names_the_file_and_the_stray(self):
        sha = commit(self.k.wt, "code", {"src/a.py": "a = 1\n"})
        ok, why = self.k.merges.pipeline_check(self.k.ticket)
        self.assertFalse(ok)
        self.assertIn(f"read `{LEDGER}`", why)
        self.assertTrue(why.startswith("no ledger"))
        write(self.k.repo / LEDGER, f"- code | PASS | {sha[:7]} | ok\n")
        write(self.k.repo / STRAY, f"- review | PASS | {sha[:7]} | ok\n")
        ok, why = self.k.merges.pipeline_check(self.k.ticket)
        self.assertFalse(ok)
        self.assertTrue(why.startswith("ledger missing PASS for"))
        self.assertIn(f"`{STRAY}`, which nothing reads", why)


class Helpers(unittest.TestCase):
    def test_stray_ledgers_doesnt_mix_tickets(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write(d / ".brain/runs/AB-16.ledger.md", "- review | PASS | abcdef1 | x\n")
            write(d / ".brain/runs/AB-1.ledger.md", "- review | PASS | abcdef1 | x\n")
            write(d / ".brain/runs/AB-1.notes.md", "nothing\n")
            self.assertEqual(stray_ledgers([d], ".brain/runs/AB-1.md", "AB-1"), [".brain/runs/AB-1.ledger.md"])
            self.assertEqual(stray_ledgers([d], ".brain/runs/AB-16.md", "AB-16"), [".brain/runs/AB-16.ledger.md"])

    def test_explain_with_custom_ledger_path(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write(d / "logs/T1.md", "- review | PASS | 1234567 | ok\n")
            t = explain_ledger(d, "logs/T1.md", "T1", None, "1234567abcdef", "review")
            self.assertIn("`logs/T1.md` (main repo)", t)
            self.assertIn("PASS for 1234567.", t)

    def test_fact_and_correction(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertIn("`.brain/runs/AB-17.md`", ledger_fact(d, "AB-17"))
            good = "- Spawn the reviewer first."
            self.assertEqual(correct_stray_advice(good, d, "AB-17"), good)
            bad = "- Write the line in `.brain/runs/AB-17.ledger.md`."
            fixed = correct_stray_advice(bad, d, "AB-17")
            self.assertTrue(fixed.startswith(bad))                   # never rewritten, only corrected after
            self.assertIn("Advice above that names another ledger file is wrong", fixed)

    def test_manager_brief_names_the_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write(d / "BACKLOG.md", "# b\n")
            p = build_manager_prompt(None, d, ticket="AB-16", merge_mode="kit")
            want = str((d / ".brain/runs/AB-16.md").resolve())
            self.assertIn(f"The ledger is exactly `{want}`", p)
            self.assertIn(f"Read the run ledger `{want}`", p)
            self.assertNotIn("{{LEDGER}}", p)

    def test_diagnosis_gets_the_fact_and_corrects_its_advice(self):
        seen = {}

        def call(prompt, **_k):
            seen["prompt"] = prompt
            return "## Next run\n- Write the PASS into `.brain/runs/AB-17.ledger.md`.\nROOT: gate format unknown"

        class Log:
            pass
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            orig = diagnosis.build_case
            diagnosis.build_case = lambda *a, **k: "case text"
            try:
                out = diagnosis.run(d, Log(), "t1", "AB-17", "blocked", {}, call=call)
            finally:
                diagnosis.build_case = orig
            self.assertIn("Kit fact: the run ledger is `.brain/runs/AB-17.md`", seen["prompt"])
            note = (d / out["path"]).read_text(encoding="utf-8")
            self.assertIn("Advice above that names another ledger file is wrong", note)
            self.assertIn("Advice above that names another ledger file is wrong", out["next"])

    def test_suggestion_context_has_the_fact(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            write(d / "BACKLOG.md", "# b\n")
            c = suggest.context(d, {"ticket": "AB-19", "question": "The done-gate says there's no review PASS. Where does it read the ledger?"})
            self.assertIn("`.brain/runs/AB-19.md`", c)
            c2 = suggest.context(d, {"ticket": "AB-19", "question": "Which colour for the button?"})
            self.assertNotIn("Kit fact", c2)


if __name__ == "__main__":
    unittest.main()
