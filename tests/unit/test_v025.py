"""v0.25: kit-driven stage pipeline (scripted stages), applies() rules, verdict parsing."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL

from _support import init_repo, git


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


class _Task:
    id = "t1"


class FakeRunner:
    """Scripted stage replies: script[role] = list of texts (popped per call). Coder commits for real."""
    def __init__(self, workdir: Path, script: dict, gate=None):
        self.workdir = workdir
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, str]] = []
        self.donegate = gate

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.calls.append((role, resume_sid))
        text = self.script[role].pop(0)
        if role == "coder" and "FINAL: BUILT" in text:
            (cwd / f"f{len(self.calls)}.txt").write_text("x", encoding="utf-8")
            git(cwd, "add", "-A"); git(cwd, "commit", "-qm", "work")
            sha = git(cwd, "rev-parse", "HEAD").strip()
            text = text.replace("<sha>", sha[:12])
        return {"text": text, "session_id": f"sid-{role}", "rc": 0}


class Gate:
    def __init__(self, verdicts):
        self.v = list(verdicts)

    def evaluate_complete(self, task_id, text):
        return self.v.pop(0) if self.v else ("allow", "", [])


ROUTING = {"roles": {"architect": "sonnet", "coder": "sonnet", "reviewer": "opus", "qa": "sonnet", "researcher": "haiku"},
           "efforts": {}, "skip": ["architect"], "tier": "standard"}


def _run(w, script, routing=ROUTING, gate=None, security=""):
    r = FakeRunner(w, script, gate)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, routing, "## ticket E1-T1", security, "dev"))
    return out, r


class Pipeline(unittest.TestCase):
    def test_happy_path_writes_ledger_and_result(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertEqual([c[0] for c in r.calls], ["coder", "reviewer", "qa"])     # architect skipped (light/skip)
            led = (w / ".brain/runs/E1-T1.md").read_text(encoding="utf-8")
            self.assertIn("review+acceptance: PASS", led); self.assertIn("qa: PASS", led)

    def test_rework_resumes_same_coder_then_scoped_rereview(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "fixed\nFINAL: BUILT <sha>"],
                              "reviewer": ["BLOCKER: x\nSPEC: OK\nFINAL: REWORK 1 blocker, 0 major", "SPEC: OK\nFINAL: ACCEPTED"],
                              "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.calls[2], ("coder", "sid-coder"))              # continued, not a new coder
            self.assertIn("RESULT: COMPLETE", out["text"])

    def test_spec_gaps_count_as_rework(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["SPEC: GAPS 1 missing\nFINAL: ACCEPTED", "SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual([c[0] for c in r.calls].count("coder"), 2)
            self.assertEqual(out["kind"], "result")

    def test_needs_human_ends_as_handoff(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, _ = _run(w, {"coder": ["NEEDS HUMAN: [DECISION] which db? | OPTIONS: pg | sqlite\nFINAL: BLOCKED decision"]})
            self.assertIn("RESULT: HANDOFF", out["text"])
            self.assertIn("which db?", (w / ".brain/runs/E1-T1.md").read_text(encoding="utf-8"))

    def test_unreadable_stage_goes_to_the_manager(self):
        with _td() as d:
            w = init_repo(Path(d))
            with self.assertRaises(PL.Exceptional) as cm:
                _run(w, {"coder": ["I did some things"]})
            self.assertIn("no FINAL line", cm.exception.why)
            self.assertIn("Continue the ticket from here", cm.exception.context)

    def test_persistent_failure_after_max_rework_goes_to_the_manager(self):
        with _td() as d:
            w = init_repo(Path(d))
            rework = "SPEC: OK\nFINAL: REWORK 1 blocker, 0 major"
            with self.assertRaises(PL.Exceptional) as cm:
                _run(w, {"coder": ["FINAL: BUILT <sha>"] * 3, "reviewer": [rework] * 3})
            self.assertIn("rework round", cm.exception.why)

    def test_research_then_resume(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BLOCKED NEED-RESEARCH what is the API limit?", "FINAL: BUILT <sha>"],
                              "researcher": ["limit is 100\nCONFIDENCE: high\nFINAL: DONE"],
                              "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual([c[0] for c in r.calls][:3], ["coder", "researcher", "coder"])
            self.assertEqual(r.calls[2][1], "sid-coder")
            self.assertEqual(out["kind"], "result")

    def test_done_gate_block_is_a_rework_round(self):
        with _td() as d:
            w = init_repo(Path(d))
            gate = Gate([("block", "task list not all green (2/3)", []), ("allow", "", [])])
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>", "FINAL: BUILT <sha>"],
                              "reviewer": ["SPEC: OK\nFINAL: ACCEPTED", "SPEC: OK\nFINAL: ACCEPTED"],
                              "qa": ["FINAL: PASSED", "FINAL: PASSED"]}, gate=gate)
            self.assertEqual(out["kind"], "result")
            self.assertEqual([c[0] for c in r.calls].count("coder"), 2)

    def test_security_reviewer_only_when_required(self):
        with _td() as d:
            w = init_repo(Path(d))
            routing = {**ROUTING, "roles": {**ROUTING["roles"], "security-auditor": "opus"}}
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                              "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]},
                          routing=routing, security="REQUIRED (api/auth.py)")
            self.assertIn("security-auditor", [c[0] for c in r.calls])
            self.assertIn("security: PASS", (w / ".brain/runs/E1-T1.md").read_text(encoding="utf-8"))


class Applies(unittest.TestCase):
    def test_rules(self):
        with _td() as d:
            w = Path(d)
            self.assertEqual(PL.applies(w, "E1-T1", "standard", "kit")[0], True)
            self.assertEqual(PL.applies(w, "E1-T1", "full", "kit")[0], True)    # v0.80.69: no tier stays with the manager
            (w / ".agentickit").mkdir(exist_ok=True)
            (w / ".agentickit" / "config.yaml").write_text("pipeline:\n  manager_tiers: [full]\n", encoding="utf-8")
            self.assertEqual(PL.applies(w, "E1-T1", "full", "kit")[0], False)
            self.assertEqual(PL.applies(w, "E1-T1", "light", "agent")[0], False)
            self.assertEqual(PL.applies(w, "", "light", "kit")[0], False)
            (w / ".agentickit/config.yaml").write_text("pipeline:\n  mode: manager\n", encoding="utf-8")
            self.assertEqual(PL.applies(w, "E1-T1", "light", "kit")[0], True)    # v0.84.0 manager was retired: standard runs

    def test_final_parsing_takes_the_last_line(self):
        self.assertEqual(PL.final("FINAL: REWORK 1\n...\nFINAL: ACCEPTED"), ("ACCEPTED", ""))
        self.assertEqual(PL.final("no verdict"), ("", ""))
        self.assertEqual(PL.final("FINAL: BLOCKED NEED-RESEARCH q?")[0], "BLOCKED")


if __name__ == "__main__":
    unittest.main()


from agentickit.worktrees import ensure_worktree, cleanup_ticket_worktree


class WorktreeCleanup(unittest.TestCase):
    def test_clean_removed_dirty_kept(self):
        with _td() as d:
            w = init_repo(Path(d) / "repo")
            wt = ensure_worktree(w, "ticket-E1-T1")
            self.assertTrue(wt.exists())
            (wt / "wip.txt").write_text("not committed", encoding="utf-8")
            self.assertEqual(cleanup_ticket_worktree(w, "E1-T1"), "kept-dirty")
            self.assertTrue((wt / "wip.txt").exists())
            (wt / "wip.txt").unlink()
            self.assertEqual(cleanup_ticket_worktree(w, "E1-T1"), "removed")
            self.assertFalse(wt.exists())
            self.assertEqual(cleanup_ticket_worktree(w, "E1-T1"), "none")


# ---------- v0.25 item 6: PR / CI watcher ----------
import json as _json
from agentickit import prflow as PF


class FakeGh:
    """Scripted `gh`: view replies popped per `pr view <n>` call."""
    def __init__(self, views):
        self.views = list(views)
        self.calls = []

    def __call__(self, workdir, args):
        self.calls.append(args)
        if args[:2] == ["pr", "view"] and args[2].startswith("ticket-"):
            return 1, "", "no pull requests found"
        if args[:2] == ["pr", "create"]:
            return 0, "https://github.com/o/r/pull/7\n", ""
        if args[:2] == ["pr", "view"]:
            v = self.views.pop(0) if len(self.views) > 1 else self.views[0]
            return 0, _json.dumps(v), ""
        if args[:2] == ["pr", "merge"]:
            self.views = [{"state": "MERGED", "mergeCommit": {"oid": "abc123def4567890"}}]
            return 0, "", ""
        return 1, "", "unexpected"


def _pr_repo(d):
    root = Path(d)
    bare = root / "origin.git"
    git(root, "init", "-q", "--bare", str(bare))
    w = init_repo(root / "repo")
    git(w, "remote", "add", "origin", str(bare))
    git(w, "checkout", "-qb", "ticket-E1-T1")
    (w / "a.txt").write_text("a", encoding="utf-8"); git(w, "add", "-A"); git(w, "commit", "-qm", "a")
    return w


GREEN = {"state": "OPEN", "mergeable": "MERGEABLE", "reviewDecision": "",
         "statusCheckRollup": [{"name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"}]}
RED = {"state": "OPEN", "mergeable": "MERGEABLE", "reviewDecision": "",
       "statusCheckRollup": [{"name": "test", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": "u"}]}
RUNNING = {"state": "OPEN", "mergeable": "MERGEABLE",
           "statusCheckRollup": [{"name": "test", "status": "IN_PROGRESS", "conclusion": ""}]}


class PrFlow(unittest.TestCase):
    def tearDown(self):
        PF.run_gh = None

    def test_ticket_override(self):
        with _td() as d:
            w = Path(d)
            self.assertFalse(PF.use_pr(w, "## E1-T1\n- tier: light"))
            self.assertTrue(PF.use_pr(w, "## E1-T1\n- merge: pr"))
            (w / ".agentickit").mkdir(); (w / ".agentickit/config.yaml").write_text("pr:\n  enabled: true\n", encoding="utf-8")
            self.assertTrue(PF.use_pr(w, "## E1-T1"))
            self.assertFalse(PF.use_pr(w, "## E1-T1\n- merge: quick"))

    def test_classify(self):
        self.assertEqual(PF.classify(GREEN)["state"], "green")
        self.assertEqual(PF.classify(RUNNING)["state"], "waiting")
        r = PF.classify(RED)
        self.assertEqual((r["state"], r["sig"]), ("failed", "ci:test"))
        self.assertEqual(PF.classify({**GREEN, "reviewDecision": "CHANGES_REQUESTED"})["state"], "changes")
        self.assertEqual(PF.classify({**GREEN, "mergeable": "CONFLICTING"})["sig"], "conflict")
        self.assertEqual(PF.classify(GREEN, require_review=True)["state"], "waiting")
        self.assertEqual(PF.classify({"state": "MERGED", "mergeCommit": {"oid": "x" * 40}})["state"], "merged")

    def test_open_wait_then_merge_on_green(self):
        with _td() as d:
            w = _pr_repo(d)
            PF.run_gh = FakeGh([RUNNING, GREEN])
            r = PF.open_pr(w, "E1-T1", "ticket-E1-T1", "E1-T1: x", "body", "dev", task_id="t1")
            self.assertEqual((r["ok"], r["number"]), (True, 7))
            e = PF.watching(w)[0]
            self.assertEqual(PF.step(w, e)["do"], "wait")
            a = PF.step(w, PF.watching(w)[0])
            self.assertEqual((a["do"], a["commit"]), ("landed", "abc123def456"))
            self.assertEqual(PF.watching(w), [])
            self.assertIn("--merge", next(c for c in PF.run_gh.calls if c[:2] == ["pr", "merge"]))

    def test_same_failure_reworks_then_needs_you_at_cap(self):
        with _td() as d:
            w = _pr_repo(d)
            PF.run_gh = FakeGh([RED])
            PF.open_pr(w, "E1-T1", "ticket-E1-T1", "t", "b", "dev", task_id="t1")
            acts = []
            for _ in range(3):
                a = PF.step(w, {"ticket": "E1-T1", **PF.load(w)["E1-T1"]})
                acts.append(a["do"])
                PF.update(w, "E1-T1", status="open")       # the next run re-opens (reuses) the PR
            self.assertEqual(acts, ["rework", "rework", "needs_you"])
            self.assertIn("gh run view --log-failed", a["brief"])

    def test_no_gh_is_a_clear_error(self):
        import shutil as _sh
        if _sh.which("gh"):
            self.skipTest("gh installed")
        with _td() as d:
            r = PF.open_pr(Path(d), "E1-T1", "b", "t", "x", "dev")
            self.assertFalse(r["ok"]); self.assertIn("gh", r["error"])
