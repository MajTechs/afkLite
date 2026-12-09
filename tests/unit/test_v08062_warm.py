"""v0.80.62 warm build folders (opt-in, checks.warm_builds): {build_dir} is kept per worktree and check from ticket to
ticket, so a ticket compiles only what changed; emptied every warm_fresh_every tickets and after a machine failure."""
from __future__ import annotations

import asyncio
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


class Warm(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.w = self.root / "proj"
        (self.w / ".agentickit").mkdir(parents=True)
        self.wt = init_repo(self.w / ".agentickit" / "worktrees" / "pool-1")
        self.count = self.root / "compiled.txt"

    def cfg(self, entries, mode="reused", **extra):
        (self.w / ".agentickit" / "config.yaml").write_text(yaml.safe_dump({
            "worktree": {"mode": mode},
            "checks": {"pre_merge": entries, "machine_lock": False, "warm_builds": True, **extra}}), encoding="utf-8")

    def build(self, name="debug", env_fail=False):
        """'Compiles' only when its output is missing, and counts the compiles."""
        code = (f"import os,sys; d=sys.argv[1]; o=os.path.join(d,'obj'); "
                f"c=0 if os.path.exists(o) else 1; os.makedirs(d, exist_ok=True); open(o,'a').close(); "
                f"open(r'{self.count}','a').write(str(c)); "
                + ("print('cannot access the file because it is being used by another process'); sys.exit(1)" if env_fail else "pass"))
        return {"name": name, "cmd": f'"{PY}" -c "{code}" "{{build_dir}}"'}

    def compiles(self):
        return self.count.read_text().count("1") if self.count.exists() else 0

    def check(self, ticket, log=None):
        git(self.wt, "commit", "-q", "--allow-empty", "-m", ticket)     # a new commit per ticket: no green-run reuse
        return asyncio.run(ChecksRunner(log or FakeLog(), self.w).run_pre_merge("t-" + ticket, ticket, str(self.wt), "b"))

    def test_next_ticket_compiles_nothing_new(self):
        self.cfg([self.build()])
        r1, r2 = self.check("E1-T1"), self.check("E1-T2")
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertEqual(self.compiles(), 1)
        bd = self.w / ".agentickit" / "build" / "pool-1" / C.WARM / "debug"
        self.assertEqual(Path(r2["items"][0]["build_dir"]), bd)
        self.assertEqual(C.warm_state(self.w, {"build_root": ".agentickit/build"}, str(self.wt))["tickets"], ["E1-T1", "E1-T2"])

    def test_fresh_every_n_tickets(self):
        self.cfg([self.build()], warm_fresh_every=2)
        log = FakeLog()
        for t in ("E1-T1", "E1-T2", "E1-T3", "E1-T4"):
            self.check(t, log)
        self.assertEqual(self.compiles(), 2)                        # T1 fresh, T3 emptied first
        said = [e.data.get("text", "") for e in log.events if getattr(e.type, "value", e.type) == "agent.thought"]
        self.assertTrue(any("fresh build every 2 tickets" in t for t in said), said)
        self.assertIn("kit checks: emptied the warm build folders",
                      (self.w / ".brain" / "runs" / "E1-T3.md").read_text(encoding="utf-8"))

    def test_same_ticket_twice_is_not_counted_twice(self):
        self.cfg([self.build()], warm_fresh_every=2)
        self.check("E1-T1"); self.check("E1-T1"); self.check("E1-T2")
        self.assertEqual(self.compiles(), 1)

    def test_machine_failure_empties_that_folder(self):
        self.cfg([self.build(env_fail=True)])
        r = self.check("E1-T1")
        self.assertFalse(r["ok"])
        self.assertEqual(r["items"][0]["class"], "environment")
        self.assertIn("warm build folder was emptied", r["items"][0]["env_reason"])
        self.assertFalse(Path(r["items"][0]["build_dir"]).exists())

    def test_fresh_worktree_mode_says_it_does_nothing(self):
        self.cfg([self.build()], mode="fresh")
        log = FakeLog()
        self.check("E1-T1", log)
        said = " ".join(e.data.get("text", "") for e in log.events if getattr(e.type, "value", e.type) == "agent.thought")
        self.assertIn("use worktree.mode: reused", said)

    def test_qa_note_says_kept(self):
        self.cfg([self.build()])
        note = C.qa_build_note(self.w, str(self.wt), "E1-T1")
        self.assertIn("kept from ticket to ticket", note)
        self.assertIn(str(self.w / ".agentickit" / "build" / "pool-1" / C.WARM / "debug"), note)
        self.cfg([self.build()], warm_builds=False)
        self.assertIn("new when the ticket started", C.qa_build_note(self.w, str(self.wt), "E1-T1"))

    def test_prune_and_delete(self):
        cfg = {"build_root": ".agentickit/build", "build_keep_hours": 48, "warm_keep_hours": 168, "warm_builds": True}
        wd = self.w / ".agentickit" / "build" / "pool-1" / C.WARM
        (wd / "debug").mkdir(parents=True)
        (wd / ".afk-used").touch()
        old = time.time() - 100 * 3600
        os.utime(wd / ".afk-used", (old, old))
        self.assertEqual(C.prune_builds(self.w, cfg), [])                     # 100 h < a week: kept
        os.utime(wd / ".afk-used", (old - 100 * 3600, old - 100 * 3600))
        self.assertEqual(C.prune_builds(self.w, cfg), [f"pool-1/{C.WARM}"])
        C.warm_prepare(self.w, cfg, str(self.wt), "E1-T7")
        self.assertEqual(C.delete_builds(self.w, "E1-T6"), [])
        self.assertEqual(C.delete_builds(self.w, "E1-T7"), [f"pool-1/{C.WARM}"])

    def test_settings(self):
        from agentickit.config_file import checks_settings
        from agentickit.settings_schema import FIELDS
        s = checks_settings(Path(tempfile.mkdtemp()))
        self.assertEqual((s["warm_builds"], s["warm_fresh_every"], s["warm_keep_hours"]), (False, 10, 168.0))
        self.assertTrue({"checks.warm_builds", "checks.warm_fresh_every", "checks.warm_keep_hours"} <= {f["path"] for f in FIELDS})


if __name__ == "__main__":
    unittest.main()
