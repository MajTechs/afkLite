"""v0.80.59 preview issue #4: the checks compiled the same commit again — the kit ran its own checks 2-3 times per ticket
at one commit, and after QA had built that commit. Now a green run at the same worktree, commit and check commands is
reused, and {build_dir} gives each check one folder per worktree + ticket that QA is told to build in."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

from _support import FakeLog, init_repo, git

from agentickit import checks as C
from agentickit.checks import ChecksRunner

PY = sys.executable


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.w = self.root / "proj"
        (self.w / ".agentickit").mkdir(parents=True)
        self.wt = init_repo(self.root / "proj" / ".agentickit" / "worktrees" / "ticket-E1-T1")
        (self.wt / ".gitignore").write_text(".brain/\n", encoding="utf-8")
        git(self.wt, "add", "-A"); git(self.wt, "commit", "-qm", "ignore")
        self.count = self.root / "count.txt"

    def cfg(self, entries, **extra):
        (self.w / ".agentickit" / "config.yaml").write_text(
            yaml.safe_dump({"checks": {"pre_merge": entries, "machine_lock": False, **extra}}), encoding="utf-8")

    def counting(self, name="build", tail="", ok=True):
        code = f"open(r'{self.count}','a').write('{name}\\n')" + ("" if ok else "; raise SystemExit(1)")
        return {"name": name, "cmd": f'"{PY}" -c "{code}"{tail}'}

    def runs(self):
        return self.count.read_text().count("\n") if self.count.exists() else 0

    def run_checks(self, ticket="E1-T1", task="t1", wt=None):
        return asyncio.run(ChecksRunner(FakeLog(), self.w).run_pre_merge(task, ticket, str(wt or self.wt), "b"))

    def commit(self, name="a.txt", text="x"):
        (self.wt / name).write_text(text, encoding="utf-8")
        git(self.wt, "add", "-A"); git(self.wt, "commit", "-qm", name)


class Reuse(Base):
    def test_same_commit_runs_once_and_says_so(self):
        self.cfg([self.counting("debug"), self.counting("release")])
        r1 = self.run_checks()
        r2 = self.run_checks(task="t2")
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual(self.runs(), 2)                         # two checks, once each
        self.assertTrue(r2.get("reused"))
        self.assertIn("reused", r2["items"][0]["summary"])
        self.assertEqual(r2["items"][0]["reused"]["task_id"], "t1")
        sha = git(self.wt, "rev-parse", "HEAD")
        self.assertEqual(r2["items"][0]["reused"]["sha"], sha)
        led = (self.w / ".brain" / "runs" / "E1-T1.md").read_text(encoding="utf-8")
        self.assertIn(f"kit checks ran: green at {sha[:12]}", led)
        self.assertIn(f"kit checks reused: green at {sha[:12]} from run t1", led)
        self.assertNotIn("0 min", led)

    def test_ledger_lines_are_not_stage_verdicts(self):
        from agentickit.merges import _PAIR_VERDICT, _COLON_VERDICT, _line_verdict
        self.cfg([self.counting()])
        self.run_checks(); self.run_checks(task="t2")
        for ln in (self.w / ".brain" / "runs" / "E1-T1.md").read_text(encoding="utf-8").splitlines():
            low = ln.lower()
            self.assertIsNone(_PAIR_VERDICT.search(low), ln)
            self.assertIsNone(_COLON_VERDICT.search(low), ln)
            self.assertEqual(_line_verdict(ln), "", ln)

    def test_new_commit_runs_again(self):
        self.cfg([self.counting()])
        self.run_checks(); self.commit()
        r = self.run_checks(task="t2")
        self.assertEqual(self.runs(), 2)
        self.assertFalse(r.get("reused"))

    def test_uncommitted_change_runs_again_and_records_nothing(self):
        self.cfg([self.counting()])
        (self.wt / "README.md").write_text("edited\n", encoding="utf-8")
        self.run_checks(); self.run_checks(task="t2")
        self.assertEqual(self.runs(), 2)
        self.assertEqual(C.list_verified(self.w), [])

    def test_kit_notes_dont_count_as_changes(self):
        self.cfg([self.counting()])
        (self.wt / ".agentickit-scratch").mkdir()
        (self.wt / ".agentickit-scratch" / "pack.md").write_text("x", encoding="utf-8")
        self.run_checks(); self.run_checks(task="t2")
        self.assertEqual(self.runs(), 1)

    def test_changed_command_or_set_runs_again(self):
        self.cfg([self.counting()])
        self.run_checks()
        self.cfg([self.counting(tail=" ")])                 # same check, another command
        self.run_checks(task="t2")
        self.cfg([self.counting(tail=" "), self.counting("gate")])   # another check added
        self.run_checks(task="t3")
        self.assertEqual(self.runs(), 4)

    def test_other_worktree_same_commit_runs_again(self):
        self.cfg([self.counting()])
        self.run_checks()
        other = self.root / "proj" / ".agentickit" / "worktrees" / "pool-2"
        git(self.wt, "worktree", "add", "-q", "--detach", str(other), "HEAD")
        self.run_checks(task="t2", wt=other)
        self.assertEqual(self.runs(), 2)

    def test_red_is_never_reused(self):
        self.cfg([self.counting(ok=False)])
        self.assertFalse(self.run_checks()["ok"])
        self.assertFalse(self.run_checks(task="t2")["ok"])
        self.assertEqual(self.runs(), 2)

    def test_off_old_or_forgotten_runs_again(self):
        self.cfg([self.counting()], reuse=False)
        self.run_checks(); self.run_checks(task="t2")
        self.assertEqual(self.runs(), 2)
        self.cfg([self.counting()])
        self.run_checks(task="t3"); self.run_checks(task="t4")
        self.assertEqual(self.runs(), 3)                     # recorded at t3, reused at t4
        p = self.w / ".agentickit" / "checks" / C.VERIFIED
        d = json.loads(p.read_text(encoding="utf-8"))
        for v in d.values():
            v["at"] -= 25 * 3600                             # older than reuse_hours (24)
        p.write_text(json.dumps(d), encoding="utf-8")
        self.run_checks(task="t5")
        self.assertEqual(self.runs(), 4)
        self.assertEqual(C.forget_verified(self.w, "E9-T9"), 0)   # another ticket's: nothing
        self.assertEqual(C.forget_verified(self.w, "E1-T1"), 1)
        self.run_checks(task="t6")
        self.assertEqual(self.runs(), 5)


class BuildDir(Base):
    def entry(self, name="debug"):
        code = (f"import os,sys; d=sys.argv[1]; os.makedirs(d, exist_ok=True); open(os.path.join(d,'obj'),'a').write('x'); "
                f"open(r'{self.count}','a').write('{name}\\n')")
        return {"name": name, "cmd": f'"{PY}" -c "{code}" "{{build_dir}}"'}

    def test_folder_per_worktree_ticket_and_check(self):
        self.cfg([self.entry("debug"), self.entry("release")])
        r = self.run_checks()
        exp = self.w / ".agentickit" / "build" / "ticket-E1-T1" / "E1-T1"
        self.assertEqual({Path(i["build_dir"]) for i in r["items"]}, {exp / "debug", exp / "release"})
        self.assertTrue((exp / "debug" / "obj").exists())
        self.assertTrue((exp / ".afk-used").exists())
        self.assertEqual(git(self.wt, "status", "--porcelain"), "")   # outside the worktree: git never sees it

    def test_deleted_folder_means_a_full_run(self):
        import shutil
        self.cfg([self.entry()])
        self.run_checks()
        shutil.rmtree(self.w / ".agentickit" / "build" / "ticket-E1-T1" / "E1-T1" / "debug")
        r = self.run_checks(task="t2")
        self.assertFalse(r.get("reused"))
        self.assertEqual(self.runs(), 2)

    def test_qa_note_has_the_filled_commands(self):
        self.cfg([self.entry("debug"), self.counting("lint")])
        note = C.qa_build_note(self.w, str(self.wt), "E1-T1", "afk/E1-T1")
        bd = self.w / ".agentickit" / "build" / "ticket-E1-T1" / "E1-T1" / "debug"
        self.assertIn(str(bd), note)
        self.assertIn("- debug:", note)
        self.assertNotIn("- lint:", note)                    # no {build_dir}: nothing to share
        self.assertNotIn("{build_dir}", note)
        self.cfg([self.counting("lint")])
        self.assertEqual(C.qa_build_note(self.w, str(self.wt), "E1-T1"), "")

    def test_worktree_of_a_subfolder(self):
        (self.wt / "src").mkdir()
        top, br = C.worktree_of(str(self.wt / "src"))
        self.assertEqual(Path(top).resolve(), self.wt.resolve())
        self.assertEqual(br, "dev")
        self.assertEqual(C.worktree_of(""), ("", ""))

    def test_prune_done_and_stale_keep_current(self):
        cfg = {"build_root": ".agentickit/build", "build_keep_hours": 48}
        b = self.w / ".agentickit" / "build" / "ticket-x"
        for t in ("E1-T1", "E1-T2", "E1-T3"):
            (b / t / "debug").mkdir(parents=True)
            (b / t / ".afk-used").touch()
        (self.w / "BACKLOG.md").write_text("## E1 — e\n- E1-T1 | done | P1 | a | deps: -\n- E1-T2 | todo | P1 | b | deps: -\n"
                                           "- E1-T3 | todo | P1 | c | deps: -\n", encoding="utf-8")
        old = time.time() - 49 * 3600
        os.utime(b / "E1-T3" / ".afk-used", (old, old))
        gone = C.prune_builds(self.w, cfg, keep={"E1-T2"})
        self.assertEqual(sorted(gone), ["ticket-x/E1-T1", "ticket-x/E1-T3"])
        self.assertTrue((b / "E1-T2").exists())
        self.assertEqual(C.delete_builds(self.w, "E1-T2"), ["ticket-x/E1-T2"])


class Durations(unittest.TestCase):
    def test_short_runs_in_seconds(self):
        self.assertEqual([C.dur(x) for x in (0, 0.4, 22.3, 59.6, 61, 2700, 3900)],
                         ["0 s", "0 s", "22 s", "1 min", "1 min", "45 min", "1 h 05 min"])


class Wiring(unittest.TestCase):
    def test_qa_gets_the_note(self):
        import inspect
        from agentickit import daemon, pipeline
        self.assertIn("_qa_build_note(runner.workdir, cwd, ticket_id, branch)", inspect.getsource(pipeline))
        src = inspect.getsource(daemon)
        self.assertIn('"hookEventName": "SubagentStart", "additionalContext"', src)
        from agentickit.hooks import OBSERVE_EVENTS
        self.assertIn("SubagentStart", OBSERVE_EVENTS)

    def test_settings(self):
        from agentickit.config_file import checks_settings
        from agentickit.settings_schema import FIELDS as SETTINGS
        w = Path(tempfile.mkdtemp())
        s = checks_settings(w)
        self.assertEqual((s["reuse"], s["reuse_hours"], s["build_root"], s["build_keep_hours"]),
                         (True, 24.0, ".agentickit/build", 48.0))
        paths = {x["path"] for x in SETTINGS}
        self.assertTrue({"checks.reuse", "checks.reuse_hours", "checks.build_root", "checks.build_keep_hours"} <= paths)

    def test_cli(self):
        from click.testing import CliRunner
        from agentickit.cli import main
        w = Path(tempfile.mkdtemp())
        (w / ".agentickit").mkdir()
        old = os.getcwd()
        os.chdir(w)
        try:
            r = CliRunner().invoke(main, ["checks"])
            self.assertIn("no recorded green runs", r.output)
            r = CliRunner().invoke(main, ["checks", "--fresh", "--ticket", "E1-T1"])
            self.assertIn("next checks run in full", r.output)
        finally:
            os.chdir(old)


if __name__ == "__main__":
    unittest.main()
