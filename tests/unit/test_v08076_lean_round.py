"""v0.80.76 lean: medium effort; proof + review at once with one combined rework; acceptance checklist; proven
findings tagged with rules (→ a check after N tickets); verify.md in the briefs; `afk test`; the kit waits on long jobs;
a missing security pass goes to the auditor, never to the coder; proof skips error-check lines and runs only the
changed Go packages."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL
from agentickit import proof as P

from _support import git
from test_v08075_lean_proof import ENTRIES, Checks, Runner, _Task, _ledger, _proj, _repo, _run, ROUTING


class EffortAndBriefs(unittest.TestCase):
    def test_lean_sessions_run_at_the_lean_effort(self):
        seen = []

        class R(Runner):
            async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
                seen.append((role, effort))
                return await super()._stage_session(task, role, prompt, cwd, env, model, effort, resume_sid, **kw)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            r = R(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["FINAL: PASS"]}, Checks([True] * 4))
            routing = {**ROUTING, "efforts": {"coder": "high", "reviewer": "high"}}
            asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, routing, "## ticket E1-T1\n- [ ] it works", "", "main"))
            self.assertEqual(seen, [("coder", "medium"), ("reviewer", "medium")])
            cp = dict(r.prompts)["coder"]
            self.assertIn("afk test", cp)
            self.assertIn("FINAL: WAITING", cp)
            self.assertIn("Never write review or security lines", cp)

    def test_verify_guide_reaches_coder_and_reviewer_but_not_the_bare_template(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            p, made = P.verify_init(w)
            self.assertTrue(made)
            self.assertFalse(P.verify_init(w)[1])
            self.assertEqual(P.verify_brief(w), "")                       # placeholders say nothing
            p.write_text("# How to verify\n## Start it\n- Run: `make run`\n| Export | src/export/ | File → Export | a CSV appears |\n",
                         encoding="utf-8")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["FINAL: PASS"]})
            pr = dict(r.prompts)
            self.assertIn("File → Export", pr["coder"])
            self.assertIn("File → Export", pr["reviewer"])


class ReviewRules(unittest.TestCase):
    def test_review_asks_for_acceptance_evidence_and_proven_findings(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["AC: it works — met — test_it\nFINAL: PASS"]})
            rp = dict(r.prompts)["reviewer"]
            self.assertIn("AC: <item> — met|partly|not — <evidence>", rp)
            self.assertIn("Findings must be proven", rp)
            self.assertIn("(rule: unchecked-error)", rp)
            self.assertIn("ACCEPTANCE: 1 met, 0 partly, 0 not", _ledger(w))

    def test_a_pass_with_an_item_not_met_is_a_rework(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["AC: export works — met — t1\nAC: import works — not — no code\nFINAL: PASS",
                                           "AC: import works — met — t2\nFINAL: PASS"]})
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "coder", "reviewer"])
            self.assertIn("import works — not", r.prompts[2][1])
            self.assertIn("after one rework", _ledger(w))

    def test_marks_parse(self):
        m = PL.acceptance_marks("- AC: a — met — t\nAC: b – partly – unchecked\nAC: c - not met - none\nnoise")
        self.assertEqual((m["met"], m["partly"], m["not"]), (1, 1, 1))
        self.assertEqual(len(m["open"]), 2)

    def test_a_rule_that_keeps_coming_back_is_raised_once(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            line = "[MAJOR] a.go:3 error from Close ignored (rule: unchecked-error)\n[MINOR] b.go:1 x (rule: naming)"
            self.assertEqual(P.note_findings(w, "T1", line), [])
            self.assertEqual(P.note_findings(w, "T1", line), [])          # same ticket again: still one
            self.assertEqual(P.note_findings(w, "T2", line), [])
            hits = P.note_findings(w, "T3", line)
            self.assertEqual(sorted(h["rule"] for h in hits), ["naming", "unchecked-error"])
            self.assertEqual(hits[0]["tickets"], ["T1", "T2", "T3"])
            self.assertEqual(P.note_findings(w, "T4", line), [])          # asked once

    def test_the_pipeline_alerts_when_a_rule_reaches_the_count(self):
        from agentickit import alerts
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "git:\n  merge_mode: kit\nproof:\n  contract: off\n  mutation: off\n  rule_after: 2\n")
            P.note_findings(w, "E0", "[MAJOR] x.go:1 y (rule: unchecked-error)")
            _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["[MINOR] a.go:2 z (rule: unchecked-error)\nFINAL: PASS"]})
            titles = [a["title"] for a in alerts._load(w)]
            self.assertTrue(any("unchecked-error" in t and "make it a check" in t for t in titles), titles)


class CombinedRound(unittest.TestCase):
    def test_proof_and_review_findings_go_back_in_one_rework(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\npipeline:\n  mode: lean-legacy\nproof:\n  mutants: 3\n", encoding="utf-8")
            files = [{"lib.py": "def big(a, b):\n    return a > b\n", "tests/test_lib.py": "def test_x():\n    assert True\n"},
                     {"tests/test_lib.py": "from lib import big\n\ndef test_x():\n    assert big(2, 1)\n    assert not big(1, 1)\n"}]
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["[MAJOR] lib.py:2 untested (rule: missing-test)\nFINAL: REWORK 1", "FINAL: PASS"]},
                          checks=Checks([True] * 6, ENTRIES), files=files)
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "coder", "reviewer"])
            fix = r.prompts[2][1]
            self.assertIn("The review sent it back", fix)
            self.assertIn("The kit checked your tests and found gaps", fix)
            text = _ledger(w)
            self.assertIn("review + proof rework → green", text)
            self.assertIn("review: PASS", text)
            self.assertIn("PROOF: ok", text)                              # the fixed tests are proven again

    def test_review_off_keeps_the_proof_round(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\npipeline:\n  mode: lean-legacy\n  lean_review: false\n", encoding="utf-8")
            files = [{"lib.py": "def big(a, b):\n    return a > b\n",
                      "tests/test_lib.py": "from lib import big\n\ndef test_big():\n    assert big(2, 1)\n    assert not big(1, 1)\n"}]
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"]}, checks=Checks([True], ENTRIES), files=files)
            self.assertEqual([c[0] for c in r.calls], ["coder"])
            self.assertIn("PROOF: ok", _ledger(w))


class Security(unittest.TestCase):
    def test_a_rework_that_adds_a_risky_path_gets_the_security_review(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "git:\n  merge_mode: kit\nproof:\n  contract: off\n  mutation: off\nsecurity_globs: ['auth/**']\n")
            files = [{"a.txt": "x"}, {"auth/login.py": "x = 1\n"}]
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["[BLOCKER] a.txt:1 wrong (rule: x)\nFINAL: REWORK", "FINAL: PASS"],
                              "security-auditor": ["FINAL: PASS"]}, files=files)
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "coder", "reviewer", "security-auditor"])
            self.assertRegex(_ledger(w), r"security: PASS [0-9a-f]{12} \(lean\)")

    def test_done_gate_security_block_runs_the_auditor_not_the_coder(self):
        class Gate:
            def __init__(self):
                self.n = 0

            def evaluate_complete(self, task_id, text):
                self.n += 1
                return ("block", "security pass required", [{"id": "security", "ok": False, "detail": "x"}])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            r = Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["FINAL: PASS"], "security-auditor": ["FINAL: PASS"]},
                       Checks([True] * 4))
            r.donegate = Gate()
            asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, "## ticket E1-T1\n- [ ] it works", "", "main"))
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "security-auditor"])
            self.assertIn("done-gate → security review", _ledger(w))


class Waits(unittest.TestCase):
    def test_the_kit_waits_on_a_long_job_and_resumes_the_coder(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            (w / ".agentickit-scratch").mkdir()
            (w / ".agentickit-scratch" / "job.log").write_text("step 1\nstep 2\nJOB DONE\n", encoding="utf-8")
            out, r = _run(w, {"coder": ["started it\nFINAL: WAITING .agentickit-scratch/job.log UNTIL JOB DONE MAX 1",
                                        "FINAL: BUILT <sha>"], "reviewer": ["FINAL: PASS"]})
            self.assertEqual([c[0] for c in r.calls], ["coder", "coder", "reviewer"])
            self.assertEqual(r.calls[1][2], "sid-coder-sonnet")
            self.assertIn("JOB DONE", r.prompts[1][1])
            self.assertIn("the pattern appeared", r.prompts[1][1])
            self.assertIn("WAIT: FINAL: WAITING", _ledger(w))

    def test_a_file_outside_the_worktree_is_refused(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            msg = asyncio.run(PL._lean_wait(Path(d), {"text": "FINAL: WAITING ../../etc/passwd UNTIL root"}, 1))
            self.assertIn("only on a file inside the worktree", msg)


class ProofSpeed(unittest.TestCase):
    def test_error_checks_are_not_mutated(self):
        self.assertEqual(P.candidates("\tif err != nil {"), [])
        self.assertEqual(P.candidates("    if x is None:"), [])
        self.assertEqual(P.candidates("  if (v === undefined) return;"), [])
        self.assertTrue(P.candidates("    if a > b:"))

    def test_go_tests_narrow_to_the_changed_packages(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "")
            es = [{"name": "test", "cmd": "go test ./... -count=1"}, {"name": "vet", "cmd": "go vet ./..."}]
            got = P.narrow(w, es, ["internal/a/x.go", "cmd/b/main_test.go", "README.md"])
            self.assertEqual(got[0]["cmd"], "go test ./cmd/b ./internal/a -count=1")
            self.assertEqual(got[1]["cmd"], "go vet ./...")
            self.assertEqual(P.narrow(w, es, ["README.md"])[0]["cmd"], "go test ./... -count=1")   # no Go file: all
            (w / ".agentickit" / "config.yaml").write_text("proof:\n  narrow: off\n", encoding="utf-8")
            self.assertEqual(P.narrow(w, es, ["internal/a/x.go"])[0]["cmd"], "go test ./... -count=1")

    def test_afk_test_runs_the_test_checks_and_shows_failures_only(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            (w / ".agentickit" / "config.yaml").write_text(
                "checks:\n  pre_merge:\n    - name: test\n      cmd: " + json.dumps(ENTRIES[0]["cmd"]) + "\n", encoding="utf-8")
            r = P.quick_test(w, w, "")
            self.assertTrue(r["ok"], r)
            (w / "tests" / "test_bad.py").write_text("def test_bad():\n    assert 1 == 2, 'expected two'\n", encoding="utf-8")
            r = P.quick_test(w, w, "")
            self.assertFalse(r["ok"])
            self.assertIn("FAIL test", r["text"])
            self.assertIn("expected two", r["text"])


class LearningsAge(unittest.TestCase):
    def test_an_old_lesson_shows_as_aging_until_a_check_enforces_it(self):
        from datetime import datetime
        from agentickit import learnstore as LS, lessons as L
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "")
            old = "2026-01-01T00:00:00"
            LS._save(w, {"items": [
                {"id": "l1", "text": "Use the retry helper for the payments client", "state": "verified", "how": "by you",
                 "first": old, "promoted": old, "tickets": []},
                {"id": "l2", "text": "Close response bodies in the fetcher", "state": "verified", "how": "by you",
                 "first": old, "promoted": "2026-11-20T00:00:00", "tickets": []}]})
            now = datetime(2026, 12, 3)
            aging = [x["id"] for x in L.check_items(w, now) if x["kind"] == "aging"]
            self.assertEqual(aging, ["l1"])
            L.as_check(w, "l1", "lint: retry-helper")
            self.assertEqual([x["id"] for x in L.check_items(w, now) if x["kind"] == "aging"], [])
            self.assertNotIn("l1", L.brief_ids(w, ""))
            with self.assertRaises(ValueError):
                L.as_check(w, "l2", "  ")
            self.assertEqual(len(LS.load_proposals(w)["items"]), 2)        # nothing archived for you


if __name__ == "__main__":
    unittest.main()
