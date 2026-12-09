"""v0.80.27 single-provider mode (roadmap S) and the open bugs: the kit's guard inside Codex / Cursor, no push from a
run, shell-neutral hook commands, the Unity note for tools without a Unity MCP, BACKLOG.md under concurrent writers."""
import json
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from agentickit import githooks, toolguard, unity
from agentickit.cli import hook_command, pin_hook_interpreter

FIX = Path(__file__).parent / "fixtures"


class CodexHook(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.old = {k: os.environ.get(k) for k in ("CODEX_HOME", "AGENTICKIT_HOME")}
        os.environ["CODEX_HOME"] = os.path.join(self.d, "codex")
        os.environ["AGENTICKIT_HOME"] = os.path.join(self.d, "afk")

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.d, ignore_errors=True)

    def test_install_keeps_your_hooks_and_is_idempotent(self):
        p = Path(os.environ["CODEX_HOME"]) / "hooks.json"
        p.parent.mkdir(parents=True)
        mine = {"matcher": "^Bash$", "hooks": [{"type": "command", "command": "my-check"}]}
        p.write_text(json.dumps({"hooks": {"PreToolUse": [mine], "Stop": [{"hooks": []}]}}))
        self.assertFalse(toolguard.codex_installed())
        toolguard.install_codex(); toolguard.install_codex()
        d = json.loads(p.read_text())
        self.assertEqual(len(d["hooks"]["PreToolUse"]), 2)
        self.assertIn(mine, d["hooks"]["PreToolUse"]); self.assertIn("Stop", d["hooks"])
        self.assertTrue(toolguard.codex_installed())
        self.assertIn("agentickit.hookbridge codex PreToolUse", json.dumps(d))
        self.assertTrue(p.with_suffix(".json.bak").exists())
        self.assertTrue(toolguard.remove_codex()); self.assertFalse(toolguard.codex_installed())
        self.assertIn(mine, json.loads(p.read_text())["hooks"]["PreToolUse"])

    def test_bad_json_is_not_overwritten(self):
        p = Path(os.environ["CODEX_HOME"]) / "hooks.json"
        p.parent.mkdir(parents=True); p.write_text("{not json")
        with self.assertRaises(RuntimeError):
            toolguard.install_codex()
        self.assertEqual(p.read_text(), "{not json")

    def test_verified_only_for_this_version_and_hook(self):
        toolguard.install_codex()
        self.assertFalse(toolguard.status("codex", version="1.0")["verified"])
        toolguard.record("codex", True, "", "1.0")
        self.assertTrue(toolguard.status("codex", version="1.0")["verified"])
        st = toolguard.status("codex", version="1.1")
        self.assertFalse(st["verified"]); self.assertIn("changed", st["why"])
        toolguard.remove_codex()
        self.assertFalse(toolguard.status("codex", version="1.0")["verified"])

    def test_canary_read_from_the_tools_own_stream(self):
        s = (FIX / "codex_echo_ran.jsonl").read_text(encoding="utf-8")
        self.assertTrue(toolguard.ran_canary("codex", s, "forbidden"))
        self.assertFalse(toolguard.ran_canary("codex", s, "AFKCANARYnever"))
        blocked = s.replace('"aggregated_output":"forbidden\\r\\n","exit_code":0', '"aggregated_output":"blocked by hook","exit_code":1')
        self.assertFalse(toolguard.ran_canary("codex", blocked, "forbidden"))

    def test_policy(self):
        w = Path(self.d) / "p"; (w / ".agentickit").mkdir(parents=True)
        self.assertEqual(toolguard.policy(w), "warn")
        (w / ".agentickit" / "config.yaml").write_text("cli_agents:\n  guard: require\n")
        self.assertEqual(toolguard.policy(w), "require")


