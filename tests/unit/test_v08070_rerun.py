"""v0.80.70 a ticket that runs again (your answer, a usage limit, a stop) doesn't start over: the coder's own session is
continued when that is cheaper (warm cache, or a small context), the architect's design is kept, and the reviews read the
whole ticket. New tickets stop early in the 5-hour window so a started one isn't cut off by the limit."""
from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from _support import init_repo, git

from agentickit import pipeline as PL
from agentickit import plan as PLAN

import test_v028 as V


class Runner(V.Runner):
    """test_v028's scripted runner, remembering which session each stage continued."""
    async def _stage_session(self, task, role, prompt, cwd, env, model="", effort="", resume_sid="", **kw):
        self.resumed = getattr(self, "resumed", []); self.resumed.append((role, resume_sid))
        return await super()._stage_session(task, role, prompt, cwd, env, model, effort, resume_sid, **kw)


ROUTING = {**V.ROUTING, "roles": {**V.ROUTING["roles"], "architect": "sonnet"}}


def _state(w, **coder):
    PL.kept_save(w, "E1-T1", sig=PL.ticket_sig(w, "E1-T1", "## ticket E1-T1"), **coder)


class ContinuePlan(unittest.TestCase):
    def setUp(self):
        self.w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        (self.w / ".agentickit").mkdir(exist_ok=True)
        self.cfg = PL.settings(self.w)
        self.head = git(self.w, "rev-parse", "HEAD")
        self.exists = unittest.mock.patch("agentickit.pausenow.session_exists", lambda sid: True)
        self.exists.start()
        self.addCleanup(self.exists.stop)

    def plan(self, **kw):
        return PL.continue_plan(self.w, "E1-T1", self.w, {**self.cfg, **kw}, "## ticket E1-T1")

    def coder(self, **kw):
        return {"sid": "s-1", "cwd": str(self.w), "at": time.time() - 600, "ctx": 150000, "ttl": "1h", "head": self.head, **kw}

    def test_defaults(self):
        self.assertEqual((self.cfg["resume_session"], self.cfg["resume_max_context"], self.cfg["resume_warm_minutes"]),
                         ("auto", 60000, 50))
        self.assertEqual(self.plan(), {})                                         # a first run: nothing kept

    def test_warm_session_is_continued_whatever_its_size(self):
        _state(self.w, coder=self.coder())
        p = self.plan()
        self.assertEqual(p["sid"], "s-1")
        self.assertIn("warm", p["why"])

    def test_cold_and_small_is_continued_cold_and_large_is_not(self):
        _state(self.w, coder=self.coder(at=time.time() - 5 * 3600, ctx=40000))
        self.assertIn("small enough", self.plan()["why"])
        _state(self.w, coder=self.coder(at=time.time() - 5 * 3600, ctx=150000))
        p = self.plan()
        self.assertNotIn("sid", p)
        self.assertIn("cold (5.0 h old) with 150k", p["fresh"])
        self.assertEqual(self.plan(resume_session="always")["sid"], "s-1")
        self.assertEqual(self.plan(resume_session="off"), {})

    def test_a_stage_cut_short_is_continued_only_while_warm(self):
        PL.kept_save(self.w, "E1-T1", sig=PL.ticket_sig(self.w, "E1-T1", "## ticket E1-T1"))
        PL.kept_session(self.w, "E1-T1", "s-9", self.w)                          # noted when the session starts
        c = PL.kept_load(self.w, "E1-T1")["coder"]
        self.assertEqual((c["sid"], c["ctx"], c["open"], c["head"]), ("s-9", 0, True, self.head))
        self.assertIn("warm", self.plan()["why"])
        st = PL.kept_load(self.w, "E1-T1"); st["coder"]["at"] = time.time() - 4 * 3600
        PL.kept_save(self.w, "E1-T1", **st)
        self.assertIn("context size unknown", self.plan()["fresh"])

    def test_noted_from_the_stage_stream(self):
        import inspect
        from agentickit import native
        self.assertIn("_plk.kept_session(self.workdir, ticket_id, sid, cwd)", inspect.getsource(native))

    def test_five_minute_cache_is_warm_for_four_minutes(self):
        _state(self.w, coder=self.coder(ttl="5m", at=time.time() - 600))
        self.assertNotIn("sid", self.plan())
        _state(self.w, coder=self.coder(ttl="5m", at=time.time() - 120))
        self.assertIn("sid", self.plan())

    def test_not_continued_elsewhere_or_without_the_transcript(self):
        _state(self.w, coder=self.coder(cwd=str(self.w.parent / "other")))
        self.assertIn("another worktree", self.plan()["fresh"])
        _state(self.w, coder=self.coder())
        with unittest.mock.patch("agentickit.pausenow.session_exists", lambda sid: False):
            self.assertIn("transcript is gone", self.plan()["fresh"])

    def test_a_changed_ticket_or_a_reset_branch_drops_everything(self):
        _state(self.w, coder=self.coder(), design="the design")
        self.assertEqual(self.plan()["design"], "the design")
        PL.kept_save(self.w, "E1-T1", sig="another")
        self.assertEqual(self.plan(), {})
        self.assertEqual(PL.kept_load(self.w, "E1-T1"), {})
        _state(self.w, coder=self.coder(head="0" * 40))                           # that commit isn't in the branch
        self.assertEqual(self.plan(), {})

    def test_notes(self):
        text = ("## ticket E1-T1\nbody\n\n## Supervisor answers / notes: /x/E1-T1.md\nUse option b.\n\n"
                "## Resume (handoff 1/3): the coder needs a human decision\nNEXT: answer\nLast commit: abc\n\n## Where\nx\n")
        n = PL.resume_notes(text)
        self.assertIn("Use option b.", n); self.assertIn("Last commit: abc", n)
        self.assertNotIn("## Where", n); self.assertNotIn("body", n)


