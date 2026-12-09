"""v0.80.39: a stage on another tool that ends without a FINAL line is asked once to finish (same session for a writer,
a second attempt for a read-only stage) before the ticket parks. Claude stages are unchanged."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from agentickit import pipeline as PL

from _support import init_repo, git
from test_v025 import FakeRunner, ROUTING, _Task


class ToolRunner(FakeRunner):
    """Like test_v025's, but the stages ran on opencode."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.prompts: list[str] = []

    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.prompts.append(prompt)
        out = await super()._stage_session(task, role, prompt, cwd, env, model, effort, resume_sid, **kw)
        return dict(out, cli="opencode")


def _run(w, script):
    r = ToolRunner(w, script)
    out = asyncio.run(PL.run(r, _Task(), "E1-T1", w, {}, ROUTING, "## ticket E1-T1", "", "dev"))
    return out, r


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


class FinishOnce(unittest.TestCase):
    def test_writer_resumes_same_session(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["Let me look around, then make the change.", "done\nFINAL: BUILT <sha>"],
                              "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.calls[:2], [("coder", ""), ("coder", "sid-coder")])     # resumed, not a new session
            self.assertEqual(r.prompts[1], PL.FINISH_NUDGE)

    def test_read_only_runs_again(self):
        with _td() as d:
            w = init_repo(Path(d))
            out, r = _run(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["I read the brief.", "SPEC: OK\nFINAL: ACCEPTED"],
                              "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            rev = [c for c in r.calls if c[0] == "reviewer"]
            self.assertEqual(rev, [("reviewer", ""), ("reviewer", "")])                  # no resume for a read-only stage
            self.assertTrue(r.prompts[2].endswith(PL.FINISH_AGAIN))

    def test_only_once_then_parks(self):
        with _td() as d:
            w = init_repo(Path(d))
            with self.assertRaises(PL.Exceptional) as cm:
                _run(w, {"coder": ["thinking…", "still thinking…"]})
            self.assertIn("no FINAL line", cm.exception.why)
            self.assertIn("asked once to finish (same session)", cm.exception.context)

    def test_claude_stage_unchanged(self):
        """test_v025's runner reports no `cli`: a reply without FINAL goes straight to the manager (one coder call)."""
        from test_v025 import _run as claude_run
        with _td() as d:
            w = init_repo(Path(d))
            with self.assertRaises(PL.Exceptional):
                claude_run(w, {"coder": ["I did some things"]})


if __name__ == "__main__":
    unittest.main()
