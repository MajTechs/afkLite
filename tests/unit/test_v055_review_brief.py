"""v0.55: diff-review comments sent with review-send reach the pipeline's coder.

The kit pipeline briefs its stages from the run's ticket text, not the task prompt, so the rework brief that
review-send passed as the prompt never reached the coder: the coder saw a
branch with a COMPLETE result and a "daemon restarted" note, re-verified it, and committed a report.
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentickit import native as NV
from agentickit import pipeline as PL
from agentickit import reviews as RV
from agentickit.slices import SliceState
from agentickit.config_file import slices_settings

from _support import init_repo, git

BL = ("# Backlog\n\n## E1 — Thing\n- E1-T1 | in_progress | P1 | Coverage dashboard | deps: -\n  module: admin\n"
      "  kind: feature\n  - shows the indexable count\n")

COMMENTS = [
    ("backend/internal/db/catalog_coverage.go", 42, "+", "return n, nil",
     "The indexable count does not mirror the real policy in service-indexing.ts; count only listed rows."),
    ("refMd/indexing-policy.md", 0, " ", "",
     "This branch was cut from an old base: drop this file, the policy doc already exists on the integration branch."),
]


class _Task:
    id = "t1"


class Runner:
    """Scripted stages that record every prompt; the coder commits for real."""
    def __init__(self, workdir: Path, script: dict):
        self.workdir = workdir
        self.script = {k: list(v) for k, v in script.items()}
        self.prompts: dict[str, list[str]] = {}
        self.donegate = None
        self.checks = None

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.prompts.setdefault(role, []).append(prompt)
        text = self.script[role].pop(0) if self.script.get(role) else "FINAL: PASS"
        if role == "coder" and "FINAL: BUILT" in text:
            (cwd / f"f{sum(map(len, self.prompts.values()))}.txt").write_text("x", encoding="utf-8")
            git(cwd, "add", "-A"); git(cwd, "commit", "-qm", "rework")
            text = text.replace("<sha>", git(cwd, "rev-parse", "HEAD").strip()[:12])
        return {"text": text, "session_id": f"sid-{role}", "rc": 0}


ROUTING = {"roles": {"coder": "sonnet", "reviewer": "opus", "qa": "sonnet"}, "efforts": {}, "skip": [], "tier": "standard"}


def _repo(d, mode: str) -> Path:
    w = init_repo(Path(d))
    (w / ".agentickit").mkdir(exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text(f"pipeline:\n  mode: {mode}\n", encoding="utf-8")
    (w / "BACKLOG.md").write_text(BL, encoding="utf-8")
    # the state E21-T6 was in: a COMPLETE run, then a run the daemon restart cut off (handoff + an interrupted note)
    st = SliceState(w, "E1-T1", slices_settings(w)["state_dir"])
    st.record_run("complete", reason="RESULT: COMPLETE", task_id="run1", commit="abc1234", branch="afk/E1-T1")
    st.bump_handoff()
    st.record_run("handoff", reason="daemon restarted while the run was live", task_id="run2",
                  nxt="redo from the last commit; check `git status` in the worktree first")
    b = w / ".brain" / "briefs"; b.mkdir(parents=True, exist_ok=True)
    (b / "E1-T1.md").write_text("## Interrupted run run2\nThe daemon restarted while this run was live. Check `git status` "
                                "in the worktree before redoing work.\n", encoding="utf-8")
    # what POST /api/tickets/E1-T1/review-send does to the comments: open -> sent (round 1)
    for f, line, side, code, text in COMMENTS:
        RV.add(w, "E1-T1", f, line, side, text, code)
    gone = RV.add(w, "E1-T1", "old.go", 3, "+", "already fixed and resolved by the owner")
    RV.set_status(w, "E1-T1", gone["id"], "resolved")
    rnd, sent = RV.mark_sent(w, "E1-T1")
    assert rnd == 1 and len(sent) == 2
    return w


def _rework(w: Path, script: dict) -> tuple[dict, Runner, str]:
    # native.run builds the ticket text exactly like this and hands it to the pipeline (the task prompt is not passed)
    ticket_text = NV.run_ticket_text(w, "E1-T1", NV._resume_info(w, "E1-T1"), "", "kit")
    r = Runner(w, script)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, ticket_text, "", "dev"))
    return out, r, ticket_text


class ReviewBriefReachesCoder(unittest.TestCase):
    def _assert_comments(self, prompt: str):
        for f, line, _side, code, text in COMMENTS:
            self.assertIn(f"{f}:{line}" if line else f, prompt)
            self.assertIn(text, prompt)
            if code:
                self.assertIn(code, prompt)
        self.assertNotIn("already fixed and resolved", prompt)

    def test_kit_pipeline_coder_gets_every_comment_after_complete_and_restart(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "kit")
            out, r, ticket_text = _rework(w, {"coder": ["FINAL: BUILT <sha>"],
                                              "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertIn("## Resume (handoff 1/", ticket_text)          # the slice state is in the package
            self.assertIn("The daemon restarted while this run was live", ticket_text)
            coder = r.prompts["coder"][0]
            self.assertIn("rework round 1", coder)
            self.assertIn("do NOT mean the ticket is done", coder)
            self._assert_comments(coder)
            self._assert_comments(r.prompts["reviewer"][0])              # the reviewer can check the rework too

    def test_lean_coder_gets_every_comment(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = _repo(d, "lean")
            out, r, _ = _rework(w, {"coder": ["FINAL: BUILT <sha>"]})
            self.assertEqual(out["kind"], "result")
            self._assert_comments(r.prompts["coder"][0])

    def test_no_sent_comments_adds_nothing(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            w = init_repo(Path(d))
            (w / "BACKLOG.md").write_text(BL, encoding="utf-8")
            RV.add(w, "E1-T1", "a.go", 1, "+", "a draft the owner has not sent yet")
            self.assertEqual(RV.package_section(w, "E1-T1"), "")
            self.assertNotIn("diff review", NV.run_ticket_text(w, "E1-T1", None, "", "kit"))


if __name__ == "__main__":
    unittest.main()
