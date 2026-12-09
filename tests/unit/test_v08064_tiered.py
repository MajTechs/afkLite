"""v0.80.64 tiered checks: `when: after_merge` checks run on the integration branch after N merges or when idle; a red
run holds auto-continue, finds the merge that broke it and asks with a drafted bug ticket (nothing reverted)."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

from _support import FakeLog, init_repo, git

from agentickit import tiered as T
from agentickit.checks import ChecksRunner

PY = sys.executable


def entry(name, when="ticket", fail_if=""):
    code = ("import pathlib,sys; t=pathlib.Path('src.txt').read_text() if pathlib.Path('src.txt').exists() else ''; "
            f"sys.exit(1 if {fail_if!r} and {fail_if!r} in t else 0)")
    return {"name": name, "cmd": f'"{PY}" -c "{code}"', "when": when}


class Split(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        (self.w / ".agentickit").mkdir()
        (self.w / "BACKLOG.md").write_text("## E1 — e\n- E1-T1 | todo | P1 | a | deps: -\n  tier: full\n"
                                           "- E1-T2 | todo | P1 | b | deps: -\n", encoding="utf-8")

    def test_split(self):
        es = [entry("debug"), entry("release", "after_merge"), entry("gate", "after-merge")]
        self.assertEqual(T.split(self.w, [entry("debug")], "E1-T2"), ([entry("debug")], [], ""))
        now, later, why = T.split(self.w, es, "E1-T2")
        self.assertEqual(([e["name"] for e in now], [e["name"] for e in later]), (["debug"], ["release", "gate"]))
        self.assertIn("after merges: release, gate", why)
        self.assertEqual(len(T.split(self.w, es, "E1-T1")[0]), 3)               # tier: full on the ticket
        self.assertEqual(len(T.split(self.w, es, "E1-T2", "full")[0]), 3)       # routed to full
        self.assertEqual(len(T.split(self.w, es, "E1-T2", "light")[0]), 1)

    def test_runner_defers(self):
        wt = init_repo(self.w / ".agentickit" / "worktrees" / "ticket-e1-t2")
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"checks": {"machine_lock": False, "pre_merge": [
            entry("debug"), entry("release", "after_merge")]}}), encoding="utf-8")
        r = asyncio.run(ChecksRunner(FakeLog(), self.w).run_pre_merge("t1", "E1-T2", str(wt), "b"))
        self.assertEqual([i["name"] for i in r["items"]], ["debug"])
        cr = ChecksRunner(FakeLog(), self.w)
        cr.tiers["E1-T2"] = "full"
        r = asyncio.run(cr.run_pre_merge("t2", "E1-T2", str(wt), "b"))
        self.assertEqual([i["name"] for i in r["items"]], ["debug", "release"])

    def test_merge_test_skips_later_checks(self):
        from agentickit.mergetest import _entries
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"checks": {"pre_merge": [
            entry("debug"), entry("release", "after_merge")]}}), encoding="utf-8")
        self.assertEqual([e["name"] for e in _entries(self.w, None, "E1-T2")[0]], ["debug"])


class Due(unittest.TestCase):
    def setUp(self):
        self.w = Path(tempfile.mkdtemp())
        (self.w / ".agentickit").mkdir()
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"checks": {"after_merge": {"every": 3, "idle_minutes": 10},
                                                                            "pre_merge": [entry("a"), entry("b", "after_merge")]}}), encoding="utf-8")

    def test_every_n_or_idle(self):
        t0 = time.time()
        self.assertEqual(T.due(self.w, 0, t0), "")
        T.note_merge(self.w, "E1-T1", "a" * 40, t0)
        self.assertEqual(T.due(self.w, 1, t0 + 60), "")
        self.assertEqual(T.due(self.w, 1, t0 + 3600), "")                       # runs going: not idle
        self.assertIn("idle 10 min", T.due(self.w, 0, t0 + 601))
        T.note_merge(self.w, "E1-T2", "b" * 40, t0 + 10); T.note_merge(self.w, "E1-T3", "c" * 40, t0 + 20)
        self.assertIn("3 merges", T.due(self.w, 2, t0 + 30))

    def test_red_waits_for_a_new_merge(self):
        t0 = time.time()
        T.note_merge(self.w, "E1-T1", "a" * 40, t0)
        st = T.load(self.w)
        st["last"] = {"state": "red", "at": t0 + 5}
        T._save(self.w, st)
        self.assertEqual(T.due(self.w, 0, t0 + 3600), "")
        T.note_merge(self.w, "E1-T2", "b" * 40, t0 + 10)
        self.assertNotEqual(T.due(self.w, 0, t0 + 3600), "")

    def test_nothing_without_a_later_check(self):
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"checks": {"pre_merge": [entry("a")]}}), encoding="utf-8")
        self.assertEqual(T.note_merge(self.w, "E1-T1", "a" * 40), 0)
        self.assertEqual(T.due(self.w, 0, time.time() + 9999), "")


class AfterMergeRun(unittest.TestCase):
    """A real repo: four merges, the third breaks the `release` check (after_merge)."""

    def setUp(self):
        self.w = init_repo(Path(tempfile.mkdtemp()) / "proj", branch="main")
        (self.w / ".gitignore").write_text(".agentickit/\n.brain/\n", encoding="utf-8")
        git(self.w, "add", "-A"); git(self.w, "commit", "-qm", "base")
        (self.w / ".agentickit").mkdir()
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({"git": {"integration_branch": "main"}, "checks": {
            "machine_lock": False, "after_merge": {"every": 4},
            "pre_merge": [entry("debug"), entry("release", "after_merge", fail_if="BAD")]}}), encoding="utf-8")
        self.verdicts = []

    def merge(self, ticket, text):
        (self.w / "src.txt").write_text(text, encoding="utf-8")
        git(self.w, "add", "-A"); git(self.w, "commit", "-qm", ticket)
        T.note_merge(self.w, ticket, git(self.w, "rev-parse", "HEAD"))

    def go(self):
        said = []
        r = asyncio.run(T.run(self.w, ChecksRunner(FakeLog(), self.w), "main",
                              verify=lambda sha, tk, v: self.verdicts.append((tk, v)), emit=said.append, why="test"))
        return r, said

    def test_green_clears(self):
        for i in range(4):
            self.merge(f"E1-T{i + 1}", f"ok {i}")
        r, _ = self.go()
        self.assertEqual(r["state"], "green")
        st = T.load(self.w)
        self.assertEqual((st["pending"], st["last_green"]), ([], git(self.w, "rev-parse", "HEAD")))
        self.assertEqual(self.verdicts, [("", "pass")])
        self.assertEqual(git(self.w, "status", "--porcelain"), "")              # your checkout untouched

    def test_merge_during_a_run_stays_waiting(self):
        for i in range(2):
            self.merge(f"E1-T{i + 1}", f"ok {i}")
        real = ChecksRunner.run_pre_merge

        async def slow(runner, *a, **kw):        # a merge lands while the checks run
            r = await real(runner, *a, **kw)
            self.merge("E1-T9", "ok late")
            return r
        ChecksRunner.run_pre_merge = slow
        try:
            r, _ = self.go()
        finally:
            ChecksRunner.run_pre_merge = real
        self.assertEqual(r["state"], "green")
        self.assertEqual([p["ticket"] for p in T.load(self.w)["pending"]], ["E1-T9"])

    def test_red_finds_the_culprit_and_cards_it(self):
        self.merge("E1-T1", "ok"); r, _ = self.go(); self.assertEqual(r["state"], "green")
        self.merge("E1-T2", "ok 2"); self.merge("E1-T3", "BAD"); self.merge("E1-T4", "BAD still"); self.merge("E1-T5", "BAD again")
        r, said = self.go()
        self.assertEqual(r["state"], "red")
        self.assertEqual(r["culprit"]["ticket"], "E1-T3")
        self.assertGreaterEqual(r["tested"], 1)
        self.assertEqual(r["failed"], ["release"])
        self.assertEqual(self.verdicts[-1], ("E1-T5", "fail"))
        led = (self.w / ".brain" / "runs" / "E1-T3.md").read_text(encoding="utf-8")
        self.assertIn("NEEDS HUMAN: [AFTER-MERGE RED] release", led)
        self.assertIn(f"{T.bug_id(r['culprit']['commit'][:12])} | todo | P0 |", led)
        self.assertIn("nothing was reverted", led)
        self.assertEqual([p["ticket"] for p in T.load(self.w)["pending"]], ["E1-T3", "E1-T4", "E1-T5"])
        self.assertTrue(any("broken by E1-T3" in s for s in said), said)
        self.assertFalse(T.load(self.w)["running"])

    def test_no_search_when_off(self):
        cfg = yaml.safe_load((self.w / ".agentickit" / "config.yaml").read_text())
        cfg["checks"]["after_merge"]["find_culprit"] = False
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
        self.merge("E1-T1", "ok"); self.go()
        self.merge("E1-T2", "BAD"); self.merge("E1-T3", "BAD 2")
        r, _ = self.go()
        self.assertEqual((r["state"], r["tested"], r["culprit"]["ticket"]), ("red", 0, "E1-T3"))


class Wiring(unittest.TestCase):
    def test_hooks_and_feature(self):
        import inspect
        from agentickit import daemon, features, native
        self.assertIn('_ext.call("checks.merged", orch.workdir, ticket or "", commit)', inspect.getsource(daemon))
        self.assertIn("self.checks.tiers[ticket_id] = tier", inspect.getsource(native))
        self.assertIn("tiered_checks", features.BY_ID)
        from agentickit import ext
        ext.reset()
        self.assertTrue(ext.has("checks.split") and ext.has("checks.merged"))


if __name__ == "__main__":
    unittest.main()