class Pipeline(unittest.TestCase):
    def run_pl(self, w, r, ticket="## ticket E1-T1"):
        return asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, ROUTING, ticket, "not required (no matching paths)", "dev"))

    def test_second_run_continues_the_coder_and_reviews_the_whole_ticket(self):
        with V._td() as d:
            w = init_repo(Path(d))
            git(w, "checkout", "-q", "-b", "afk/E1-T1")
            # run 1: the coder commits, then asks you
            r1 = Runner(w, {"architect": ["plan\nFINAL: DESIGNED"],
                              "coder": ["FINAL: BUILT <sha>\nNEEDS HUMAN: [DECISION] which colour? | OPTIONS: red | blue"]})
            out1 = self.run_pl(w, r1)
            self.assertIn("RESULT: HANDOFF", out1["text"])
            st = PL.kept_load(w, "E1-T1")
            self.assertTrue(st["coder"]["sid"] and st["coder"]["cwd"] == str(w))
            first = git(w, "rev-parse", "HEAD")
            # run 2: your answer is in the package; the same session carries on
            r2 = Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            ticket = ("## ticket E1-T1\n\n## Supervisor answers / notes: x\nblue\n\n"
                      "## Resume (handoff 1/3): the coder needs a human decision\nNEXT: answer the card\n")
            with unittest.mock.patch("agentickit.pausenow.session_exists", lambda sid: True), \
                    unittest.mock.patch.object(PL, "ticket_sig", lambda *a, **k: "same"):
                PL.kept_save(w, "E1-T1", sig="same")
                out2 = self.run_pl(w, r2, ticket)
            self.assertIn("RESULT: COMPLETE", out2["text"])
            self.assertNotIn("architect", r2.calls)
            self.assertEqual(r2.calls[0], "coder")
            p = r2.prompts["coder"][0]
            self.assertIn("the run stopped before it was done (the coder needs a human decision)", p)
            self.assertIn("blue", p)
            self.assertNotIn("## Your stage: build", p)                          # not the full brief again
            self.assertEqual(r2.resumed[0], ("coder", st["coder"]["sid"]))
            self.assertIn("architect", r1.calls)
            base = git(w, "merge-base", "HEAD", "dev")
            self.assertIn(base[:12], r2.prompts["reviewer"][0])                  # the review starts at the ticket's start,
            self.assertNotIn(f"{first[:12]}..", r2.prompts["reviewer"][0])       # not at this run's
            self.assertIn("continuing the coder's earlier session", V._ledger(w))
            self.assertEqual(PL.kept_load(w, "E1-T1"), {})                        # done: cleared

    def test_a_session_that_cannot_be_continued_falls_back_to_a_new_one(self):
        with V._td() as d:
            w = init_repo(Path(d)); git(w, "checkout", "-q", "-b", "afk/E1-T1")
            PL.kept_save(w, "E1-T1", sig="same", design="kept design",
                         coder={"sid": "gone", "cwd": str(w), "at": time.time(), "ctx": 1000, "head": git(w, "rev-parse", "HEAD")})
            r = Runner(w, {"coder": ["", "FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            with unittest.mock.patch("agentickit.pausenow.session_exists", lambda sid: True), \
                    unittest.mock.patch.object(PL, "ticket_sig", lambda *a, **k: "same"):
                out = self.run_pl(w, r)
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertEqual(r.calls[:2], ["coder", "coder"])
            self.assertIn("## Your stage: build", r.prompts["coder"][1])
            self.assertIn("could not be continued", V._ledger(w))

    def test_cold_large_session_starts_new_but_keeps_the_design(self):
        with V._td() as d:
            w = init_repo(Path(d)); git(w, "checkout", "-q", "-b", "afk/E1-T1")
            PL.kept_save(w, "E1-T1", sig="same", design="KEPT-DESIGN",
                         coder={"sid": "s", "cwd": str(w), "at": time.time() - 9 * 3600, "ctx": 170000,
                                "head": git(w, "rev-parse", "HEAD")})
            r = Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            with unittest.mock.patch("agentickit.pausenow.session_exists", lambda sid: True), \
                    unittest.mock.patch.object(PL, "ticket_sig", lambda *a, **k: "same"):
                out = self.run_pl(w, r)
            self.assertIn("RESULT: COMPLETE", out["text"])
            self.assertNotIn("architect", r.calls)
            self.assertIn("KEPT-DESIGN", r.prompts["coder"][0])
            self.assertIn("a new coder session — the earlier session is cold", V._ledger(w))


class BuiltInSecurityListSkipsKitFiles(unittest.TestCase):
    def test_kit_files_are_not_a_security_path(self):
        from agentickit import security as SEC
        from agentickit.config_file import DEFAULT_SECURITY_GLOBS
        w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
        git(w, "checkout", "-q", "-b", "t")
        for rel in (".agentickit/token-sources.json", ".brain/runs/session-notes.md", ".claude/hooks/auth.py"):
            (w / rel).parent.mkdir(parents=True, exist_ok=True); (w / rel).write_text("x", encoding="utf-8")
        git(w, "add", "-A"); git(w, "commit", "-qm", "kit files")
        self.assertEqual(SEC.required(w, "main", list(DEFAULT_SECURITY_GLOBS)), (False, []))
        self.assertTrue(SEC.required(w, "main", ["**/*token*"])[0])              # your own list is taken as written
        (w / "src").mkdir(); (w / "src" / "token_store.py").write_text("x", encoding="utf-8")
        git(w, "add", "-A"); git(w, "commit", "-qm", "code")
        self.assertEqual(SEC.required(w, "main", list(DEFAULT_SECURITY_GLOBS)), (True, ["src/token_store.py"]))


class ReadyCheckOnAHandoff(unittest.TestCase):
    """Seen live: held for its text → put back → ran, asked, got the answer → held again for the same text."""

    def test_a_handed_off_ticket_is_judged_on_its_next_step_only(self):
        from agentickit import readiness as RD
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        text = "Count separators. The separator is not decided: ask the owner which one after the user picks it"
        calls = []

        def fake_once(wd, prompt, model="haiku", effort="low", timeout=60):
            calls.append(prompt)
            return "WAIT: the owner must choose the separator"
        with unittest.mock.patch("agentickit.summaries.once", side_effect=fake_once):
            self.assertFalse(RD.check(w, "E1-T1", text)["ready"])                 # held before its first run
            RD.mark_parked(w, "E1-T1")
            self.assertEqual(RD.check(w, "E1-T1", text)["how"], "override")       # you put it back: it runs
            n = len(calls)
            r = RD.check(w, "E1-T1", text, "answer the NEEDS YOU card(s), then the next run continues")
            self.assertTrue(r["ready"], r)                                        # not held again for the ticket's text
            self.assertEqual(len(calls), n)                                       # and no model call about it
            r = RD.check(w, "E1-T1", text, "After you mark 20 Shorts on the page, run checkcontent")
            self.assertFalse(r["ready"])                                          # a next step that waits for you still holds


    def test_a_text_you_put_back_is_remembered_after_another_verdict(self):
        from agentickit import readiness as RD
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        a, b = "Train after the user labels the clips", "Train after the user labels the clips (v2)"
        with unittest.mock.patch("agentickit.summaries.once", return_value="WAIT: the owner labels first"):
            RD.check(w, "E1-T1", a); RD.mark_parked(w, "E1-T1")
            self.assertFalse(RD.check(w, "E1-T1", b)["ready"])                    # an edited text is judged again…
            RD.mark_parked(w, "E1-T1")
            self.assertEqual(RD.check(w, "E1-T1", a)["how"], "override")          # …and the first one is still put back
            self.assertEqual(RD.check(w, "E1-T1", b)["how"], "override")


class StartMargin(unittest.TestCase):
    """v0.80.73: the margin is per ticket (quota.session_hold); the queue pause is `pause_pct` for every window again."""

    def test_wired(self):
        import inspect
        from agentickit import daemon, autocontinue
        from agentickit.config_file import DEFAULTS
        from agentickit.settings_schema import FIELDS
        self.assertEqual(PLAN.start_threshold({"key": "5h"}, {"pause_pct": 95}), 95.0)
        self.assertIn("pct >= _thr(worst)", inspect.getsource(daemon))
        self.assertIn("session_hold as _shold", inspect.getsource(autocontinue))
        self.assertEqual(DEFAULTS["plan"]["session_margin_pct"], 8)
        paths = {f["path"] for f in FIELDS}
        self.assertTrue({"plan.session_margin_pct", "pipeline.resume_session", "pipeline.resume_max_context",
                         "pipeline.resume_warm_minutes"} <= paths)


if __name__ == "__main__":
    unittest.main()
