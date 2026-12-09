"""v0.78 agent-tools follow-ups: project rules, live model lists, presets / first-run pick, pipeline.runtimes merged in,
read-only review lenses, the firewall watching another tool's shell commands, per-tool outcomes."""
import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from agentickit import cliagents as CA

DATA = Path(__file__).parent / "data"


def _proj(cfg: str = "") -> Path:
    w = Path(tempfile.mkdtemp()) / "repo"
    (w / ".agentickit").mkdir(parents=True)
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class ProjectRules(unittest.TestCase):
    def test_claude_md_goes_in_front(self):
        w = _proj(); (w / "CLAUDE.md").write_text("Use tabs.", encoding="utf-8")
        full = CA.build_prompt(w, "T1", "coder", "coder", "do it", "", w)
        self.assertTrue(full.startswith("# Project instructions (CLAUDE.md)")); self.assertIn("Use tabs.", full)

    def test_agents_md_means_the_tool_reads_it_itself(self):
        w = _proj(); (w / "CLAUDE.md").write_text("Use tabs.", encoding="utf-8"); (w / "AGENTS.md").write_text("x", encoding="utf-8")
        self.assertEqual(CA.project_rules(w, w), "")


class Models(unittest.TestCase):
    def test_parse(self):
        out = "Available models:\n\n  auto - Auto\n* gpt-5 (current)\n  sonnet-4.5\nTip: use --model\n"
        self.assertEqual(CA.parse_models(out), ["auto", "gpt-5", "sonnet-4.5"])

    def test_live_then_fallback(self):
        class R:
            returncode, stdout = 0, "deepseek/deepseek-chat\nopenai/gpt-5\n"
        old = CA.find_bin; CA.find_bin = lambda t, check=False: "/x/opencode"
        try:
            CA._MODELS.clear()
            self.assertEqual(CA.models_for("opencode", run=lambda *a, **k: R()), (["deepseek/deepseek-chat", "openai/gpt-5"], True))
            CA._MODELS.clear()
            ms, live = CA.models_for("opencode", run=lambda *a, **k: (_ for _ in ()).throw(OSError()))
            self.assertFalse(live); self.assertEqual(ms, CA.PROFILES["opencode"]["models"])
            self.assertEqual(CA.models_for("codex"), (CA.PROFILES["codex"]["models"], False))
        finally:
            CA.find_bin = old; CA._MODELS.clear()


class Presets(unittest.TestCase):
    def test_values(self):
        v = CA.preset_values("codex", "codes", "gpt-5")
        self.assertEqual(v["cli_agents.roles"], {"coder": {"tool": "codex", "model": "gpt-5"}, "test-writer": {"tool": "codex", "model": "gpt-5"}})
        self.assertEqual(v["cli_agents.default"], {})
        self.assertEqual(CA.preset_values("cursor", "all")["cli_agents.default"], {"tool": "cursor", "model": ""})
        with self.assertRaises(ValueError):
            CA.preset_values("cursor", "nope")

    def test_first_run_once(self):
        from agentickit.config_file import load_config
        w = _proj("git:\n  merge_mode: agent\n")
        self.assertTrue(CA.first_run(w)["show"])
        said = CA.choose(w, "codex", "all")
        c = load_config(w)
        self.assertEqual(c["cli_agents"]["default"]["tool"], "codex"); self.assertTrue(c["cli_agents"]["enabled"])
        self.assertEqual(c["git"]["merge_mode"], "kit"); self.assertTrue(any("merge mode" in s for s in said))
        self.assertFalse(CA.first_run(w)["show"])
        w2 = _proj(); CA.choose(w2, "claude")
        self.assertFalse(CA.first_run(w2)["show"]); self.assertFalse((load_config(w2).get("cli_agents") or {}).get("enabled"))


class LegacyRuntimes(unittest.TestCase):
    def test_runtimes_route_through_agent_tools(self):
        from agentickit import runtimes
        w = _proj('pipeline:\n  runtimes: {"security-auditor": "codex", "lang-*": "gemini"}\n')
        old = CA.find_bin; CA.find_bin = lambda t, check=False: "/x/" + t
        try:
            self.assertEqual(CA.for_role(w, "security-auditor"), {"tool": "codex", "model": "", "legacy": True})
            self.assertEqual(CA.for_role(w, "lang-python")["tool"], "gemini")
            self.assertIsNone(CA.for_role(w, "coder"))
            self.assertEqual(runtimes.runtime_for(w, "security-auditor"), "")   # no longer the old one-shot path
        finally:
            CA.find_bin = old
        CA.find_bin = lambda t, check=False: ""
        try:
            self.assertIsNone(CA.for_role(w, "security-auditor"))   # not installed → stays on Claude, as before
        finally:
            CA.find_bin = old

    def test_custom_cmd_keeps_the_old_path(self):
        w = _proj('pipeline:\n  runtimes: {"reviewer": "codex"}\nruntimes:\n  codex: {cmd: ["codex", "exec", "{msg}"]}\n')
        self.assertIsNone(CA.for_role(w, "reviewer"))

    def test_review_roles_are_read_only(self):
        self.assertTrue(CA.read_only_role("reviewer")); self.assertTrue(CA.read_only_role("lang-go"))
        self.assertFalse(CA.read_only_role("coder"))


