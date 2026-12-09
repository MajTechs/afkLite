"""v0.80.43 (issue #1 items 8–13): a red check that is the machine's fault is told apart from a code failure, isn't
rerun, isn't sent back to a coder, and parks the ticket for the owner with the error lines; one build at a time per PC;
your commands before the checks; a targeted rerun before the full suite."""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

from _support import KitRepo, commit, tempdir, write

from agentickit import buildlock, checks

PY = sys.executable.replace("\\", "/")
ROOT = Path(__file__).resolve().parents[2]


def _say(text: str, rc: int = 1) -> str:
    """A check command that prints `text` and exits `rc` (any OS)."""
    return f'"{PY}" -c "import sys; print({text!r}); sys.exit({rc})"'


def _count(path: Path, text: str, rc: int) -> str:
    """Appends a line to `path` each time it runs (to count runs), prints text, exits rc."""
    p = str(path).replace("\\", "/")
    return f'"{PY}" -c "open({p!r},\'a\').write(\'x\\\\n\'); print({text!r}); raise SystemExit({rc})"'


class Lines(unittest.TestCase):
    def test_error_lines(self):
        log = ("-- Configuring\nfoo.c(3): fatal error C1902: Program database manager mismatch\nok line\n"
               "main.go:12: undefined: x\nFAILED: [code=2] build.ninja\n--- FAIL: TestX (0.01s)\nE    assert 1 == 2\n")
        got = checks.error_lines(log)
        self.assertEqual(got[0], "foo.c(3): fatal error C1902: Program database manager mismatch")
        self.assertIn("FAILED: [code=2] build.ninja", got)
        self.assertIn("--- FAIL: TestX (0.01s)", got)
        self.assertNotIn("ok line", got)
        self.assertEqual(checks.error_lines("x\nboom here\n", r"boom"), ["boom here"])

    def test_env_match(self):
        self.assertIn("C1902", checks.env_match("fatal error C1902: x"))
        self.assertEqual(checks.env_match("FAIL: TestAdd: expected 2 got 3"), "")
        self.assertEqual(checks.env_match("disk full!!", [r"disk full"]), "disk full")


class Runner(unittest.TestCase):
    def setUp(self):
        self._tmp = tempdir()
        self.home = Path(tempfile.mkdtemp())
        self._env = os.environ.get("AGENTICKIT_HOME")
        os.environ["AGENTICKIT_HOME"] = str(self.home)       # a private build lock
        self.k = KitRepo(Path(self._tmp.name))

    def tearDown(self):
        self.k.close()
        self._tmp.cleanup()
        if self._env is None:
            os.environ.pop("AGENTICKIT_HOME", None)
        else:
            os.environ["AGENTICKIT_HOME"] = self._env

    def _cfg(self, yaml: str) -> None:
        p = self.k.repo / ".agentickit" / "config.yaml"
        write(p, p.read_text(encoding="utf-8") + yaml)

    def _run(self) -> dict:
        return asyncio.run(self.k.runner.checks.run_pre_merge("t1", self.k.ticket, str(self.k.wt), self.k.branch))

    def test_environment_signature_is_not_rerun(self):
        cnt = self.k.repo.parent / "count.txt"
        self._cfg("checks:\n  rerun_red: 2\n  pre_merge:\n    - name: build\n      cmd: '"
                  + _count(cnt, "fatal error C1902: Program database manager mismatch", 1).replace("'", "''") + "'\n")
        res = self._run()
        self.assertFalse(res["ok"])
        self.assertEqual(res["environment"], ["build"])
        it = res["items"][0]
        self.assertEqual(it["class"], "environment")
        self.assertIn("C1902", it["env_reason"])
        self.assertEqual(cnt.read_text().count("x"), 1)       # not rerun: the same machine fails the same way
        self.assertNotIn("_text", it)
        self.assertIn("ENVIRONMENT, not your code", self.k.runner.checks.red_brief_section(res))

    def test_probe_decides(self):
        self._cfg("checks:\n  pre_merge:\n    - name: build\n      cmd: '" + _say("error: weird thing").replace("'", "''")
                  + "'\n      probe: '" + _say("probe: compiler missing", 1).replace("'", "''") + "'\n")
        res = self._run()
        self.assertEqual(res["items"][0]["class"], "environment")
        self.assertIn("probe fails too", res["items"][0]["env_reason"])

    def test_code_failure_stays_code(self):
        self._cfg("checks:\n  pre_merge:\n    - name: tests\n      cmd: '" + _say("--- FAIL: TestAdd").replace("'", "''")
                  + "'\n      probe: '" + _say("ok", 0).replace("'", "''") + "'\n")
        res = self._run()
        self.assertEqual(res["items"][0]["class"], "code")
        self.assertEqual(res["environment"], [])
        self.assertEqual(res["items"][0]["errors"], ["--- FAIL: TestAdd"])

    def test_targeted_rerun_first(self):
        full, tgt = self.k.repo.parent / "full.txt", self.k.repo.parent / "tgt.txt"
        self._cfg("checks:\n  rerun_red: 1\n  pre_merge:\n    - name: suite\n      cmd: '"
                  + _count(full, "--- FAIL: TestX", 1).replace("'", "''") + "'\n      rerun_cmd: '"
                  + _count(tgt, "--- FAIL: TestX again", 1).replace("'", "''") + "'\n")
        res = self._run()
        self.assertFalse(res["ok"])
        self.assertEqual(full.read_text().count("x"), 1)      # the targeted rerun was red: no second full run
        self.assertEqual(tgt.read_text().count("x"), 1)
        self.assertFalse(res["items"][0]["rerun"]["ok"])

    def test_targeted_green_then_full(self):
        full, tgt = self.k.repo.parent / "full.txt", self.k.repo.parent / "tgt.txt"
        self._cfg("checks:\n  rerun_red: 1\n  pre_merge:\n    - name: suite\n      cmd: '"
                  + _count(full, "--- FAIL: TestX", 1).replace("'", "''") + "'\n      rerun_cmd: '"
                  + _count(tgt, "ok", 0).replace("'", "''") + "'\n")
        self._run()
        self.assertEqual(full.read_text().count("x"), 2)      # targeted green → the full suite once more

    def test_before_commands_run(self):
        mark = self.k.repo.parent / "before.txt"
        self._cfg("checks:\n  before:\n    - '" + _count(mark, "cleared", 0).replace("'", "''")
                  + "'\n  pre_merge:\n    - name: t\n      cmd: '" + _say("ok", 0).replace("'", "''") + "'\n")
        self.assertTrue(self._run()["ok"])
        self.assertEqual(mark.read_text().count("x"), 1)

    def test_build_lock_busy_is_environment(self):
        self._cfg("checks:\n  lock_wait_minutes: 0.02\n  pre_merge:\n    - name: t\n      cmd: '" + _say("ok", 0).replace("'", "''") + "'\n")

        async def go():
            async with buildlock.BuildLock("other-project", "its checks", 5) as ok:
                self.assertTrue(ok)
                return await self.k.runner.checks.run_pre_merge("t1", self.k.ticket, str(self.k.wt), self.k.branch)
        res = asyncio.run(go())
        self.assertFalse(res["ok"])
        self.assertEqual(res["environment"], ["t"])
        self.assertIn("BUILD LOCK BUSY", res["items"][0]["errors"][0])
        self.assertIsNone(buildlock.holder())                 # released
        self.assertTrue(self._run()["ok"])                    # and free for the next one

    def test_env_failure_parks_for_the_owner(self):
        k = self.k
        k.sha = commit(k.wt, "E9-T1: code", {"src/a.py": "a = 1\n"})
        self._cfg("checks:\n  pre_merge:\n    - name: build\n      cmd: '"
                  + _say("LINK : fatal error LNK1104: cannot open file x.lib").replace("'", "''") + "'\n")
        k.complete()
        from agentickit.backlog import load_backlog
        self.assertEqual(load_backlog(k.repo / "BACKLOG.md").get(k.ticket).status, "blocked")
        self.assertFalse(k.merged())
        evs = k.log.list_events_of_type(["run.result"])
        q = " ".join(str(x) for e in evs for x in (e.data or {}).get("questions") or [])
        self.assertIn("HOST FIX NEEDED", q)
        self.assertIn("LNK1104", q)


