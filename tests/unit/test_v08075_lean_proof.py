"""v0.80.75 lean is the default; lean gets one review session; the kit tests the tests (contract + mutation, proof.py)."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL
from agentickit import proof as P

from _support import init_repo, git

PY = f'"{sys.executable}"'


class _Task:
    id = "t1"


class Checks:
    """Fake pre-merge checks for the pipeline; `entries` are the real commands proof.py runs on its throwaway copies."""

    def __init__(self, oks: list, entries: list | None = None):
        self.oks = list(oks)
        self.runs = 0
        self.entries = entries or []

    def _cfg(self):
        return {"pre_merge": self.entries}

    async def run_pre_merge(self, task_id, ticket, cwd, branch):
        self.runs += 1
        ok = self.oks.pop(0) if self.oks else True
        return {"ok": ok, "items": [{"name": "tests", "ok": ok, "summary": "1 failed" if not ok else "all passed"}]}

    def red_brief_section(self, res):
        return "## Pre-merge checks red\ntests: 1 failed"


class Runner:
    def __init__(self, workdir: Path, script: dict, checks=None, files=None):
        self.workdir = workdir
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, str, str]] = []
        self.prompts: list[tuple[str, str]] = []
        self.donegate = None
        self.checks = checks
        self.files = list(files or [])     # per coder BUILT: {path: text} to write before committing

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.calls.append((role, model, resume_sid))
        self.prompts.append((role, prompt))
        text = self.script[role].pop(0)
        if role == "coder" and "FINAL: BUILT" in text:
            fs = self.files.pop(0) if self.files else {f"f{len(self.calls)}.txt": "x"}
            for path, body in fs.items():
                (cwd / path).parent.mkdir(parents=True, exist_ok=True)
                (cwd / path).write_text(body, encoding="utf-8")
            git(cwd, "add", "-A"); git(cwd, "commit", "-qm", "work")
            text = text.replace("<sha>", git(cwd, "rev-parse", "HEAD").strip()[:12])
        return {"text": text, "session_id": f"sid-{role}-{model}", "rc": 0}


ROUTING = {"roles": {"architect": "opus", "coder": "opus", "reviewer": "opus", "qa": "sonnet", "security-auditor": "sonnet"},
           "efforts": {}, "skip": [], "tier": "standard"}


def _repo(d, cfg="git:\n  merge_mode: kit\nproof:\n  contract: off\n  mutation: off\n"):
    w = init_repo(Path(d))
    (w / ".agentickit").mkdir(exist_ok=True)
    if "pipeline:" not in cfg:          # v0.84.0 these tests cover the older lean flow, kept as `lean-legacy`
        cfg += "pipeline:\n  mode: lean-legacy\n"
    elif "  mode:" not in cfg.split("pipeline:", 1)[1].split("\n\S", 1)[0]:
        cfg = cfg.replace("pipeline:\n", "pipeline:\n  mode: lean-legacy\n", 1)
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


def _run(w, script, checks=None, security="", files=None):
    r = Runner(w, script, checks if checks is not None else Checks([True, True, True, True]), files)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, "## ticket E1-T1\n- [ ] it works", security, "main"))
    return out, r


def _ledger(w):
    return (w / ".brain/runs/E1-T1.md").read_text(encoding="utf-8")


class LeanDefault(unittest.TestCase):
    def test_legacy_lean_mode_has_one_review(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "")
            s = PL.settings(w)
            self.assertEqual(s["mode"], "lean")
            self.assertTrue(s["lean_review"])
            self.assertEqual(s["lean_review_model"], "sonnet")

    def test_lean_routed_only_when_the_kit_drives(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "git:\n  merge_mode: agent\n")
            self.assertFalse(PL.lean_routed(w, "E1-T1"))     # a manager-run project keeps its reviews at the gates
            (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\n", encoding="utf-8")
            self.assertTrue(PL.lean_routed(w, "E1-T1"))

    def test_review_pass_is_one_extra_session(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["looks right\nFINAL: PASS"]})
            self.assertEqual([(c[0], c[1]) for c in r.calls], [("coder", "sonnet"), ("reviewer", "sonnet")])
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertRegex(_ledger(w), r"review: PASS [0-9a-f]{12} \(lean\)")
            rp = dict(r.prompts)["reviewer"]
            self.assertIn("## Review pack", rp)
            self.assertIn("Flag correctness gaps, not style", rp)
            self.assertIn("SECURITY: ESCALATE", rp)                  # the quick security checklist

    def test_review_rework_goes_back_to_the_same_coder_then_a_short_check(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["[BLOCKER] a.go:3 off by one\nFINAL: REWORK 1 blocker", "fixed\nFINAL: PASS"]})
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "coder", "reviewer"])
            self.assertEqual(r.calls[2][2], "sid-coder-sonnet")       # the coder's own session
            self.assertEqual(r.calls[3][2], "sid-reviewer-sonnet")    # the reviewer's own session, diff of the fix only
            self.assertIn("off by one", r.prompts[2][1])
            self.assertIn("after one rework", _ledger(w))

    def test_review_still_open_holds_the_merge(self):
        from agentickit.merges import _LEAN_REVIEW_RE
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                     "reviewer": ["[BLOCKER] x\nFINAL: REWORK 1", "[BLOCKER] x still\nFINAL: REWORK 1"]})
            text = _ledger(w)
            self.assertIn("REWORK open (lean)", text)
            last = [m.group(1) for m in (_LEAN_REVIEW_RE.search(l) for l in text.splitlines()) if m]
            self.assertTrue(last[-1].startswith("REWORK"))
            self.assertIsNone(_LEAN_REVIEW_RE.search("- x review: PASS abc (kit pipeline)"))

    def test_required_security_rides_in_the_one_review(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["FINAL: PASS"]}, security="REQUIRED (src/auth/**)")
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer"])     # no separate auditor session
            self.assertIn("security review is yours too", dict(r.prompts)["reviewer"])
            self.assertRegex(_ledger(w), r"review\+security: PASS [0-9a-f]{12} \(lean\)")

    def test_escalate_line_calls_the_security_review(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SECURITY: ESCALATE new shell call\nFINAL: PASS"],
                              "security-auditor": ["FINAL: PASS"]})
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "security-auditor"])
            self.assertIn("ESCALATED by the code review", _ledger(w))

    def test_review_off_is_the_v049_flow(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "git:\n  merge_mode: kit\npipeline:\n  lean_review: false\nproof:\n  contract: off\n  mutation: off\n")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"]})
            self.assertEqual([c[0] for c in r.calls], ["coder"])


class Mutants(unittest.TestCase):
    def test_candidates_skip_strings_comments_and_generics(self):
        self.assertEqual([c[0] for c in P.candidates("if a == b && c < d {")], ["== → !=", "< → >=", "&& → ||"])
        self.assertEqual(P.candidates('x := "a == b" // y == z'), [])
        self.assertEqual(P.candidates("    # if a != b:"), [])
        self.assertEqual(P.candidates("List<String> xs = a < b;"), [])
        self.assertEqual(P.candidates("ch <- v"), [])
        self.assertEqual([c[0] for c in P.candidates("return x >= 0 or done")], [">= → <", "or → and"])

    def test_plan_spreads_over_files_then_lines(self):
        lines = [("a.go", 1, "if a == b && c < d {"), ("a.go", 2, "ok := v > 3"), ("b.py", 5, "return x >= 0 or done")]
        got = [(m["file"], m["line"]) for m in P.plan(lines, 4)]
        self.assertEqual(got[:3], [("a.go", 1), ("b.py", 5), ("a.go", 2)])
        self.assertEqual(len(P.plan(lines, 99)), 6)
        self.assertEqual(P.plan(lines, 0), [])

    def test_apply_and_restore(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            root = Path(d)
            (root / "m.py").write_text("def f(a, b):\n    return a > b\n", encoding="utf-8")
            m = P.plan([("m.py", 2, "    return a > b")], 1)[0]
            orig = P.apply_mutant(root, m)
            self.assertIn("return a <= b", (root / "m.py").read_text(encoding="utf-8"))
            P.restore(root, m, orig)
            self.assertIn("return a > b", (root / "m.py").read_text(encoding="utf-8"))
            moved = dict(m, orig="something else")
            self.assertIsNone(P.apply_mutant(root, moved))     # the line changed: not applied

    def test_rework_and_ledger_text(self):
        mut = {"state": "weak", "killed": 2, "survived": [{"file": "m.py", "line": 2, "op": "> → <=", "orig": "return a > b"}]}
        t = P.rework_text({"state": "green", "via": "fail-first"}, mut)
        self.assertIn("PASS on the code before your change", t)
        self.assertIn("m.py:2", t)
        line = P.ledger_line({"state": "ok", "via": "contract"}, mut)
        self.assertTrue(line.startswith("PROOF: weak"))
        self.assertIn("mutation 2/3 caught", line)
        self.assertTrue(P.ledger_line({"state": "ok", "via": "contract"}, {"state": "ok", "killed": 3, "survived": []}).startswith("PROOF: ok"))

    def test_test_entries_pick_the_tests(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "")
            es = [{"name": "vet", "cmd": "go vet ./..."}, {"name": "test", "cmd": "go test ./..."}]
            self.assertEqual([e["name"] for e in P.test_entries(w, es)], ["test"])
            self.assertEqual([e["name"] for e in P.test_entries(w, [{"name": "build", "cmd": "make"}])], ["build"])
            (w / ".agentickit" / "config.yaml").write_text("proof:\n  checks: [vet]\n", encoding="utf-8")
            self.assertEqual([e["name"] for e in P.test_entries(w, es)], ["vet"])


def _proj(d):
    """A tiny Python project whose test check passes only when the tests pass."""
    w = init_repo(Path(d))
    (w / ".agentickit").mkdir(exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text("", encoding="utf-8")
    (w / "run_tests.py").write_text(
        "import sys, glob, importlib.util\nsys.path.insert(0, '.')\nbad = 0\n"
        "for f in sorted(glob.glob('tests/test_*.py')):\n"
        "    spec = importlib.util.spec_from_file_location('t', f); m = importlib.util.module_from_spec(spec)\n"
        "    try:\n        spec.loader.exec_module(m)\n"
        "        for k in dir(m):\n            if k.startswith('test_'):\n                getattr(m, k)()\n"
        "    except Exception as e:\n        print('FAIL', f, e); bad += 1\n"
        "sys.exit(1 if bad else 0)\n", encoding="utf-8")
    (w / "tests").mkdir()
    (w / "tests" / "test_base.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    git(w, "add", "-A"); git(w, "commit", "-qm", "base")
    return w


ENTRIES = [{"name": "test", "cmd": f"{PY} run_tests.py", "timeout_minutes": 2}]


class ProofOnRealTrees(unittest.TestCase):
    def test_contract_commit_red_then_mutation_catches_and_misses(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            base = git(w, "rev-parse", "HEAD").strip()
            git(w, "checkout", "-qb", "afk/E1-T1")
            (w / "tests" / "test_cmp.py").write_text("from cmp import bigger\n\ndef test_bigger():\n    assert bigger(2, 1)\n    assert not bigger(1, 2)\n", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", "contract: tests for bigger")
            (w / "cmp.py").write_text("def bigger(a, b):\n    return a > b\n\ndef flag():\n    return True\n", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", "bigger")
            head = git(w, "rev-parse", "HEAD").strip()
            c = P.contract_check(w, w, base, head, "E1-T1", ENTRIES)
            self.assertEqual((c["state"], c["via"]), ("ok", "contract"), c)
            m = P.mutation_check(w, w, base, head, "E1-T1", ENTRIES)
            self.assertEqual(m["killed"], 1, m)                       # a > b → a <= b is caught
            self.assertEqual([x["op"] for x in m["survived"]], ["True → False"])   # flag() has no test
            self.assertEqual(m["state"], "weak")
            self.assertFalse((w / ".agentickit" / "proof").exists() and any((w / ".agentickit" / "proof").iterdir()))

    def test_fail_first_without_contract_and_green_tests_are_weak(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            base = git(w, "rev-parse", "HEAD").strip()
            git(w, "checkout", "-qb", "afk/E1-T2")
            (w / "lib.py").write_text("def two():\n    return 2\n", encoding="utf-8")
            (w / "tests" / "test_lib.py").write_text("def test_runs():\n    assert 1 + 1 == 2\n", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", "two")
            head = git(w, "rev-parse", "HEAD").strip()
            c = P.contract_check(w, w, base, head, "E1-T2", ENTRIES)
            self.assertEqual((c["state"], c["via"]), ("green", "fail-first"), c)   # the test passes without lib.py
            (w / "tests" / "test_lib.py").write_text("from lib import two\n\ndef test_two():\n    assert two() == 2\n", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", "real test")
            head = git(w, "rev-parse", "HEAD").strip()
            self.assertEqual(P.contract_check(w, w, base, head, "E1-T2", ENTRIES)["state"], "ok")

    def test_no_tests_added(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            base = git(w, "rev-parse", "HEAD").strip()
            (w / "lib.py").write_text("X = 1\n", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", "x")
            self.assertEqual(P.contract_check(w, w, base, git(w, "rev-parse", "HEAD").strip(), "E1", ENTRIES)["state"], "none")


class ProofInLean(unittest.TestCase):
    def test_weak_tests_go_back_once_and_the_row_turns_amber(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\npipeline:\n  mode: lean-legacy\n  lean_review: false\n"
                                                           "proof:\n  mutants: 3\n", encoding="utf-8")
            files = [{"lib.py": "def big(a, b):\n    return a > b\n", "tests/test_lib.py": "def test_x():\n    assert True\n"},
                     {"tests/test_lib.py": "def test_x():\n    assert True\n\ndef test_y():\n    assert 1\n"}]
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"]},
                          checks=Checks([True, True, True], ENTRIES), files=files)
            self.assertEqual([c[0] for c in r.calls], ["coder", "coder"])
            self.assertEqual(r.calls[1][2], "sid-coder-sonnet")
            self.assertIn("PASS on the code before your change", r.prompts[1][1])
            self.assertIn("lib.py:2", r.prompts[1][1])
            self.assertIn("## Contract first", r.prompts[0][1])
            text = _ledger(w)
            self.assertIn("PROOF: weak", text)
            self.assertIn("(after one rework)", text)
            row = P.gate_row(w, "E1-T1")
            self.assertTrue(row["warn"])
            self.assertEqual(row["id"], "proof")

    def test_strong_tests_pass_without_rework(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _proj(d)
            (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\npipeline:\n  mode: lean-legacy\n  lean_review: false\n", encoding="utf-8")
            files = [{"lib.py": "def big(a, b):\n    return a > b\n",
                      "tests/test_lib.py": "from lib import big\n\ndef test_big():\n    assert big(2, 1)\n    assert not big(1, 1)\n"}]
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"]}, checks=Checks([True], ENTRIES), files=files)
            self.assertEqual([c[0] for c in r.calls], ["coder"])
            self.assertIn("PROOF: ok", _ledger(w))
            self.assertFalse(P.gate_row(w, "E1-T1")["warn"])

    def test_off_means_no_brief_and_no_row(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "git:\n  merge_mode: kit\nproof:\n  contract: off\n  mutation: off\n")
            self.assertEqual(PL._proof_brief(w), "")
            self.assertIsNone(P.gate_row(w, "E1-T1"))


class Notice(unittest.TestCase):
    def test_standard_default_notice_once_for_projects_that_ran(self):   # v0.84.0
        from agentickit.config_file import lean_default_moved
        for cfg, want in (("git:\n  merge_mode: kit\n", True), ("pipeline:\n  mode: lean\n", True),
                          ("pipeline:\n  mode: kit\n", False), ("pipeline:\n  mode: strong\n", False)):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
                w = Path(d)
                (w / ".agentickit").mkdir()
                (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
                (w / ".agentickit" / "events.db").write_bytes(b"x" * 300_000)
                self.assertEqual(lean_default_moved(w), want, cfg)
                self.assertFalse(lean_default_moved(w))

if __name__ == "__main__":
    unittest.main()
