"""v0.82.0 core mode (`pipeline.mode: core`, the core_v2 plugin): the strong model compiles the ticket into spec items and
frozen acceptance tests (red before the change), one builder session with the strong model as advisor, the kit's prove
step (checks, frozen tests untouched, no tests weakened), one strong-model spec check with one fix round, then an amber
`spec` row at the merge gate. No reviewer or security-auditor; disputes on a frozen test go to the strong model."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL
from agentickit import ext
from agentickit.plugins.core_v2 import flow as F

from _support import git
from test_v08075_lean_proof import Checks, _Task, _ledger, _repo, ROUTING

CORE = "git:\n  merge_mode: kit\npipeline:\n  mode: core\nproof:\n  contract: off\n  mutation: off\ncore:\n  preset: full\n"
TICKET = "## ticket E1-T1\nAdd `double(x)`.\n- double(2) is 4\n- double of a negative number stays negative"
SPEC = {"items": [{"n": 1, "text": "double(2) is 4", "verify": "test", "tests": ["tests/test_double.py::test_two"]},
                  {"n": 2, "text": "negatives stay negative", "verify": "test", "tests": ["tests/test_double.py::test_neg"]},
                  {"n": 3, "text": "looks right on the phone", "verify": "manual"}],
        "files": ["lib/"], "approach": "a function in lib/double.py", "risks": ["none"]}
TESTS = "from lib.double import double\n\ndef test_two():\n    assert double(2) == 4\n\ndef test_neg():\n    assert double(-1) < 0\n"
CODE = {"lib/__init__.py": "", "lib/double.py": "def double(x):\n    return 2 * x\n"}


def _commit(cwd, files, msg):
    for p, body in files.items():
        (cwd / p).parent.mkdir(parents=True, exist_ok=True)
        (cwd / p).write_text(body, encoding="utf-8")
    git(cwd, "add", "-A")
    git(cwd, "commit", "-qm", msg)
    return git(cwd, "rev-parse", "HEAD").strip()[:12]


class Runner:
    """Script per role: each entry is the reply text, or fn(cwd) -> reply text (it may write and commit)."""

    def __init__(self, workdir, script, checks=None):
        self.workdir = workdir
        self.script = {k: list(v) for k, v in script.items()}
        self.calls, self.prompts, self.kw = [], [], []
        self.donegate = None
        self.checks = checks if checks is not None else Checks(([False] if "spec-writer" in script else []) + [True] * 9)

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.calls.append((role, model, resume_sid, effort))
        self.prompts.append((role, prompt))
        self.kw.append((role, kw))
        x = self.script[role].pop(0)
        text = x(cwd) if callable(x) else x
        return {"text": text, "session_id": f"sid-{role}", "rc": 0}


def spec_writer(cwd):
    (cwd / ".agentickit" / "spec").mkdir(parents=True, exist_ok=True)
    sha = _commit(cwd, {".agentickit/spec/E1-T1.json": json.dumps(SPEC), "tests/test_double.py": TESTS}, "spec: E1-T1")
    return f"wrote the spec\nFINAL: SPEC {sha}"


def builder(files=None, msg="double"):
    def f(cwd):
        sha = _commit(cwd, files or CODE, msg)
        return f"built it\nFINAL: BUILT {sha}"
    return f


def check(verdicts, security=None):
    d = {"items": [{"n": i + 1, "verdict": v, "why": f"why {i + 1}"} for i, v in enumerate(verdicts)]}
    if security is not None:
        d["security"] = security
    return "Checked.\n" + json.dumps(d) + "\nFINAL: CHECKED"


def _go(w, script, checks=None, routing=None, ticket=TICKET, security=""):
    ext.reset()
    r = Runner(w, script, checks)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, routing or ROUTING, ticket, security, "main"))
    return out, r


class Settings(unittest.TestCase):
    def test_defaults_and_coercion(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "core:\n  preset: full\n  advisor: false\n  fix_rounds: 9\n  effort:\n    full: max\n  strong_model: fable\n")
            s = F.settings(w)
            self.assertEqual(s["advisor"], "off")
            self.assertEqual(s["fix_rounds"], 3)
            self.assertEqual(s["effort"], {"light": "low", "standard": "medium", "full": "max"})
            self.assertEqual(F.strong_model(s), "claude-fable-5-2")
            self.assertEqual(F.strong_model({"strong_model": "opus"}), "opus")

    def test_core_is_a_pipeline_mode_that_routes_like_lean_at_the_gates(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            self.assertEqual(PL.applies(w, "E1-T1", "standard", "kit"), (True, ""))
            self.assertTrue(PL.lean_routed(w, "E1-T1"))
            from agentickit.settings_schema import FIELDS
            f = [x for x in FIELDS if x.get("path") == "pipeline.mode"][0]
            self.assertEqual(f["choices"], ["standard", "strong", "kit"])   # v0.84.0: core stays settable by hand


class Pure(unittest.TestCase):
    def test_parse_spec(self):
        s = F.parse_spec(json.dumps(SPEC))
        self.assertEqual([i["n"] for i in s["items"]], [1, 2, 3])
        self.assertEqual(s["items"][2]["verify"], "manual")
        for bad in ("", "[]", "{}", '{"items": []}', '{"items": [{"text": ""}]}', "not json"):
            self.assertIsNone(F.parse_spec(bad), bad)

    def test_parse_check(self):
        sp = F.parse_spec(json.dumps(SPEC))
        r = F.parse_check("noise {not json} " + check(["met", "partly", "not"]), sp)
        self.assertTrue(r["readable"])
        self.assertEqual([x["n"] for x in r["open"]], [2])        # the manual item never counts as open
        r = F.parse_check(json.dumps({"items": [{"n": 1, "verdict": "met"}]}), sp)
        self.assertEqual(r["items"][1]["verdict"], "unknown")
        self.assertEqual([x["n"] for x in r["open"]], [2])
        r = F.parse_check("no json at all", sp)
        self.assertFalse(r["readable"])
        self.assertEqual(len(r["open"]), 2)
        r = F.parse_check(check(["met", "met", "met"], ["a.py:3 shell injection"]), sp)
        self.assertEqual(r["security"], ["a.py:3 shell injection"])

    def test_brief_caps_and_lists_frozen_tests(self):
        sp = F.parse_spec(json.dumps(SPEC))
        b = F.spec_brief(sp, {"commit": "abc123", "tests": {"tests/test_double.py": "h"}}, 6000)
        self.assertIn("1. double(2) is 4", b)
        self.assertIn("(checked by hand)", b)
        self.assertIn("`tests/test_double.py`", b)
        self.assertIn("FINAL: DISPUTE", b)
        long = dict(sp, approach="x" * 9000)
        self.assertIn("cut to the brief's size limit", F.spec_brief(long, {}, 1000))

    def test_frozen_changes_and_outside_plan(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "t.py").write_bytes(b"a\n")
            (p / "u.py").write_bytes(b"b\n")
            fr = {"tests": {"t.py": F.file_hash(p / "t.py"), "u.py": F.file_hash(p / "u.py")}}
            (p / "t.py").write_bytes(b"a\r\n")                           # line ends alone are not a change
            self.assertEqual(F.frozen_changes(p, fr), [])
            (p / "t.py").write_text("changed\n", encoding="utf-8")
            (p / "u.py").unlink()
            self.assertEqual(F.frozen_changes(p, fr), ["t.py (changed)", "u.py (deleted)"])
        out = F.outside_plan(["lib/a.py", "src/b.py", "tests/test_x.py", ".agentickit/spec/x.json"], {"files": ["lib/"]}, PL.is_test_path)
        self.assertEqual(out, ["src/b.py"])
        self.assertEqual(F.outside_plan(["x.py"], {"files": []}, PL.is_test_path), [])

    def test_gate_row(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            self.assertIsNone(F.gate_row(w, "E1-T1"))
            PL.ledger_append(w, "E1-T1", ["SPEC-CHECK: open — 1/2 met; item 2 partly: x"])
            r = F.gate_row(w, "E1-T1")
            self.assertEqual((r["id"], r["ok"], r["warn"]), ("spec", True, True))
            PL.ledger_append(w, "E1-T1", ["SPEC-CHECK: ok — 2/2 items met at abc"])
            self.assertFalse(F.gate_row(w, "E1-T1")["warn"])
            self.assertEqual(ext.call("spec.gate_row", w, "E1-T1")["id"], "spec")


class Flow(unittest.TestCase):
    def test_compile_build_prove_check(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            out, r = _go(w, {"spec-writer": [spec_writer], "coder": [builder()], "spec-checker": [check(["met", "met", "met"])]})
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertEqual([c[0] for c in r.calls], ["spec-writer", "coder", "spec-checker"])
            self.assertEqual(r.calls[0][1], "opus")                       # the strong model compiles
            self.assertEqual(r.calls[1][1], "sonnet")                     # the builder
            self.assertEqual(r.calls[1][3], "medium")                     # effort by tier (standard)
            self.assertEqual(r.kw[1][1].get("extra_args"), ["--advisor", "opus"])
            self.assertIsNone(r.kw[0][1].get("agent_def"))               # role and agent definition are both spec-writer
            bp = r.prompts[1][1]
            self.assertIn("## The spec", bp)
            self.assertIn("Frozen acceptance tests", bp)
            self.assertIn("advisor", bp)
            self.assertNotIn("npx next start", bp)                        # no web-server hint in core mode
            fr = F.load_frozen(w, "E1-T1")
            self.assertEqual(list(fr["tests"]), ["tests/test_double.py"])
            self.assertTrue(fr["red"])                                    # the checks were red at the spec commit
            led = _ledger(w)
            self.assertIn("SPEC: 3 items, 1 frozen test file(s)", led)
            self.assertIn("SPEC-CHECK: ok — 3/3 items met", led)
            self.assertNotIn("reviewer", " ".join(c[0] for c in r.calls))
            self.assertTrue((w / ".claude" / "agents" / "spec-writer.md").exists())

    def test_spec_tests_green_on_base_are_flagged(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            out, r = _go(w, {"spec-writer": [spec_writer], "coder": [builder()], "spec-checker": [check(["met", "met", "met"])]},
                         checks=Checks([True] * 6))
            self.assertIn("already pass before the change", _ledger(w))
            self.assertFalse(F.load_frozen(w, "E1-T1")["red"])

    def test_a_changed_frozen_test_goes_back_and_is_put_right(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            cheat = dict(CODE, **{"tests/test_double.py": "def test_two():\n    assert True\n"})

            def fix(cwd):
                git(cwd, "checkout", F.load_frozen(w, "E1-T1")["commit"], "--", "tests/test_double.py")
                return builder({"lib/double.py": "def double(x):\n    return x + x\n"}, "restore")(cwd)
            out, r = _go(w, {"spec-writer": [spec_writer], "coder": [builder(cheat), fix],
                             "spec-checker": [check(["met", "met", "met"])]})
            self.assertEqual([c[0] for c in r.calls], ["spec-writer", "coder", "coder", "spec-checker"])
            self.assertIn("Frozen acceptance tests were changed: tests/test_double.py (changed)", r.prompts[2][1])
            self.assertEqual(r.calls[2][2], "sid-coder")                  # the same session fixes it
            self.assertIn("prove ok", _ledger(w))

    def test_a_miss_goes_back_once_then_an_amber_row(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            out, r = _go(w, {"spec-writer": [spec_writer], "coder": [builder(), builder({"lib/x.py": "y = 1\n"}, "more")],
                             "spec-checker": [check(["met", "not", "met"]), check(["met", "partly", "met"])]})
            self.assertEqual([c[0] for c in r.calls], ["spec-writer", "coder", "spec-checker", "coder", "spec-checker"])
            self.assertIn("item 2: not — why 2", r.prompts[3][1])
            led = _ledger(w)
            self.assertIn("SPEC-CHECK: open — 2/3 met; item 2 partly", led)
            self.assertTrue(F.gate_row(w, "E1-T1")["warn"])
            self.assertIn("RESULT: COMPLETE", out["text"])

    def test_dispute_upheld_and_allowed(self):
        for verdict, expect in (("FINAL: UPHOLD the ticket asks for it", "upheld"), ("FINAL: ALLOW use -2", "allowed")):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
                w = _repo(d, CORE)
                out, r = _go(w, {"spec-writer": [spec_writer],
                                 "coder": ["FINAL: DISPUTE tests/test_double.py — the negative case contradicts the ticket", builder()],
                                 "spec-checker": [verdict, check(["met", "met", "met"])]})
                self.assertEqual([c[0] for c in r.calls], ["spec-writer", "coder", "spec-checker", "coder", "spec-checker"])
                self.assertIn("rule on a disputed acceptance test", r.prompts[2][1])
                self.assertIn("def test_neg", r.prompts[2][1])           # the checker reads the disputed file
                self.assertIn(f"dispute on tests/test_double.py {expect}", _ledger(w))
                fr = F.load_frozen(w, "E1-T1")
                self.assertEqual("tests/test_double.py" in fr["tests"], expect == "upheld")

    def test_light_tickets_skip_the_compile_and_the_check(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            out, r = _go(w, {"coder": [builder()]}, routing={**ROUTING, "tier": "light"})
            self.assertEqual([c[0] for c in r.calls], ["coder"])
            self.assertEqual(r.calls[0][3], "low")
            self.assertNotIn("## The spec", r.prompts[0][1])

    def test_security_required_without_a_spec_is_checked_from_the_ticket(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE + "  spec: off\n")
            out, r = _go(w, {"coder": [builder()], "spec-checker": [check(["met", "met"], [])]},
                         security="REQUIRED — touches auth")
            self.assertEqual([c[0] for c in r.calls], ["coder", "spec-checker"])
            self.assertIn('"security"', r.prompts[1][1])
            led = _ledger(w)
            self.assertIn("SPEC-CHECK: ok — 2/2", led)
            self.assertIn("security: PASS", led)

    def test_security_findings_keep_the_row_amber(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE + "  spec: off\n")
            out, r = _go(w, {"coder": [builder(), builder({"lib/y.py": "z = 2\n"}, "fix")],
                             "spec-checker": [check(["met", "met"], ["lib/double.py:2 eval of input"]),
                                              check(["met", "met"], ["lib/double.py:2 still"])]},
                         security="REQUIRED — touches auth")
            self.assertIn("Security problems:", r.prompts[2][1])
            self.assertIn("SPEC-CHECK: open", _ledger(w))
            self.assertNotIn("security: PASS", _ledger(w))

    def test_questions_from_the_compile_hand_off(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            out, r = _go(w, {"spec-writer": ["NEEDS HUMAN: [DECISION] round or floor? | OPTIONS: round | floor\nFINAL: BLOCKED a choice"]})
            self.assertIn("RESULT: HANDOFF", out["text"])
            self.assertEqual([c[0] for c in r.calls], ["spec-writer"])

    def test_no_spec_file_means_the_builder_works_from_the_ticket(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            out, r = _go(w, {"spec-writer": ["FINAL: SPEC abc"], "coder": [builder()]}, checks=Checks([True] * 4))
            self.assertIn("compile skipped", _ledger(w))
            self.assertNotIn("## The spec", r.prompts[1][1])
            self.assertIn("RESULT: COMPLETE", out["text"])

    def test_a_ticket_that_runs_again_keeps_its_spec(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE)
            _go(w, {"spec-writer": [spec_writer], "coder": [builder()], "spec-checker": [check(["met", "met", "met"])]})
            out, r = _go(w, {"coder": [builder({"lib/z.py": "q = 1\n"}, "again")], "spec-checker": [check(["met", "met", "met"])]},
                         checks=Checks([True] * 4))
            self.assertEqual([c[0] for c in r.calls], ["coder", "spec-checker"])
            self.assertIn("spec kept", _ledger(w))

    def test_advisor_off_and_on_another_tool(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE + "  advisor: off\n  spec: off\n")
            out, r = _go(w, {"coder": [builder()]})
            self.assertIsNone(r.kw[0][1].get("extra_args"))
            self.assertNotIn("You have an advisor", r.prompts[0][1])

    def test_feature_off_falls_back_to_lean(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, CORE + "features:\n  core_v2: off\n")
            from agentickit import features
            if features.on(w, "core_v2"):
                self.skipTest("features are switched another way in this build")
            out, r = _go(w, {"coder": [builder()], "reviewer": ["FINAL: PASS"]})
            self.assertIn("ROUTE: lean — the core_v2 feature is off, so the older lean flow runs", _ledger(w))


if __name__ == "__main__":
    unittest.main()