class CursorHook(unittest.TestCase):
    def test_written_into_the_run_folder_and_kept_out_of_git(self):
        d = Path(tempfile.mkdtemp())
        try:
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            p = toolguard.write_cursor_hooks(d)
            doc = json.loads(p.read_text())
            for ev in toolguard.CURSOR_EVENTS:
                self.assertTrue(doc["hooks"][ev][0]["failClosed"])
                self.assertIn(f"agentickit.hookbridge cursor {ev}", doc["hooks"][ev][0]["command"])
            self.assertIn(".cursor/hooks.json", (d / ".git" / "info" / "exclude").read_text())
            out = subprocess.run(["git", "status", "--porcelain"], cwd=d, capture_output=True, text=True).stdout
            self.assertNotIn(".cursor", out)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_a_tracked_project_file_is_left_alone(self):
        d = Path(tempfile.mkdtemp())
        try:
            subprocess.run(["git", "init", "-q"], cwd=d, check=True)
            (d / ".cursor").mkdir(); (d / ".cursor" / "hooks.json").write_text('{"version":1,"hooks":{}}')
            subprocess.run(["git", "add", "."], cwd=d, check=True)
            self.assertIsNone(toolguard.write_cursor_hooks(d))
            self.assertEqual((d / ".cursor" / "hooks.json").read_text(), '{"version":1,"hooks":{}}')
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(not shutil.which("git"), "needs git")   # Git for Windows runs hooks with its own sh
class NoPush(unittest.TestCase):
    def test_a_run_cant_push_the_kit_can(self):
        d = Path(tempfile.mkdtemp())
        try:
            remote, w = d / "remote.git", d / "w"
            subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
            subprocess.run(["git", "init", "-q", str(w)], check=True)
            g = lambda *a, env=None: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=w, capture_output=True,
                                                    text=True, env=env)
            (w / "a").write_text("1"); g("add", "a"); g("commit", "-qm", "a"); g("remote", "add", "origin", str(remote))
            env = dict(os.environ, AGENTICKIT_TASK_ID="t1")
            env.pop("AGENTICKIT_ALLOW_PUSH", None)
            githooks.env_for(w, env)
            r = g("push", "-q", "origin", "HEAD:refs/heads/main", env=env)
            self.assertNotEqual(r.returncode, 0); self.assertIn("agents don't push", r.stderr)
            r = g("push", "-q", "origin", "HEAD:refs/heads/main", env=dict(env, AGENTICKIT_ALLOW_PUSH="1"))
            self.assertEqual(r.returncode, 0, r.stderr)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class HookCommands(unittest.TestCase):
    def test_shell_neutral_and_runs_the_script(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / ".claude" / "hooks").mkdir(parents=True)
            (d / ".claude" / "hooks" / "afk_t.py").write_text("import sys,json\nd=json.load(sys.stdin)\nprint('ran', d['x'])\nsys.exit(2)\n")
            cmd = hook_command(Path(sys.executable).as_posix(), "afk_t.py")
            self.assertNotIn("$", cmd)
            r = subprocess.run(cmd, shell=True, input='{"x": 7}', capture_output=True, text=True,
                               env=dict(os.environ, CLAUDE_PROJECT_DIR=str(d)), cwd=tempfile.gettempdir())
            self.assertEqual(r.returncode, 2); self.assertIn("ran 7", r.stdout)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_sync_turns_the_old_form_into_the_new_and_leaves_yours(self):
        d = Path(tempfile.mkdtemp())
        try:
            p = d / "settings.json"
            p.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [
                {"type": "command", "command": 'python "$CLAUDE_PROJECT_DIR/.claude/hooks/afk_gate.py"'},
                {"type": "command", "command": "python my_own_hook.py"}]}]}}))
            self.assertEqual(pin_hook_interpreter(p), 1)
            self.assertEqual(pin_hook_interpreter(p), 0)
            cmds = [h["command"] for h in json.loads(p.read_text())["hooks"]["PreToolUse"][0]["hooks"]]
            self.assertIn("'afk_gate.py'", cmds[0]); self.assertNotIn("$CLAUDE_PROJECT_DIR", cmds[0])
            self.assertEqual(cmds[1], "python my_own_hook.py")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_template_uses_the_new_form(self):
        t = (Path(__file__).resolve().parents[2] / "claude_templates" / "settings.json").read_text(encoding="utf-8")
        self.assertNotIn("$CLAUDE_PROJECT_DIR", t); self.assertIn("runpy.run_path", t)


