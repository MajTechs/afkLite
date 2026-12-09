"""v0.80.73 what v0.80.69–70 gave up, put back without the cost: the changed code can ask for a security review, the
code review carries a short security checklist and can call the security review in, one pass reads everything merged
every N merges; the code review moves to the heavy model for a large diff or a second rework round; and the 5-hour
margin is per ticket, sized from what this project's tickets use, with small tickets still starting."""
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
from agentickit import quota as Q
from agentickit import security as SEC
from agentickit.config_file import security_settings

import test_v028 as V


def _repo():
    w = init_repo(Path(tempfile.mkdtemp()) / "p", branch="main")
    (w / ".agentickit").mkdir()
    (w / ".gitignore").write_text(".agentickit/\n", encoding="utf-8")
    git(w, "add", "-A"); git(w, "commit", "-qm", "base")
    git(w, "checkout", "-q", "-b", "t")
    return w


def _commit(w, files: dict, msg="work"):
    for rel, text in files.items():
        p = w / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    git(w, "add", "-A"); git(w, "commit", "-qm", msg)


class CodeAsksForTheReview(unittest.TestCase):
    def signs(self, files):
        w = _repo(); _commit(w, files)
        return SEC.code_signs(w, "main")

    def test_what_triggers(self):
        cases = {"runs a shell command": {"internal/run/ff.go": 'cmd := exec.Command("ffmpeg", args...)\n'},
                 "runs code from data": {"src/load.py": "obj = pickle.loads(blob)\n"},
                 "builds SQL from strings": {"src/db.py": 'q = "SELECT * FROM clips WHERE id=" + cid\n'},
                 "writes raw HTML": {"web/list.js": "row.innerHTML = item.title\n"},
                 "turns off a safety check": {"net/c.go": "tr := &tls.Config{InsecureSkipVerify: true}\n"},
                 "handles a secret or a token": {"src/api.ts": 'headers["Authorization"] = "Bearer " + t\n'},
                 "deletes outside a fixed path": {"src/clean.py": "shutil.rmtree(target)\n"},
                 "adds a dependency": {"package.json": '{\n  "dependencies": {\n    "left-pad": "^1.3.0"\n  }\n}\n'}}
        for label, files in cases.items():
            got = self.signs(files)
            self.assertTrue(any(g.startswith(label) for g in got), (label, got))
            self.assertIn(next(iter(files)), got[0])

    def test_what_does_not(self):
        self.assertEqual(self.signs({"src/a.py": "r = requests.get(url)\nh = hashlib.sha256(x)\nrows = db.execute(q, (cid,))\n"
                                                 "# os.system('never')\nvalue = evaluate(x)\n",
                                     "docs/how.md": "run `os.system(cmd)` and eval(x)\n",
                                     "web/a.js": "const r = await fetch(u)\nel.textContent = t\n"}), [])

    def test_kit_files_and_removed_lines_are_not_read(self):
        w = _repo()
        _commit(w, {"src/old.py": "os.system(cmd)\n"})
        git(w, "checkout", "-q", "main"); git(w, "merge", "-q", "t"); git(w, "checkout", "-q", "-b", "t2")
        _commit(w, {"src/old.py": "print('gone')\n", ".claude/hooks/x.py": "subprocess.run(a)\n", ".brain/n.md": "eval(x)\n"})
        self.assertEqual(SEC.code_signs(w, "main"), [])

    def test_the_pipeline_the_merge_gate_and_the_done_gate_all_use_it(self):
        w = _repo(); _commit(w, {"src/run.py": "import subprocess\nsubprocess.run(cmd, shell=True)\n"})
        line = PL.security_now(w, w, "main", "not required (no matching paths)")
        self.assertTrue(line.startswith("REQUIRED (code: runs a shell command (src/run.py)"), line)
        (w / ".agentickit" / "config.yaml").write_text("security_code_scan: false\n", encoding="utf-8")
        self.assertEqual(PL.security_now(w, w, "main", "not required"), "not required")
        import inspect
        from agentickit import merges, donegate
        self.assertIn("_sec.code_signs(Path(target), into, from_ref or \"HEAD\")", inspect.getsource(merges))
        self.assertIn("security.code_signs(worktree, integration)", inspect.getsource(donegate))

    def test_settings(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        s = security_settings(w)
        self.assertEqual((s["code_scan"], s["audit"]["every_merges"]), (True, 10))
        (w / ".agentickit" / "config.yaml").write_text("security_default_globs: false\n", encoding="utf-8")
        s = security_settings(w)                                    # every ticket is reviewed: no scan, no pass needed
        self.assertEqual((s["code_scan"], s["audit"]["every_merges"]), (False, 0))


class ReviewerCanCallSecurityIn(unittest.TestCase):
    def run_pl(self, w, script, sec="not required (no matching paths)"):
        r = V.Runner(w, script)
        out = asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, V.ROUTING, "## ticket E1-T1", sec, "dev"))
        return out, r

    def test_checklist_rides_in_the_review_when_no_security_review_is_planned(self):
        with V._td() as d:
            w = init_repo(Path(d))
            out, r = self.run_pl(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertIn("## Also check (security, quick)", r.prompts["reviewer"][0])
            self.assertNotIn("security-auditor", r.calls)

    def test_escalate_line_runs_the_security_review(self):
        with V._td() as d:
            w = init_repo(Path(d))
            out, r = self.run_pl(w, {"coder": ["FINAL: BUILT <sha>"],
                                     "reviewer": ["SECURITY: ESCALATE the upload path comes from the request\nSPEC: OK\nFINAL: ACCEPTED"],
                                     "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.calls.count("security-auditor"), 1)
            self.assertIn("the upload path comes from the request", r.prompts["security-auditor"][0])
            led = V._ledger(w)
            self.assertIn("the code review asked for a security review", led)
            self.assertIn("security: PASS", led)

    def test_not_added_when_the_security_review_already_runs(self):
        with V._td() as d:
            w = init_repo(Path(d))
            out, r = self.run_pl(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"],
                                     "security-auditor": ["FINAL: PASS"], "qa": ["FINAL: PASSED"]}, sec="REQUIRED (src/)")
            self.assertNotIn("security, quick", r.prompts["reviewer"][0])
            self.assertEqual(r.calls.count("security-auditor"), 1)


class PassOverTheLastMerges(unittest.TestCase):
    def test_counts_merges_and_is_due_once(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        audit = security_settings(w)["audit"]
        for i in range(9):
            SEC.sweep_note_merge(w, audit, f"E1-T{i}")
        self.assertFalse(SEC.sweep_due(w, audit, 10))
        self.assertEqual(SEC.sweep_note_merge(w, audit, "E1-T9"), 10)
        self.assertTrue(SEC.sweep_due(w, audit, 10))
        self.assertFalse(SEC.sweep_due(w, audit, 0))                         # off
        SEC.sweep_mark(w, audit, True)
        self.assertFalse(SEC.sweep_due(w, audit, 10))                        # running, and the count starts again
        st = json.loads((w / audit["state"]).read_text())
        self.assertEqual((st["merges_since"], st["merged_tickets"]), (0, []))

    def test_a_lost_run_does_not_block_the_next_pass(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        audit = security_settings(w)["audit"]
        SEC.sweep_mark(w, audit, True)
        for i in range(10):
            SEC.sweep_note_merge(w, audit)
        self.assertFalse(SEC.sweep_due(w, audit, 10))
        st = json.loads((w / audit["state"]).read_text()); st["sweep_started"] = time.time() - 3 * 3600
        (w / audit["state"]).write_text(json.dumps(st))
        self.assertTrue(SEC.sweep_due(w, audit, 10))

    def test_prompt_reads_everything_merged_and_changes_nothing(self):
        w = Path(tempfile.mkdtemp())
        p = SEC.audit_prompt(w, security_settings(w)["audit"], [], "main", False, "abc1234", sweep=True, tag="-pass-def5678")
        self.assertIn("Security pass over the last merges", p)
        self.assertIn("git diff abc1234..main", p)
        self.assertIn("READ-ONLY. Do not edit, commit or merge.", p)
        self.assertIn("-pass-def5678.md", p)
        self.assertIn("NEEDS HUMAN:", p)                                      # findings are cards; nothing is done for you

    def test_wired(self):
        import inspect
        from agentickit import daemon, scheduler, native
        d = inspect.getsource(daemon)
        self.assertIn("_secw.sweep_note_merge(orch.workdir, _au, ticket or \"\")", d)
        self.assertIn('await scheduler.fire({"name": _secw2.SWEEP, "kind": "security-audit", "sweep": True})', d)
        self.assertIn('sweep = bool(sched.get("sweep"))', inspect.getsource(scheduler))
        self.assertIn('state["sweep_running"] = False', inspect.getsource(native))


class ReadyCheckJudgesTheTextNotItsOwnFolder(unittest.TestCase):
    def ask(self, reply):
        from agentickit import readiness as RD
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        with unittest.mock.patch("agentickit.summaries.once", return_value=reply):
            return RD.check(w, "E1-T1", "Score the clips after the user labels them")

    def test_a_reason_about_the_models_own_folder_is_no_reason(self):
        for reply in ("WAIT: git repo with quality_labels.json and clip frames is not in this directory.",
                      "WAIT: this directory is not a git repo",
                      "WAIT: the current directory has no git repository"):
            self.assertTrue(self.ask(reply)["ready"], reply)

    def test_a_real_reason_next_to_it_still_holds(self):
        r = self.ask("WAIT: owner's decision on which separator to count; this directory is not a git repo.")
        self.assertFalse(r["ready"])
        self.assertEqual(r["why"], "owner's decision on which separator to count")
        self.assertFalse(self.ask("WAIT: the owner must label the clips first")["ready"])

    def test_the_prompt_says_so(self):
        from agentickit import readiness as RD
        self.assertIn("Judge ONLY from the step's text", RD.ASK)
        self.assertIn("the folder you run in says nothing", RD.ASK.replace("\n", " ").replace("  ", " "))


class AStageOutOfTurnsIsNotAManagerTakeover(unittest.TestCase):
    """Seen live: on three real tickets in a row the architect used its 12 turns reading, gave no FINAL line, and the
    manager took the whole ticket."""
    ROUTING = {**V.ROUTING, "roles": {**V.ROUTING["roles"], "architect": "sonnet"}}

    def run_pl(self, w, script):
        import test_v08070_rerun as R
        r = R.Runner(w, script)
        out = asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, self.ROUTING, "## ticket E1-T1", "not required", "dev"))
        return out, r

    def test_asked_once_to_conclude_in_the_same_session(self):
        with V._td() as d:
            w = init_repo(Path(d))
            out, r = self.run_pl(w, {"architect": ["still reading the code…", "Plan: edit a.js\nFINAL: DESIGNED"],
                                     "coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.calls[:3], ["architect", "architect", "coder"])
            self.assertEqual(r.resumed[1], ("architect", "sid-architect"))
            self.assertIn("Don't read or run anything more", r.prompts["architect"][1])
            self.assertEqual(r.kw["architect"][1].get("max_turns"), 4)
            self.assertIn("Plan: edit a.js", r.prompts["coder"][0])

    def test_still_no_design_the_coder_goes_on_the_manager_does_not(self):
        with V._td() as d:
            w = init_repo(Path(d))
            out, r = self.run_pl(w, {"architect": ["reading…", "notes so far: the parser lives in src/p.js"],
                                     "coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.assertEqual(out["kind"], "result")                               # no hand-over to the manager
            self.assertIn("the parser lives in src/p.js", r.prompts["coder"][0])
            self.assertIn("the architect gave no finished design", V._ledger(w))

    def test_blocked_still_goes_to_the_manager_and_the_coder_is_never_nudged_this_way(self):
        import test_v08070_rerun as R
        with V._td() as d:
            w = init_repo(Path(d))
            with self.assertRaises(PL.Exceptional):                              # the caller hands it to the manager
                self.run_pl(w, {"architect": ["FINAL: BLOCKED the ticket contradicts itself"]})
        with V._td() as d:
            w = init_repo(Path(d))
            r = R.Runner(w, {"architect": ["FINAL: DESIGNED"], "coder": ["I stopped"]})
            with self.assertRaises(PL.Exceptional):
                asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, self.ROUTING, "## ticket E1-T1", "not required", "dev"))
            self.assertEqual(r.calls.count("coder"), 1)


class HeavyReviewWhereItMatters(unittest.TestCase):
    ROUTING = {**V.ROUTING, "roles": {**V.ROUTING["roles"], "reviewer": "sonnet"}, "heavy": "opus"}

    def run_pl(self, w, r):
        return asyncio.run(PL.run(r, V._Task(), "E1-T1", w, {}, self.ROUTING, "## ticket E1-T1", "not required", "dev"))

    def test_small_diff_stays_on_the_routed_model(self):
        with V._td() as d:
            w = init_repo(Path(d))
            r = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            self.run_pl(w, r)
            self.assertEqual(r.models["reviewer"], "sonnet")

    def test_large_diff_goes_to_the_heavy_model(self):
        with V._td() as d:
            w = init_repo(Path(d)); git(w, "checkout", "-q", "-b", "afk/E1-T1")
            r = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"], "reviewer": ["SPEC: OK\nFINAL: ACCEPTED"], "qa": ["FINAL: PASSED"]})
            real = r._commit

            def big(cwd, rel, msg):
                (cwd / "src").mkdir(exist_ok=True)
                (cwd / "src" / "big.js").write_text("\n".join(f"line {i}" for i in range(1600)), encoding="utf-8")
                return real(cwd, rel, msg)
            r._commit = big
            self.run_pl(w, r)
            self.assertEqual(r.models["reviewer"], "opus")
            self.assertIn("code review on opus (was sonnet) — a large diff", V._ledger(w))

    def test_second_rework_round_goes_to_the_heavy_model_and_off_is_off(self):
        with V._td() as d:
            w = init_repo(Path(d))
            r = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"] * 3,
                             "reviewer": ["FINAL: REWORK [MAJOR] a", "FINAL: REWORK [MAJOR] b", "FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            out = self.run_pl(w, r)
            self.assertEqual(out["kind"], "result")
            self.assertEqual(r.models["reviewer"], "opus")
            self.assertIn("the second rework round", V._ledger(w))
        with V._td() as d:
            w = init_repo(Path(d)); V._cfg(w, "pipeline:\n  review_heavy: 'off'\n")
            r = V.Runner(w, {"coder": ["FINAL: BUILT <sha>"] * 3,
                             "reviewer": ["FINAL: REWORK [MAJOR] a", "FINAL: REWORK [MAJOR] b", "FINAL: PASS"], "qa": ["FINAL: PASSED"]})
            self.run_pl(w, r)
            self.assertEqual(r.models["reviewer"], "sonnet")


class RoomInTheFiveHourWindow(unittest.TestCase):
    W = [{"key": "5h", "label": "5 h", "pct": 89.0, "resets_at": "2026-12-01T10:00:00+00:00"},
         {"key": "7d", "label": "7 d", "pct": 96.0, "resets_at": "2026-12-07T04:00:00+00:00"}]

    def test_a_normal_ticket_waits_a_small_one_starts(self):
        why = Q.fits(self.W, False, 95, 8)
        self.assertIn("5-hour plan window at 89.0%", why)
        self.assertIn("small and docs tickets still start", why)
        self.assertEqual(Q.fits(self.W, True, 95, 8), "")
        self.assertEqual(Q.fits(self.W, False, 95, 0), "")                    # margin off
        self.assertEqual(Q.fits(self.W, False, 95, 5), "")                    # 89 < 90
        self.assertEqual(Q.fits([self.W[1]], False, 95, 8), "")               # the weekly window isn't this rule's

    def test_the_margin_is_learned_from_this_projects_runs(self):
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        self.assertEqual(Q.need(w, 8), (8.0, 0))
        marks = iter([{"pct": 10 + u, "resets_at": "r"} for u in (2, 3, 4, 12, 30, 1)])
        with unittest.mock.patch.object(Q, "window_mark", lambda: next(marks)):
            for _ in range(4):
                Q.note_run(w, {"pct": 10, "resets_at": "r"})
            self.assertEqual(Q.need(w, 8), (8.0, 4))                          # under 5 runs: the setting
            Q.note_run(w, {"pct": 10, "resets_at": "r"})
            self.assertEqual(Q.need(w, 8), (12.0, 5))                         # 75th percentile of 2, 3, 4, 12, 30
            self.assertIsNone(Q.note_run(w, {"pct": 10, "resets_at": "another window"}))
        self.assertEqual(Q.need(w, 8)[1], 5)

    def test_auto_continue_asks_per_ticket_and_the_queue_pause_is_plain_again(self):
        import inspect
        from agentickit import autocontinue, plan
        src = inspect.getsource(autocontinue)
        self.assertIn("_why5 = _shold(self.workdir, _small)", src)
        self.assertEqual(plan.start_threshold({"key": "5h"}, {"pause_pct": 95, "session_margin_pct": 8}), 95.0)


if __name__ == "__main__":
    unittest.main()