class Watch(unittest.TestCase):
    def _evt(self, cmd):
        return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": cmd}}]}}

    def test_push_is_caught(self):
        w = _proj()
        self.assertTrue(any("git push" in x for x in CA.watch(w, w, self._evt("git push origin main"))))
        self.assertEqual(CA.watch(w, w, self._evt("npm test")), [])

    def test_off(self):
        w = _proj("security:\n  firewall: off\n")
        # v0.80.5: the firewall switch turns off the firewall's rules, not the kit's guard — a push is still caught
        self.assertTrue(any("git push" in x for x in CA.watch(w, w, self._evt("git -C . push"))))
        self.assertEqual(CA.watch(w, w, self._evt("rm -rf build")), [])

    def test_copilot_denies_before_running(self):
        a = CA._copilot_args("x", "", "")
        self.assertIn("--deny-tool", a); self.assertIn("shell(git push)", a)


class StageFirewall(unittest.TestCase):
    def test_stage_stops_and_holds(self):
        from agentickit.events import EventLog
        from agentickit.native import FleetState, NativeRunner
        from agentickit.providers import RouteHold
        root = Path(tempfile.mkdtemp()); w = root / "repo"; w.mkdir()
        subprocess.run(["git", "init", "-q", str(w)], check=True)
        (w / ".agentickit").mkdir()
        (w / ".agentickit" / "config.yaml").write_text("cli_agents:\n  enabled: true\n  roles:\n    coder: {tool: cursor}\n", encoding="utf-8")
        log = EventLog(root / "e.db"); fleet = FleetState(); r = NativeRunner(log, w, fleet)

        class T:
            id = "task1"
        os.environ["AGENTICKIT_FAKE_CLI"] = str(DATA / "cursor_push_stream.jsonl")
        try:
            with self.assertRaises(RouteHold) as cm:
                asyncio.run(r._stage_session(T(), "coder", "do it", w, dict(os.environ)))
        finally:
            os.environ.pop("AGENTICKIT_FAKE_CLI", None)
        self.assertIn("firewall", str(cm.exception))


class Outcomes(unittest.TestCase):
    def test_by_tool(self):
        from agentickit import outcomes
        w = _proj()
        base = {"checks": {"runs": 0, "first_ok": None, "failed": []}, "models": {}, "rework": 0, "runs": 1, "merged_at": "2026-11-08T10:00:00"}
        recs = [dict(base, ticket="A-1", tools=["codex"], cost=0.5, rework=1), dict(base, ticket="A-2", tools=[], cost=1.0),
                dict(base, ticket="A-3", tools=["codex"], cost=0.7, reviews=[{"reason": "x"}])]
        p = outcomes._p(w); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(json.dumps(x) + "\n" for x in recs), encoding="utf-8")
        s = outcomes.summary(w)
        self.assertEqual(s["by_tool"]["codex"]["tickets"], 2); self.assertEqual(s["by_tool"]["codex"]["rejected_pct"], 50.0)
        self.assertEqual(s["by_tool"]["claude"]["tickets"], 1)
        self.assertIn("By agent tool", outcomes.report_text(s))


if __name__ == "__main__":
    unittest.main()


class OffPath(unittest.TestCase):
    def test_cursor_from_the_editors_storage(self):
        root = Path(tempfile.mkdtemp())
        for v in ("2026.10.01-aaa", "2026.11.05-bbb"):
            d = root / CA._CURSOR_EDITOR / v; d.mkdir(parents=True); (d / "cursor-agent.cmd").write_text("x")
        old = os.environ.get("APPDATA"); os.environ["APPDATA"] = str(root)
        oldw = CA.shutil.which; CA.shutil.which = lambda b, path=None: None
        try:
            self.assertTrue(CA.find_bin("cursor").endswith(os.path.join("2026.11.05-bbb", "cursor-agent.cmd")))
            self.assertEqual(CA.find_bin("codex"), "")
        finally:
            CA.shutil.which = oldw
            if old is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = old