class Lock(unittest.TestCase):
    def test_stale_lock_is_taken_over(self):
        home = Path(tempfile.mkdtemp())
        old = os.environ.get("AGENTICKIT_HOME")
        os.environ["AGENTICKIT_HOME"] = str(home)
        try:
            buildlock.path().write_text('{"pid": 999999, "beat": 0, "project": "gone"}', encoding="utf-8")
            self.assertIsNone(buildlock.holder())

            async def go():
                async with buildlock.BuildLock("p", "x", 1) as ok:
                    return ok, buildlock.holder()
            ok, h = asyncio.run(go())
            self.assertTrue(ok)
            self.assertEqual(h["project"], "p")
        finally:
            if old is None:
                os.environ.pop("AGENTICKIT_HOME", None)
            else:
                os.environ["AGENTICKIT_HOME"] = old

    def test_agent_build_waits_while_locked(self):
        from agentickit import hooks
        home = Path(tempfile.mkdtemp())
        w = Path(tempfile.mkdtemp())
        write(w / ".agentickit" / "config.yaml", "checks:\n  lock_commands: ['build.bat*', 'cmake --build*']\n")
        old = os.environ.get("AGENTICKIT_HOME")
        os.environ["AGENTICKIT_HOME"] = str(home)
        try:
            pl = {"tool_name": "Bash", "tool_input": {"command": "cd x && build.bat Debug"}}
            self.assertEqual(hooks.guard("t1", pl, {"cwd": str(w)}, w, [])[0], "allow")

            async def go():
                async with buildlock.BuildLock("other", "its checks", 1):
                    return hooks.guard("t1", pl, {"cwd": str(w)}, w, []), \
                        hooks.guard("t1", {"tool_name": "Bash", "tool_input": {"command": "go test ./..."}}, {"cwd": str(w)}, w, [])
            (dec, why), (dec2, _) = asyncio.run(go())
            self.assertEqual(dec, "deny")
            self.assertIn("BUILD LOCK BUSY", why)
            self.assertEqual(dec2, "allow")                    # not a listed command
        finally:
            if old is None:
                os.environ.pop("AGENTICKIT_HOME", None)
            else:
                os.environ["AGENTICKIT_HOME"] = old


class Pipeline(unittest.TestCase):
    def test_env_hold(self):
        from agentickit import pipeline
        from agentickit.providers import RouteHold
        pipeline._env_hold({"ok": True}, "T1")
        pipeline._env_hold({"ok": False, "environment": []}, "T1")
        with self.assertRaises(RouteHold) as cm:
            pipeline._env_hold({"ok": False, "environment": ["b"], "items": [
                {"name": "b", "ok": False, "class": "environment", "env_reason": "the log says `C1902`", "errors": ["x C1902"]}]}, "T1")
        self.assertEqual(cm.exception.kind, "environment")
        self.assertIn("HOST FIX NEEDED", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