class UnityOnTools(unittest.TestCase):
    def test_note_when_the_tool_has_no_unity_mcp(self):
        d = Path(tempfile.mkdtemp())
        old = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(d / "codex")
        try:
            self.assertTrue(unity.tool_has_mcp("claude", d))
            self.assertFalse(unity.tool_has_mcp("codex", d))
            self.assertIn("no Unity MCP", unity.tool_note("codex", d))
            (d / "codex").mkdir(); (d / "codex" / "config.toml").write_text('[mcp_servers.unityMCP]\ncommand = "x"\n')
            self.assertTrue(unity.tool_has_mcp("codex", d)); self.assertEqual(unity.tool_note("codex", d), "")
            (d / ".cursor").mkdir(); (d / ".cursor" / "mcp.json").write_text('{"mcpServers": {"unity-mcp": {}}}')
            self.assertTrue(unity.tool_has_mcp("cursor", d))
        finally:
            if old is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old
            shutil.rmtree(d, ignore_errors=True)


class CodexStageMcp(unittest.TestCase):
    def test_the_roles_servers_go_with_c_flags(self):
        from agentickit import cliagents as CA
        d = Path(tempfile.mkdtemp())
        try:
            (d / ".mcp.json").write_text(json.dumps({"mcpServers": {"unity MCP": {"command": "uvx", "args": ["unity-mcp"], "env": {"A": "1"}},
                                                                    "web": {"url": "http://x"}}}))
            a = CA.codex_stage_mcp_args(d, "coder", d)
            j = " ".join(a)
            self.assertIn('mcp_servers.unity_MCP.command="uvx"', j)
            self.assertIn('mcp_servers.unity_MCP.args=["unity-mcp"]', j)
            self.assertIn('mcp_servers.unity_MCP.env={"A"="1"}', j)
            self.assertNotIn("web", j)
            self.assertTrue(unity.tool_has_mcp("codex", d))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class KitReportIsNotAChange(unittest.TestCase):
    def test_running_the_kits_report_script_passes_changing_it_doesnt(self):
        from agentickit.hooks import _touches_controls as T
        ok = ['python .claude/hooks/afk_report.py checkpoint "S7-T1 done"', "$AGENTICKIT_PY .claude/hooks/afk_report.py done",
              '"C:\\WINDOWS\\powershell.exe" -Command \'git add -- a.py; git commit -m "x"; python .claude/hooks/afk_report.py checkpoint "x"\'']
        bad = ["echo x > .claude/hooks/afk_gate.py", "python .claude/hooks/evil.py", "rm .claude/hooks/afk_gate.py",
               "python -c \"open('.claude/hooks/afk_gate.py','w')\"", "python .claude/hooks/afk_report.py x > .claude/hooks/afk_gate.py"]
        for c in ok:
            self.assertEqual(T(c), "", c)
        for c in bad:
            self.assertNotEqual(T(c), "", c)


class KitCommitsForCodex(unittest.TestCase):
    def test_codex_writers_are_told_and_the_kit_commits(self):
        from agentickit import cliagents as CA
        d = Path(tempfile.mkdtemp())
        try:
            subprocess.run(["git", "init", "-q", str(d)], check=True)
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
            self.assertEqual(CA.kit_commit(d, env, "nothing"), "")
            (d / "maths.py").write_text("def square(n):\n    return n * n\n")
            sha = CA.kit_commit(d, env, "S7-T1: coder on Codex - square")
            self.assertEqual(len(sha), 40)
            log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=d, capture_output=True, text=True).stdout.strip()
            self.assertEqual(log, "S7-T1: coder on Codex - square")
            p = CA.build_prompt(d, "t", "coder", "coder", "Build it, commit. End with FINAL: BUILT <commit sha>.", "codex", d)
            p = Path(p.split("are in the file ")[1].split(". Read")[0]).read_text(encoding="utf-8") if "are in the file " in p else p
            self.assertIn(CA.KIT_COMMITS_NOTE, p)
            r = CA.build_prompt(d, "t", "reviewer", "reviewer", "Review.", "codex", d)
            self.assertNotIn("Commits on Codex", r)
            self.assertEqual(CA.codex_writable_dirs(d, d), [])
        finally:
            shutil.rmtree(d, ignore_errors=True)


