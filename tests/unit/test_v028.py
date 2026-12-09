"""v0.28: cost leaks — lean session flags, per-stage cache TTL, delta checks instead of dying PASSes,
read-only QA + junior tester, fresh HEAD at the done-gate, spec-aware architect, worktree scratch."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL
from agentickit import config_file as CF

from _support import init_repo, git


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


class _Task:
    id = "t1"


class Runner:
    """Scripted stages; coder / test-writer commit for real (test-writer into tests/ unless told otherwise)."""
    def __init__(self, workdir, script, gate=None, writer_path="tests/t_new.test.js", qa_commits=False):
        self.workdir = workdir
        self.script = {k: list(v) for k, v in script.items()}
        self.calls, self.prompts, self.models = [], {}, {}
        self.donegate = gate
        self.writer_path = writer_path
        self.qa_commits = qa_commits

    def _commit(self, cwd, rel, msg):
        p = cwd / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{len(self.calls)}", encoding="utf-8")
        git(cwd, "add", "-A"); git(cwd, "commit", "-qm", msg)
        return git(cwd, "rev-parse", "HEAD").strip()

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.calls.append(role)
        self.prompts.setdefault(role, []).append(prompt)
        self.models[role] = model
        self.kw = getattr(self, "kw", {}); self.kw.setdefault(role, []).append({k: v for k, v in kw.items() if k != "first_turn"})
        self.order = getattr(self, "order", []); self.order.append(("start", role))
        ft = kw.get("first_turn")
        if ft is not None:
            await asyncio.sleep(0.01); ft.set()
        key = "test-writer" if role in ("test-writer",) or "write the missing tests" in prompt else role
        text = self.script[key].pop(0) if (key in self.script or not key.startswith("lang-")) else "FINAL: PASS"
        if "FINAL: BUILT" in text:
            rel = self.writer_path if key == "test-writer" else f"src/f{len(self.calls)}.js"
            text = text.replace("<sha>", self._commit(cwd, rel, "work")[:12])
        if role == "qa" and self.qa_commits:
            self._commit(cwd, "tests/qa_extra.test.js", "qa tests")
        return {"text": text, "session_id": f"sid-{role}", "rc": 0}


class Gate:
    def __init__(self):
        self.seen = []

    def evaluate_complete(self, task_id, text):
        self.seen.append(text)
        return ("allow", "", [])


ROUTING = {"roles": {"coder": "opus", "reviewer": "opus", "security-auditor": "sonnet", "qa": "sonnet"},
           "efforts": {}, "skip": [], "tier": "standard"}


def _cfg(w, text):
    (w / ".agentickit").mkdir(exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text(text, encoding="utf-8")


def _run(w, script, gate=None, ticket="## ticket E1-T1", **kw):
    r = Runner(w, script, gate, **kw)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, ticket, "REQUIRED (src/)", "dev"))
    return out, r


def _ledger(w):
    return (w / ".brain/runs/E1-T1.md").read_text(encoding="utf-8")


class DeltaChecks(unittest.TestCase):
    def test_passed_reviewer_does_a_delta_check_after_rework(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["SPEC: OK\nFINAL: REWORK 1 blocker", "SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS", "FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertIn("DELTA CHECK", r.prompts["security-auditor"][1])
            self.assertIn("RE-REVIEW", r.prompts["reviewer"][1])
            head = git(w, "rev-parse", "HEAD").strip()[:12]
            self.assertIn(f"security: PASS {head}", _ledger(w))        # PASS is current at the final head

    def test_done_gate_sees_the_real_head(self):
        with _td() as d:
            w = init_repo(Path(d))
            g = Gate()
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED", "FINAL: PASS"],
                              "security-auditor": ["FINAL: PASS", "FINAL: PASS"], "qa": ["FINAL: PASSED"]},
                          gate=g, qa_commits=True)
            head = git(w, "rev-parse", "HEAD").strip()[:12]
            self.assertIn(f"COMMIT: {head}", g.seen[-1])
            # QA's stray commit was delta-checked by every reviewer
            self.assertIn("DELTA CHECK", r.prompts["security-auditor"][-1])


class JuniorTester(unittest.TestCase):
    def test_gaps_spawn_test_writer_and_test_only_diff_carries_other_passes(self):
        with _td() as d:
            w = init_repo(Path(d)); _cfg(w, "pipeline:\n  gap_tests: test-writer\n")   # v0.80.69: the opt-in stage
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"],
                              "reviewer": ["SPEC: OK\nFINAL: ACCEPTED", "FINAL: PASS"],
                              "security-auditor": ["FINAL: PASS"],
                              "qa": ["TEST-GAP: undo after reload — tests/store.test.js\nFINAL: PASSED"],
                              "test-writer": ["FINAL: BUILT <sha>"]})
            self.assertEqual(out["kind"], "result")
            self.assertIn("undo after reload", r.prompts["test-writer"][0] if "test-writer" in r.prompts else r.prompts["coder"][-1])
            self.assertEqual(r.models.get("test-writer") or r.models.get("coder"), "sonnet")
            self.assertEqual(r.calls.count("security-auditor"), 1)                     # carried, not re-run
            self.assertIn("carried from", _ledger(w))
            self.assertIn("DELTA CHECK", r.prompts["reviewer"][-1])

    def test_writer_touching_source_gets_full_delta(self):
        with _td() as d:
            w = init_repo(Path(d)); _cfg(w, "pipeline:\n  gap_tests: test-writer\n")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"],
                              "reviewer": ["SPEC: OK\nFINAL: ACCEPTED", "FINAL: PASS"],
                              "security-auditor": ["FINAL: PASS", "FINAL: PASS"],
                              "qa": ["TEST-GAP: x\nFINAL: PASSED"], "test-writer": ["FINAL: BUILT <sha>"]},
                          writer_path="src/oops.js")
            self.assertEqual(r.calls.count("security-auditor"), 2)
            self.assertNotIn("carried from", _ledger(w))

    def test_no_gaps_no_writer(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertNotIn("test-writer", r.calls)
            self.assertEqual(r.calls.count("coder"), 1)

    def test_qa_prompt_is_read_only(self):
        with _td() as d:
            w = init_repo(Path(d))
            _, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                            "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertIn("read-only", r.prompts["qa"][0])
            self.assertIn(".agentickit-scratch", r.prompts["qa"][0])
            self.assertTrue((w / ".agentickit-scratch").is_dir())
            self.assertNotIn(".agentickit-scratch", git(w, "status", "--porcelain"))


class Helpers(unittest.TestCase):
    def test_spec_detection(self):
        self.assertTrue(PL.has_spec("- SPEC.md is the full specification"))
        self.assertTrue(PL.has_spec("see docs/api-spec.md"))
        self.assertFalse(PL.has_spec("Add a login button"))

    def test_test_paths(self):
        for p in ("tests/a.js", "src/__tests__/x.ts", "pkg/a_test.go", "test_x.py", "a.test.mjs", "b.spec.ts"):
            self.assertTrue(PL.is_test_path(p), p)
        for p in ("src/app.js", "contest.py", "latest/x.js"):
            self.assertFalse(PL.is_test_path(p), p)

    def test_gap_parse(self):
        self.assertEqual(PL.test_gaps("x\n- TEST-GAP: a\nTEST-GAP: b\n"), ["TEST-GAP: a", "TEST-GAP: b"])

    def test_architect_short_plan_when_spec(self):
        with _td() as d:
            w = init_repo(Path(d))
            routing = {**ROUTING, "roles": {**ROUTING["roles"], "architect": "sonnet"}}
            r = Runner(w, {"architect": ["plan\nFINAL: DESIGNED"], "coder": ["FINAL: BUILT <sha>"],
                           "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, routing, "- SPEC.md is the full specification", "REQUIRED", "dev"))
            self.assertIn("short plan only", r.prompts["architect"][0])


class LeanFlags(unittest.TestCase):
    def test_defaults(self):
        with _td() as d:
            w = Path(d)
            f = CF.lean_flags(w, stage=True)
            self.assertIn("--setting-sources", f); self.assertIn("project,local", f)
            self.assertIn("--exclude-dynamic-system-prompt-sections", f)
            self.assertIn("Task", f)
            self.assertNotIn("Task", CF.lean_flags(w))
            self.assertEqual(CF.stage_ttl(w, "reviewer"), "5m")
            self.assertEqual(CF.stage_ttl(w, "coder"), "1h")

    def test_opt_out(self):
        with _td() as d:
            w = Path(d)
            (w / ".agentickit").mkdir()
            (w / ".agentickit" / "config.yaml").write_text(
                "claude:\n  user_settings: true\n  static_prompt: false\n  stage_cache_ttl: 1h\n", encoding="utf-8")
            self.assertEqual(CF.lean_flags(w), [])
            self.assertEqual(CF.stage_ttl(w, "qa"), "1h")


class _Checks:
    def __init__(self, oks):
        self.oks = list(oks); self.n = 0

    async def run_pre_merge(self, task_id, ticket, worktree, branch, epic="", progress=None):
        self.n += 1
        ok = self.oks.pop(0) if self.oks else True
        return {"ok": ok, "items": [{"name": "tests", "ok": ok, "summary": "PASS" if ok else "2 failed", "tail": "boom"}]}

    def red_brief_section(self, res):
        return "tests: 2 failed\nboom"


def _install_agents(w):
    d = w / ".claude" / "agents"; d.mkdir(parents=True)
    (d / "reviewer.md").write_text("---\nname: reviewer\n---\nreview", encoding="utf-8")
    (d / "security-auditor.md").write_text("---\nname: security-auditor\n---\nSEC-RULES here", encoding="utf-8")
    git(w, "add", "-A"); git(w, "commit", "-qm", "agents")


class Topology(unittest.TestCase):
    def test_lenses_share_prefix_and_warm_first(self):
        with _td() as d:
            w = init_repo(Path(d)); _install_agents(w)
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.kw["security-auditor"][0].get("agent_def"), "reviewer")      # lens on the reviewer def
            self.assertEqual(r.models["security-auditor"], "sonnet")                          # its own routed model
            self.assertEqual(r.models["reviewer"], "opus")
            p1, p2 = r.prompts["reviewer"][0], r.prompts["security-auditor"][0]
            cut = p1.index("## Your stage: review")
            self.assertEqual(p1[:cut], p2[:cut])                                              # identical cached prefix
            self.assertIn("## Review pack", p1[:cut])
            self.assertIn("SEC-RULES here", p2)
            starts = [x[1] for x in r.order if x[0] == "start"]
            self.assertLess(starts.index("reviewer"), starts.index("security-auditor"))     # warm one first
            self.assertEqual(r.kw["reviewer"][0].get("max_turns"), 20)

    def test_lens_models_reviewer_puts_every_lens_on_reviewer_model(self):
        with _td() as d:
            w = init_repo(Path(d)); _install_agents(w)
            (w / ".agentickit").mkdir(exist_ok=True)
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  lens_models: reviewer\n", encoding="utf-8")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.models["security-auditor"], "opus")

    def test_separate_mode_keeps_own_agents(self):
        with _td() as d:
            w = init_repo(Path(d)); _install_agents(w)
            (w / ".agentickit").mkdir(exist_ok=True)
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  review_mode: separate\n", encoding="utf-8")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertNotIn("agent_def", r.kw["security-auditor"][0])
            self.assertEqual(r.models["security-auditor"], "sonnet")

    def test_red_checks_go_back_to_coder_before_any_review(self):
        with _td() as d:
            w = init_repo(Path(d))
            r = Runner(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                           "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            r.checks = _Checks([False, True])
            out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, "## t", "REQUIRED", "dev"))
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.calls[:2], ["coder", "coder"])                                 # no reviewer paid on red
            self.assertIn("boom", r.prompts["coder"][1])
            self.assertEqual(r.calls.count("reviewer"), 1)
            self.assertIn("## Your stage: review", r.prompts["reviewer"][0])                 # a full review, not a delta


class LanguageLenses(unittest.TestCase):
    def test_touched_language_gets_a_lens_session(self):
        with _td() as d:
            w = init_repo(Path(d)); _install_agents(w); _cfg(w, "pipeline:\n  language_lens_sessions: true\n")
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "lang-javascript": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertIn("lang-javascript", r.calls)
            self.assertNotIn("lang-python", r.calls)                                      # untouched: not loaded
            self.assertEqual(r.kw["lang-javascript"][0].get("agent_def"), "reviewer")
            self.assertIn("parseInt", r.prompts["lang-javascript"][0])
            self.assertIn("review:javascript: PASS", _ledger(w))

    def test_separate_mode_puts_checks_in_code_review(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertNotIn("lang-javascript", r.calls)
            self.assertIn("## Also check (javascript)", r.prompts["reviewer"][0])

    def test_coder_gets_repo_language_rules_and_off_switch(self):
        with _td() as d:
            w = init_repo(Path(d))
            for i in range(3):
                (w / f"m{i}.py").write_text("x = 1\n", encoding="utf-8")
            git(w, "add", "-A"); git(w, "commit", "-qm", "py")
            _, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                            "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertIn("## Language rules", r.prompts["coder"][0]); self.assertIn("pathlib", r.prompts["coder"][0])
        with _td() as d:
            w = init_repo(Path(d))
            (w / ".agentickit").mkdir(exist_ok=True)
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  language_lenses: 0\n", encoding="utf-8")
            _, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                            "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertNotIn("Also check", r.prompts["reviewer"][0])

    def test_lens_helpers(self):
        from agentickit import lenses as LN
        self.assertEqual(LN.lang_of("a/b.tsx"), "typescript"); self.assertEqual(LN.lang_of("x.md"), "")
        self.assertIn("python", LN.available(Path(".")))
        self.assertIn("Coder", "Coder rules")
        self.assertTrue(LN.section(Path("."), "go", "Review"))
        self.assertEqual(LN.section(Path("."), "../etc", "Review"), "")


class ReviewNotes(unittest.TestCase):
    def test_info_and_minor_are_notes_decisions_still_stop(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["NEEDS HUMAN: [INFO] no CSP meta tag (index.html:1)\nNEEDS HUMAN: [MINOR] x\nFINAL: PASS"],
                              "qa": ["FINAL: PASSED"]})
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertIn("qa", r.calls)
            self.assertIn("NOTE (security): no CSP meta tag", _ledger(w))
        with _td() as d:
            w = init_repo(Path(d))
            out, _ = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["NEEDS HUMAN: [DECISION] store tokens where? | OPTIONS: a | b\nFINAL: PASS"],
                              "qa": ["FINAL: PASSED"]})
            self.assertIn("RESULT: HANDOFF", out["text"])


class LongPrompt(unittest.TestCase):
    def test_long_prompt_goes_through_stdin(self):
        import sys
        from agentickit import native as N
        async def go(prompt):
            code = "import sys; d=sys.stdin.read(); print(len(sys.argv), len(d))"
            p = await N._spawn_claude([sys.executable, "-c", code] if False else [sys.executable, "-p", prompt, "-x"],
                                      stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            return p
        # the helper strips the prompt from argv only when it is long; check the argv it would build
        long = "x" * 50000
        cmd = [sys.executable, "-p", long, "--agent", "reviewer"]
        captured = {}
        orig = asyncio.create_subprocess_exec
        async def fake(*argv, **kw):
            captured["argv"], captured["stdin"] = argv, kw.get("stdin")
            class P:
                stdin = None
            return P()
        asyncio.create_subprocess_exec = fake
        try:
            asyncio.run(N._spawn_claude(cmd))
            self.assertNotIn(long, captured["argv"]); self.assertEqual(captured["stdin"], asyncio.subprocess.PIPE)
            asyncio.run(N._spawn_claude([sys.executable, "-p", "short"]))
            self.assertIn("short", captured["argv"])
        finally:
            asyncio.create_subprocess_exec = orig


class PrepWorktree(unittest.TestCase):
    def test_line_ending_only_difference_is_not_copied(self):
        from agentickit.native import NativeRunner as _N
        with _td() as d:
            main = Path(d) / "main"; wt = Path(d) / "wt"
            (main / ".claude" / "agents").mkdir(parents=True); (wt / ".claude" / "agents").mkdir(parents=True)
            (main / ".claude" / "agents" / "qa.md").write_bytes(b"a\nb\n")
            (wt / ".claude" / "agents" / "qa.md").write_bytes(b"a\r\nb\r\n")
            (main / ".claude" / "agents" / "new.md").write_bytes(b"x\n")
            (main / ".claude" / "agents" / "coder.md").write_bytes(b"new\n")
            (wt / ".claude" / "agents" / "coder.md").write_bytes(b"old\r\n")
            o = _N.__new__(_N); o.workdir = main
            o._prep_worktree(wt)
            self.assertEqual((wt / ".claude/agents/qa.md").read_bytes(), b"a\r\nb\r\n")     # untouched
            self.assertEqual((wt / ".claude/agents/new.md").read_bytes(), b"x\n")             # added
            self.assertEqual((wt / ".claude/agents/coder.md").read_bytes(), b"new\n")         # real change copied


class UiFloor(unittest.TestCase):
    def test_ui_ticket_with_many_items_runs_full(self):
        from agentickit import router as RT
        with _td() as d:
            w = Path(d)
            items = "\n".join(f"  - item {i}" for i in range(6))
            (w / "BACKLOG.md").write_text("## E1\n- E1-T1 | todo | P1 | Build the todo page | deps: -\n  module: app\n  tier: standard\n"
                                          + items + "\n- E1-T2 | todo | P1 | Parse csv in the worker | deps: -\n  module: worker\n  tier: standard\n"
                                          + items + "\n", encoding="utf-8")
            d1 = RT.decide(w, "E1-T1", record=False)
            self.assertEqual(d1["tier"], "full"); self.assertEqual(d1["source"], "ui-floor")
            self.assertEqual(RT.decide(w, "E1-T2", record=False)["tier"], "standard")
            (w / ".agentickit").mkdir(); (w / ".agentickit" / "config.yaml").write_text("router:\n  ui_full_min_items: 0\n", encoding="utf-8")
            self.assertEqual(RT.decide(w, "E1-T1", record=False)["tier"], "standard")


class Redaction(unittest.TestCase):
    def test_secret_in_ticket_never_reaches_a_brief(self):
        with _td() as d:
            w = init_repo(Path(d))
            _, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                            "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]},
                        ticket="## ticket E1-T1\nuse key sk-ant-abcdefghijklmnopqrstuvwxyz0123")
            for prompts in r.prompts.values():
                for p in prompts:
                    self.assertNotIn("sk-ant-abcdefghijklmnopqrstuvwxyz0123", p)
            self.assertIn("[REDACTED anthropic key]", r.prompts["coder"][0])


class Runtimes(unittest.TestCase):
    def test_review_lens_on_another_cli(self):
        import os, stat, sys
        from agentickit import runtimes as RT
        with _td() as d:
            w = init_repo(Path(d))
            cli = Path(d) / "fakecli.py"
            cli.write_text("#!" + sys.executable + "\nimport sys\nb=open(sys.argv[1]).read()\n"
                           "print('looked at', len(b), 'chars' if 'Review pack' in b or 'review' in b else 'x')\nprint('FINAL: PASS')\n", encoding="utf-8")
            cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
            (w / ".agentickit").mkdir(exist_ok=True)
            (w / ".agentickit" / "config.yaml").write_text(
                f"pipeline:\n  runtimes:\n    security-auditor: fake\n    qa: fake\nruntimes:\n  fake:\n"
                f"    cmd: ['{Path(sys.executable).as_posix()}', '{cli.as_posix()}', '{{brief}}']\n", encoding="utf-8")
            self.assertEqual(RT.runtime_for(w, "security-auditor"), "fake")
            self.assertEqual(RT.runtime_for(w, "qa"), "")                                  # QA never moves
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertNotIn("security-auditor", r.calls)                                   # ran on the other CLI
            self.assertIn("security: PASS", _ledger(w)); self.assertIn("via fake", _ledger(w))
            self.assertTrue((w / ".agentickit-scratch" / "brief-security-auditor.md").exists())


if __name__ == "__main__":
    unittest.main()