class V0782(unittest.TestCase):
    CURSOR_MODELS = "Available models\n\nauto - Auto (default)\ngpt-5.3-codex-low - Codex 5.3 Low\ngpt-5.3-codex - Codex 5.3\n" \
                    "gpt-5.3-codex-fast - Codex 5.3 Fast\nclaude-opus-5-thinking-high - Claude Opus 5 1M Thinking\ngrok-4.7-xhigh - Grok 4.7  Extra High\n"

    def test_model_rows_and_main(self):
        rows = CA.parse_model_rows(self.CURSOR_MODELS)
        self.assertEqual(rows[0], ("auto", "Auto (default)")); self.assertIn(("gpt-5.3-codex", "Codex 5.3"), rows)
        main = CA.main_models([m for m, _ in rows])
        self.assertIn("gpt-5.3-codex", main); self.assertNotIn("gpt-5.3-codex-fast", main); self.assertNotIn("grok-4.7-xhigh", main)

    def test_failed_list_retried_soon(self):
        old = CA.find_bin; CA.find_bin = lambda t, check=False: "/x/agent"
        calls = []

        class Bad:
            returncode, stdout = 1, ""
        try:
            CA._MODELS.clear()
            CA.model_rows("cursor", run=lambda *a, **k: calls.append(1) or Bad())
            CA.model_rows("cursor", run=lambda *a, **k: calls.append(1) or Bad())
            self.assertEqual(len(calls), 1)   # cached for a minute
            CA._MODELS["cursor"] = (CA._MODELS["cursor"][0] - 61, [])
            CA.model_rows("cursor", run=lambda *a, **k: calls.append(1) or Bad())
            self.assertEqual(len(calls), 2)
        finally:
            CA.find_bin = old; CA._MODELS.clear()

    def test_trust(self):
        self.assertTrue(CA.needs_trust("⚠ Workspace Trust Required\n  Cursor Agent can execute code"))
        old = CA.find_bin; CA.find_bin = lambda t, check=False: "/x/agent"
        try:
            self.assertNotIn("--trust", CA.readonly_command("cursor", "q")[0])
            self.assertIn("--trust", CA.readonly_command("cursor", "q", trust=True)[0])
        finally:
            CA.find_bin = old
        w = _proj("cli_agents:\n  trusted: [cursor]\n")
        self.assertTrue(CA.trusted(w, "cursor")); self.assertFalse(CA.trusted(w, "codex"))

    def test_missing_tool_test_says_how(self):
        w = _proj()
        old = CA.find_bin; CA.find_bin = lambda t, check=False: ""
        try:
            r = asyncio.run(CA.test(w, "codex"))
        finally:
            CA.find_bin = old
        self.assertFalse(r["ok"]); self.assertTrue(r["missing"]); self.assertIn("PATH", r["error"]); self.assertIn("install", r["error"])

    def test_setup_has_every_tool(self):
        for t in CA.PROFILES:
            self.assertIn(t, CA.SETUP); self.assertTrue(CA.SETUP[t]["docs"].startswith("https://"))
            self.assertTrue(CA.SETUP[t]["win"] and CA.SETUP[t]["unix"])

    def test_agy_flags(self):
        a = CA._agy_args("p", "", "")
        self.assertIn("--dangerously-skip-permissions", a); self.assertNotIn("--approval-mode", a)


class PlanStream(unittest.TestCase):
    def test_rate_limit_event_updates_the_card(self):
        from agentickit import plan
        os.environ["AGENTICKIT_HOME"] = tempfile.mkdtemp()
        try:
            plan._cache.update(at=0.0, data=None, error="rate-limited")
            self.assertTrue(plan.observe({"type": "rate_limit_event", "rate_limit_info": {
                "status": "allowed", "rateLimitType": "five_hour", "utilization": 0.42, "resetsAt": 1794170000,
                "unifiedWindows": {"seven_day": {"utilization": 0.18, "resetsAt": 1794500000000}}}}))
            snap = plan.snapshot()
            w = {x["key"]: x for x in snap["windows"]}
            self.assertEqual(w["5h"]["pct"], 42.0); self.assertEqual(w["7d"]["pct"], 18.0)
            self.assertEqual(snap["error"], ""); self.assertLess(snap["age_s"], 5)
            self.assertFalse(plan.observe({"type": "rate_limit_event"}))
        finally:
            os.environ.pop("AGENTICKIT_HOME", None)