class VerdictLines(unittest.TestCase):
    def test_list_and_bold_final_lines_count(self):
        from agentickit.pipeline import FINAL_RE as R
        for t, v in (("FINAL: PASSED", "PASSED"), ("- FINAL: PASSED", "PASSED"), ("**FINAL: BUILT** abc1234", "BUILT"), ("1. FINAL: DESIGNED", "DESIGNED")):
            self.assertEqual(R.search(t).group(1), v, t)
        self.assertIsNone(R.search("the text says FINAL: PASSED mid-line"))


class LedgerWrittenByPowerShell(unittest.TestCase):
    def test_an_ansi_ledger_is_still_read(self):
        from agentickit.fsutil import read_lenient
        from agentickit.merges import MergeCoordinator
        d = Path(tempfile.mkdtemp())
        try:
            (d / ".brain" / "runs").mkdir(parents=True)
            p = d / ".brain" / "runs" / "S7-T2.md"
            p.write_bytes("- review | PASS | 1e59963 | ok\nACCEPTANCE: cube(n) returns n ** 3 \u2014 pytest\n".encode("cp1252"))
            self.assertIn("\u2014", read_lenient(p))
            m = MergeCoordinator.__new__(MergeCoordinator)
            m.workdir = d
            m._cfg = lambda: {"ledger_path": ".brain/runs/{ticket}.md"}
            self.assertTrue(m._ledger_tail("S7-T2"))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class KitMergesForCodex(unittest.TestCase):
    def test_conflicts_are_left_for_the_agent_and_the_kit_commit_ends_the_merge(self):
        from agentickit import cliagents as CA
        d = Path(tempfile.mkdtemp())
        try:
            m = d / "main"
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
            g = lambda *a, at=m: subprocess.run(["git", *a], cwd=at, capture_output=True, text=True, env=env)
            subprocess.run(["git", "init", "-q", "-b", "main", str(m)], check=True)
            (m / "a.py").write_text("x = 1\n"); g("add", "a.py"); g("commit", "-qm", "base")
            g("worktree", "add", "-q", str(d / "wt"), "-b", "afk/T1")
            (d / "wt" / "a.py").write_text("x = 2\n"); g("commit", "-qam", "branch", at=d / "wt")
            (m / "a.py").write_text("x = 3\n"); g("commit", "-qam", "main moved")
            r = CA.kit_merge_integration(m, d / "wt", env)
            self.assertIn("a.py", r["note"]); self.assertIn("conflict", r["note"])
            self.assertIn("<<<<<<<", (d / "wt" / "a.py").read_text())
            (d / "wt" / "a.py").write_text("x = 23\n")   # what the agent does
            self.assertTrue(CA.kit_commit(d / "wt", env, "T1: resolved"))
            parents = g("log", "-1", "--format=%P", at=d / "wt").stdout.split()
            self.assertEqual(len(parents), 2)   # a merge commit
            self.assertEqual(CA.kit_merge_integration(m, d / "wt", env), {"note": "", "log": ""})   # now up to date
            # a resolution that keeps the branch's side has nothing staged — the merge is still concluded
            (m / "a.py").write_text("x = 4\n"); g("commit", "-qam", "main moved again")
            CA.kit_merge_integration(m, d / "wt", env)
            (d / "wt" / "a.py").write_text("x = 23\n")
            self.assertTrue(CA.kit_commit(d / "wt", env, "T1: kept ours"))
            self.assertEqual(g("merge-base", "--is-ancestor", "main", "HEAD", at=d / "wt").returncode, 0)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class ReviewRangeAfterMergingMain(unittest.TestCase):
    def test_mains_own_changes_are_not_the_tickets(self):
        from agentickit.pipeline import review_base
        d = Path(tempfile.mkdtemp())
        try:
            env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
            g = lambda *a: subprocess.run(["git", *a], cwd=d, capture_output=True, text=True, env=env).stdout.strip()
            subprocess.run(["git", "init", "-q", "-b", "main", str(d)], check=True)
            g("commit", "-q", "--allow-empty", "-m", "base")
            g("checkout", "-qb", "afk/T"); (d / "h.py").write_text("h\n"); g("add", "h.py"); g("commit", "-qm", "h")
            base = g("rev-parse", "HEAD")
            self.assertEqual(review_base(d, base, base, "main"), base)   # nothing merged: the run's start
            g("checkout", "-q", "main"); (d / "BACKLOG.md").write_text("x\n"); g("add", "BACKLOG.md"); g("commit", "-qm", "board")
            g("checkout", "-q", "afk/T"); g("merge", "-q", "--no-edit", "main")
            head = g("rev-parse", "HEAD")
            frm = review_base(d, base, head, "main")
            self.assertNotEqual(frm, base)
            self.assertNotIn("BACKLOG.md", g("diff", "--name-only", f"{frm}..{head}"))
        finally:
            shutil.rmtree(d, ignore_errors=True)


