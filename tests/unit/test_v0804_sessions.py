"""v0.80.4 (audit R5): one way to run a child session — both pipes drained, real limits, the whole tree stopped."""
from __future__ import annotations

import asyncio
import inspect
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from agentickit import sessions as S

PY = sys.executable


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:   # a zombie is not alive
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[1][0] != "Z"
    except OSError:
        return True


GRANDCHILD = ("import subprocess, sys, time\n"
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
              "print(p.pid, flush=True)\n"
              "time.sleep(120)\n")


class RunBlocking(unittest.TestCase):
    def test_chatty_stderr_does_not_deadlock(self):
        code = "import sys\nfor i in range(4000): sys.stderr.write('x' * 200 + '\\n')\nprint('done')\n"
        got = []
        r = S.run_blocking([PY, "-c", code], timeout_s=60, on_line=got.append)
        self.assertEqual(r["rc"], 0); self.assertEqual(got[-1].strip(), b"done")
        self.assertGreater(len(r["stderr"]), 100_000); self.assertFalse(r["timed_out"])

    def test_wall_clock_limit_on_a_silent_child_kills_the_tree(self):
        pids = []
        t0 = time.time()
        r = S.run_blocking([PY, "-c", GRANDCHILD], timeout_s=3, on_line=lambda b: pids.append(int(b.strip())))
        self.assertTrue(r["timed_out"]); self.assertLess(time.time() - t0, 30)
        self.assertTrue(pids)
        time.sleep(1.5)
        self.assertFalse(_alive(pids[0]), "the grandchild survived the stop")

    def test_idle_limit_and_stop_event(self):
        r = S.run_blocking([PY, "-c", "import time\nprint('hi', flush=True)\ntime.sleep(60)"], timeout_s=60, idle_s=2)
        self.assertTrue(r["idle"]); self.assertLess(r["seconds"], 20)
        import threading
        ev = threading.Event(); threading.Timer(1.0, ev.set).start()
        r = S.run_blocking([PY, "-c", "import time\ntime.sleep(60)"], timeout_s=60, stop=ev)
        self.assertTrue(r["stopped"]); self.assertLess(r["seconds"], 20)

    def test_stdin_data(self):
        got = []
        r = S.run_blocking([PY, "-c", "import sys\nprint(sys.stdin.read().upper())"], data=b"hello", timeout_s=30, on_line=got.append)
        self.assertEqual((r["rc"], got[0].strip()), (0, b"HELLO"))