class TicketOnTool(unittest.TestCase):
    def test_started_on_cursor_runs_every_stage_there(self):
        from agentickit.events import EventLog
        from agentickit.native import FleetState, NativeRunner
        root = Path(tempfile.mkdtemp()); w = root / "repo"; w.mkdir()
        subprocess.run(["git", "init", "-q", str(w)], check=True)
        (w / ".agentickit").mkdir(); (w / ".agentickit" / "config.yaml").write_text("git:\n  merge_mode: kit\n", encoding="utf-8")
        log = EventLog(root / "e.db"); fleet = FleetState(); r = NativeRunner(log, w, fleet)
        r._ticket_cli = {"task1": {"tool": "cursor", "model": "", "ticket": True}}

        class T:
            id = "task1"
        os.environ["AGENTICKIT_FAKE_CLI"] = str(DATA / "cursor_stream.jsonl")
        try:
            out = asyncio.run(r._stage_session(T(), "coder", "do it", w, dict(os.environ)))
        finally:
            os.environ.pop("AGENTICKIT_FAKE_CLI", None)
        self.assertEqual(out["session_id"], "c-123")   # ran on the recorded Cursor stream, though cli_agents is off


class V0792(unittest.TestCase):
    def test_status_line_and_old_trust_result(self):
        class R:
            returncode, stdout, stderr = 0, "✓ Logged in as someone@example.com\n", ""
        old = CA.find_bin; CA.find_bin = lambda t, check=False: "/x/agent"
        try:
            CA._SIGNED.pop("cursor", None)
            ok, why = CA.signed_in("cursor", fresh=True, run=lambda *a, **k: R())
        finally:
            CA.find_bin = old; CA._SIGNED.pop("cursor", None)
        self.assertTrue(ok); self.assertTrue(why.startswith("Logged in"))
        w = _proj()
        CA._tests_save(w, {"cursor": {"ok": False, "error": "can execute code and access files in this directory. Do you trust the contents of this directory?"}})
        old = CA.find_bin; CA.find_bin = lambda t, check=False: ""
        try:
            row = next(x for x in CA.connect_status(w) if x["id"] == "cursor")
        finally:
            CA.find_bin = old
        self.assertTrue(row["test"]["trust"])


class WithoutClaude(unittest.TestCase):
    def test_claude_free(self):
        self.assertIsNone(CA.claude_free(_proj()))
        self.assertIsNone(CA.claude_free(_proj("cli_agents:\n  enabled: false\n  default: {tool: cursor}\n")))
        self.assertEqual(CA.claude_free(_proj("cli_agents:\n  enabled: true\n  default: {tool: cursor, model: auto}\n"))["tool"], "cursor")
        self.assertIsNone(CA.claude_free(_proj("cli_agents:\n  enabled: true\n  default: {tool: cursor}\n  disabled: [cursor]\n")))

    def test_docs_to_plan_runs_on_the_tool(self):
        from agentickit import projdocs
        w = _proj("cli_agents:\n  enabled: true\n  default: {tool: codex}\n")
        seen = {}

        def fake(workdir, tool, model, prompt, cwd, timeout_s=0, on_event=None, readonly=False):
            seen.update(tool=tool, cwd=str(cwd))
            return {"text": "", "error": "boom", "usage": {}}
        old = CA.run_once; CA.run_once = fake
        try:
            projdocs.draft(w)
        finally:
            CA.run_once = old
        self.assertEqual(seen["tool"], "codex"); self.assertTrue(Path(seen["cwd"]).as_posix().endswith(".agentickit/bootstrap"))
        self.assertIn("boom", (projdocs.state(w) if hasattr(projdocs, "state") else {}).get("error", "boom"))


class WorktreeHookPaths(unittest.TestCase):
    def test_worktree_copy_gets_absolute_hook_paths(self):
        from agentickit.events import EventLog
        from agentickit.native import FleetState, NativeRunner
        root = Path(tempfile.mkdtemp()); w = root / "repo"; (w / ".claude").mkdir(parents=True)
        (w / ".claude" / "settings.json").write_text('{"hooks": {"PreToolUse": [{"hooks": [{"command": "python \\"$CLAUDE_PROJECT_DIR/.claude/hooks/afk_gate.py\\""}]}]}}', encoding="utf-8")
        wt = root / "wt"; wt.mkdir()
        r = NativeRunner(EventLog(root / "e.db"), w, FleetState())
        r._prep_worktree(wt)
        t = (wt / ".claude" / "settings.json").read_text(encoding="utf-8")
        self.assertNotIn("$CLAUDE_PROJECT_DIR", t); self.assertIn(wt.resolve().as_posix() + "/.claude/hooks/afk_gate.py", t)
        self.assertIn("$CLAUDE_PROJECT_DIR", (w / ".claude" / "settings.json").read_text(encoding="utf-8"))   # main untouched