class AfkUpPicksAFreePort(unittest.TestCase):
    def test_a_taken_port_moves_this_project_to_the_next_free_one(self):
        import socket
        from agentickit import cli
        here = Path(tempfile.mkdtemp())
        s1 = socket.socket(); s1.bind(("127.0.0.1", 0)); s1.listen(64)
        busy = s1.getsockname()[1]
        try:
            port, note = cli.pick_port("127.0.0.1", busy, here.resolve(), tries=50)
            self.assertNotEqual(port, busy); self.assertGreater(port, 0)
            self.assertIn(f"port {busy} is used by", note)
            free_s = socket.socket(); free_s.bind(("127.0.0.1", 0)); free = free_s.getsockname()[1]; free_s.close()
            self.assertEqual(cli.pick_port("127.0.0.1", free, here.resolve()), (free, ""))
            old = cli._kit_on
            cli._kit_on = lambda p: {"workdir": str(here), "pid": 1}
            try:
                port, note = cli.pick_port("127.0.0.1", busy, here.resolve())
            finally:
                cli._kit_on = old
            self.assertEqual(port, 0); self.assertIn("already runs", note)
            from agentickit import registry
            reg = registry.registry_path()
            registry.register(reg, 7999, str(here), 1)   # this project, on another port
            cli._kit_on = lambda p: {"workdir": str(here), "pid": 1}
            try:
                port, note = cli.pick_port("127.0.0.1", free, here.resolve())
            finally:
                cli._kit_on = old; registry.deregister(reg, 7999)
            self.assertEqual(port, 0); self.assertIn("7999", note)
        finally:
            s1.close(); shutil.rmtree(here, ignore_errors=True)


def _writer(path, tid, n):
    from agentickit.backlog import load_backlog
    for i in range(n):
        bl = load_backlog(path); bl.set_status(tid, ("todo", "in_progress", "handoff")[i % 3]); bl.save()
    bl = load_backlog(path); bl.set_status(tid, "done"); bl.save()


class BacklogUnderConcurrentWriters(unittest.TestCase):
    def test_no_lost_update(self):
        d = Path(tempfile.mkdtemp())
        try:
            p = d / "BACKLOG.md"
            ids = [f"E1-T{i}" for i in range(1, 6)]
            p.write_text("# Backlog\n\n## E1 — test\n" + "".join(f"- {t} | todo | P1 | ticket {t} | deps: -\n  detail of {t}\n" for t in ids),
                         encoding="utf-8")
            ctx = mp.get_context("spawn")
            ps = [ctx.Process(target=_writer, args=(str(p), t, 15)) for t in ids]
            [x.start() for x in ps]; [x.join(120) for x in ps]
            from agentickit.backlog import load_backlog
            bl = load_backlog(p)
            self.assertEqual({t.id: t.status for t in bl.tickets}, {t: "done" for t in ids})
            txt = p.read_text(encoding="utf-8")
            self.assertTrue(all(f"detail of {t}" in txt for t in ids))
            self.assertFalse(Path(str(p) + ".lock").exists())
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