class Async(unittest.TestCase):
    def test_timeout_stops_the_child_and_its_children(self):
        async def go():
            proc = await asyncio.create_subprocess_exec(PY, "-c", GRANDCHILD, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.PIPE, **S.popen_kwargs())
            line = await asyncio.wait_for(proc.stdout.readline(), 20)
            so, se, timed_out = await S.communicate(proc, None, 1.5)
            return int(line.strip()), proc, timed_out
        gpid, proc, timed_out = asyncio.run(go())
        self.assertTrue(timed_out); self.assertIsNotNone(proc.returncode)
        time.sleep(1.5)
        self.assertFalse(_alive(gpid))

    def test_in_time_returns_output(self):
        async def go():
            proc = await asyncio.create_subprocess_exec(PY, "-c", "print('ok')", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            return await S.communicate(proc, None, 30)
        so, se, timed_out = asyncio.run(go())
        self.assertEqual((so.strip(), timed_out), (b"ok", False))


class Leftovers(unittest.TestCase):
    def test_next_daemon_stops_what_the_last_one_left(self):
        d = Path(tempfile.mkdtemp()); reg = d / "procs.json"
        p = subprocess.Popen([PY, "-c", "import time; time.sleep(120)"], **S.popen_kwargs())
        old, S.REG_PATH = S.REG_PATH, reg
        try:
            S.track(p.pid, PY, "claude session")
            import json
            dd = json.loads(reg.read_text()); dd[str(p.pid)]["daemon"] = 1          # as if another daemon had started it
            dd["999999"] = {"exe": "claude.exe", "what": "gone", "t": 1, "daemon": 1}
            reg.write_text(json.dumps(dd))
            killed = S.reap_leftovers(reg)
            self.assertEqual([k["pid"] for k in killed], [p.pid])
            p.wait(15)
            self.assertEqual(json.loads(reg.read_text()), {})
            q = subprocess.Popen([PY, "-c", "import time; time.sleep(30)"], **S.popen_kwargs())
            S.track(q.pid, PY, "mine")                                               # this daemon's own child is left alone
            self.assertEqual(S.reap_leftovers(reg), [])
            S.untrack(q.pid); self.assertEqual(json.loads(reg.read_text()), {})
            S.kill_tree(q); q.wait(15)
        finally:
            S.REG_PATH = old
            if p.poll() is None:
                p.kill()


class Wiring(unittest.TestCase):
    def test_every_stop_reaches_the_tree(self):
        root = Path(__file__).resolve().parents[2] / "src" / "agentickit"
        for f in ("native.py", "projdocs.py", "checks.py", "runtimes.py"):
            t = (root / f).read_text(encoding="utf-8")
            self.assertNotRegex(t, r"\b(proc|_sp)\.kill\(\)", f)
            self.assertIn("_kill_tree(", t, f)
        for f in ("assistant.py", "chat.py", "quarantine.py", "suggest.py", "extensions.py", "cliagents.py"):   # judge: its plugin test
            t = (root / f).read_text(encoding="utf-8")
            self.assertNotIn("asyncio.wait_for(proc.communicate(", t, f)
            self.assertIn("_communicate(proc,", t, f)
        from agentickit import cliagents
        src = inspect.getsource(cliagents.run_once)
        self.assertIn("_ses.run_blocking(", src); self.assertNotIn("for raw in p.stdout", src)

    def test_silent_limit_restart_cleanup_and_event_loop(self):
        from agentickit import daemon, native
        from agentickit.config_file import stuck_settings
        self.assertEqual(stuck_settings(Path(tempfile.mkdtemp()))["silent_minutes"], 30.0)
        self.assertIn("silent for", inspect.getsource(native.NativeRunner._watchdog))
        self.assertIn("tools_since_progress", inspect.getsource(native.NativeRunner._watchdog))
        src = inspect.getsource(daemon)
        for s in ("_ses.reap_leftovers", "merges.recover_interrupted", "asyncio.to_thread(merges.tick)",
                  "asyncio.to_thread(merges.handle_request, body)", "asyncio.to_thread(merges.verify, body)"):
            self.assertIn(s, src, s)

    def test_interrupted_kit_merge_is_recovered(self):
        from _support import KitRepo, commit, git, tempdir
        with tempdir() as d:
            k = KitRepo(Path(d))
            try:
                self.assertEqual(k.merges.recover_interrupted(), "")
                commit(k.repo, "base side", {"a.txt": "base\n"})
                commit(k.wt, "branch side", {"a.txt": "branch\n"})
                subprocess.run(["git", "-C", str(k.repo), "merge", "--no-ff", k.branch], capture_output=True)   # conflict → MERGE_HEAD
                self.assertTrue((k.repo / ".git" / "MERGE_HEAD").exists())
                self.assertEqual(k.merges.recover_interrupted(), "")                 # no kit files aside: your merge, left alone
                aside = k.repo / ".agentickit" / "merge-aside" / "g0001" / ".brain" / "runs"
                aside.mkdir(parents=True); (aside / "E9-T1.md").write_text("ledger\n", encoding="utf-8")
                msg = k.merges.recover_interrupted()
                self.assertIn("aborted the half-done merge", msg); self.assertIn("put back 1", msg)
                self.assertFalse((k.repo / ".git" / "MERGE_HEAD").exists())
                self.assertEqual((k.repo / ".brain" / "runs" / "E9-T1.md").read_text(encoding="utf-8"), "ledger\n")
                self.assertFalse((k.repo / ".agentickit" / "merge-aside").exists())
            finally:
                k.close()


if __name__ == "__main__":
    unittest.main()
