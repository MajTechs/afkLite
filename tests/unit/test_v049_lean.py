"""v0.49 lean mode: one coder session per ticket, the kit's checks decide, one escalation on red. v0.84.0: `lean` was
retired from pipeline.mode; this flow stays as `lean-legacy`, the fallback when the core_v2 feature is off."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL

from _support import init_repo, git


class _Task:
    id = "t1"


class Runner:
    def __init__(self, workdir: Path, script: dict, checks: list | None = None, gate=None):
        self.workdir = workdir
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, str, str]] = []          # (role, model, resume)
        self.donegate = gate
        self.checks = Checks(checks) if checks is not None else None

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.calls.append((role, model, resume_sid))
        text = self.script[role].pop(0)
        if role == "coder" and "FINAL: BUILT" in text:
            (cwd / f"f{len(self.calls)}.txt").write_text("x", encoding="utf-8")
            git(cwd, "add", "-A"); git(cwd, "commit", "-qm", "work")
            text = text.replace("<sha>", git(cwd, "rev-parse", "HEAD").strip()[:12])
        return {"text": text, "session_id": f"sid-{role}-{model}", "rc": 0}


class Checks:
    def __init__(self, oks: list):
        self.oks = list(oks)
        self.runs = 0

    async def run_pre_merge(self, task_id, ticket, cwd, branch):
        self.runs += 1
        ok = self.oks.pop(0) if self.oks else True
        return {"ok": ok, "items": [{"name": "tests", "ok": ok, "summary": "1 failed" if not ok else "all passed", "tail": "AssertionError"}]}

    def red_brief_section(self, res):
        return "## Pre-merge checks red\ntests: 1 failed\nAssertionError"


ROUTING = {"roles": {"architect": "opus", "coder": "opus", "reviewer": "opus", "qa": "sonnet", "security-auditor": "sonnet"},
           "efforts": {}, "skip": [], "tier": "full"}


def _repo(d, cfg="pipeline:\n  mode: lean-legacy\n"):
    w = init_repo(Path(d))
    (w / ".agentickit").mkdir(exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


def _run(w, script, checks=None, security=""):
    r = Runner(w, script, checks)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, "## ticket E1-T1", security, "main"))
    return out, r


class Lean(unittest.TestCase):
    def test_applies_to_every_tier(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            self.assertEqual(PL.applies(w, "E1-T1", "full", "kit"), (True, ""))
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  mode: kit\n  manager_tiers: [full]\n", encoding="utf-8")
            self.assertFalse(PL.applies(w, "E1-T1", "full", "kit")[0])

    def test_green_first_time_is_one_cheap_session(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"]}, checks=[True])
            self.assertEqual(out["kind"], "result"); self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertEqual(r.calls, [("coder", "sonnet", "")])     # no architect, reviewer, qa, manager
            self.assertIn("lean: sonnet → checks green", (w / ".brain/runs/E1-T1.md").read_text(encoding="utf-8"))

    def test_red_fix_round_then_escalate(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>", "FINAL: BUILT <sha>"]}, checks=[False, False, True])
            self.assertEqual([(c[0], c[1]) for c in r.calls], [("coder", "sonnet"), ("coder", "sonnet"), ("coder", "opus")])
            self.assertEqual(r.calls[1][2], "sid-coder-sonnet")       # the fix round continues the same session
            self.assertEqual(r.calls[2][2], "")                       # escalation is a fresh session on the branch
            self.assertIn("escalated to opus → checks green", out["text"])

    def test_no_escalation_when_off_and_red_still_returns(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "pipeline:\n  mode: lean-legacy\n  lean_model: opus\n  lean_escalate: none\n  lean_fix_rounds: 0\n")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"]}, checks=[False])
            self.assertEqual(r.calls, [("coder", "opus", "")])
            self.assertIn("not green", out["text"])     # the pre-merge gate refuses it later; the queue parks it

    def test_blocked_coder_escalates_and_needs_human_hands_off(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BLOCKED can't", "FINAL: BUILT <sha>"]}, checks=[True])
            self.assertEqual([c[1] for c in r.calls], ["sonnet", "opus"]); self.assertEqual(out["kind"], "result")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["NEEDS HUMAN: [DECISION] which currency?\nFINAL: BLOCKED"]}, checks=[True])
            self.assertEqual(len(r.calls), 1); self.assertIn("HANDOFF", out["text"])

    def test_security_lens_only_when_required(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "security-auditor": ["FINAL: PASS"]}, checks=[True],
                          security="REQUIRED (src/auth/**)")
            self.assertEqual([c[0] for c in r.calls], ["coder", "security-auditor"])


if __name__ == "__main__":
    unittest.main()


class Swe(unittest.TestCase):
    """The public-repo suite harness on a local repo: no history leaks, PR test files copied over, F2P/P2P graded."""

    def test_prepare_and_grade(self):
        import json, shutil, subprocess, sys
        from agentickit import evalswe, evalsuite
        if not shutil.which("git"):
            self.skipTest("git needed")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            d = Path(d)
            up = init_repo(d / "up")
            (up / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (up / "test_calc.py").write_text("from calc import add\n\ndef test_zero():\n    assert add(0, 0) == 0\n", encoding="utf-8")
            git(up, "add", "-A"); git(up, "commit", "-qm", "buggy")
            base = git(up, "rev-parse", "HEAD").strip()
            (up / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            git(up, "commit", "-qam", "THE FIX")
            case_dir = d / "cases" / "calc-1"
            (case_dir / "hidden" / "files").mkdir(parents=True)
            (case_dir / "hidden" / "files" / "test_calc.py").write_text("from calc import add\n\ndef test_zero():\n    assert add(0, 0) == 0\n\ndef test_add():\n    assert add(2, 3) == 5\n", encoding="utf-8")
            chk = '{py} -c "import sys; sys.path.insert(0, \'.\'); import calc; sys.exit(0 if calc.add(2, 3) == 5 else 1)"'
            zero = '{py} -c "import sys; sys.path.insert(0, \'.\'); import calc; sys.exit(0 if calc.add(0, 0) == 0 else 1)"'
            (case_dir / "case.json").write_text(json.dumps({"repo": str(up), "base": base, "lang": "python", "install": [],
                                                            "check": zero, "test_hint": "{py} -m pytest -q",
                                                            "fail_to_pass": [{"id": "test_add", "cmd": chk}],
                                                            "pass_to_pass": [{"id": "test_zero", "cmd": zero}]}), encoding="utf-8")
            (case_dir / "ISSUE.md").write_text("# add() subtracts\nadd(2, 3) gives -1.\n", encoding="utf-8")
            case = {"name": "calc-1", "dir": str(case_dir), "suite": "swe", "tier": "standard"}
            tmp = d / "run"; tmp.mkdir()
            repo = tmp / "repo"
            ctx = evalsuite._materialize(case, repo)
            self.assertTrue(Path(ctx["py"]).exists())
            log = git(repo, "log", "--oneline", "--all")
            self.assertNotIn("THE FIX", log); self.assertEqual(len(log.strip().splitlines()), 1)
            self.assertIn("add() subtracts", (repo / "BACKLOG.md").read_text(encoding="utf-8"))
            self.assertIn(ctx["py"], (repo / "BACKLOG.md").read_text(encoding="utf-8"))
            self.assertEqual(evalswe.check_entry(case, ctx)[0]["name"], "tests")
            h = evalswe.grade(case, repo, tmp)
            self.assertEqual((h["passed"], h["total"]), (1, 2))          # unresolved: F2P fails, P2P passes
            self.assertIn("test_add", (repo / "test_calc.py").read_text(encoding="utf-8"))   # PR test file copied over
            (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            h = evalswe.grade(case, repo, tmp)
            self.assertEqual((h["passed"], h["total"]), (2, 2))
            self.assertIn("ISSUE.md", evalswe.plain_prompt(case, ctx))


class Apps(unittest.TestCase):
    def test_apps_suite_listed_and_peek_flag(self):
        from agentickit import evalsuite
        cs = {c["name"]: c for c in evalsuite.cases(None, "apps")}
        self.assertEqual(sum(1 for n in cs if n.startswith("ledgerly-")), 10)
        self.assertEqual(sum(1 for n in cs if n.startswith("shelf-")), 10)
        self.assertFalse(any(n.startswith("_") for n in cs))
        for c in cs.values():       # reference / careless fixes never ship with the kit (an agent on the same PC could read them)
            self.assertFalse((Path(c["dir"]) / "hidden" / "fix.patch").exists(), c["name"])
            self.assertFalse((Path(c["dir"]) / "hidden" / "naive.patch").exists(), c["name"])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            repo = Path(d) / "repo"; (repo / ".agentickit").mkdir(parents=True)
            self.assertEqual(evalsuite.peeked(repo), [])
            (Path(d) / "plain.jsonl").write_text('{"tool":"Read","path":"C:/x/agentickit/evals/apps/shelf-01/hidden/files/tests/_hidden_01.test.js"}', encoding="utf-8")
            self.assertIn("_hidden_", evalsuite.peeked(repo))


class LeanInfra(unittest.TestCase):
    def test_dead_session_is_not_a_verdict(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            r = Runner(w, {"coder": ["You've hit your limit · resets 7pm"]}, [True])
            with self.assertRaises(PL.Exceptional):
                asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, "## ticket E1-T1", "", "main"))
            self.assertEqual(len(r.calls), 1)        # no escalation burnt on a dead session

    def test_merge_gate_waives_review_in_lean(self):
        from agentickit.merges import _ledger_verdicts
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d)
            from agentickit import merges as MG
            mc = MG.MergeCoordinator.__new__(MG.MergeCoordinator)
            mc.workdir = w
            mc._cfg = lambda: {"ledger_path": ".brain/runs/{ticket}.md"}
            (w / ".brain/runs").mkdir(parents=True, exist_ok=True)
            (w / ".brain/runs/E1-T1.md").write_text("- code | PASS | abc | kit pre-merge checks: tests\n", encoding="utf-8")
            self.assertEqual(mc.pipeline_check("E1-T1", security_required=False), (True, ""))
            self.assertFalse(mc.pipeline_check("E1-T1", security_required=True)[0])   # security still required where it applies
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  mode: kit\n", encoding="utf-8")
            self.assertFalse(mc.pipeline_check("E1-T1", security_required=False)[0])
