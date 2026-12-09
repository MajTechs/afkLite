"""v0.75 the kit assistant: the kit's actions as tools, reads straight away, every change a proposal you confirm,
merges and security cards never answered by it, cheap and capped."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentickit import assistant as A
from agentickit import mcp_server as M
from _support import pages   # v0.84.1 the share build has no reactor.html


def _w(cfg=""):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    return w


class FakeApi:
    def __init__(self, routes=None):
        self.calls, self.routes = [], routes or {}

    def __call__(self, method, path, json=None, params=None):
        self.calls.append((method, path, json))
        return self.routes.get((method, path), {"ok": True})


def _call(tools, name, args, api):
    ctx = M.Ctx(api=api)
    return M.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}, ctx, "t", tools)


class Tools(unittest.TestCase):
    def test_no_merges_no_model_calls(self):
        t = A.tools()
        self.assertNotIn("decide_merge", t); self.assertNotIn("ask_model", t)
        for n in ("create_ticket", "edit_ticket", "answer_question", "pause_queue", "change_setting", "start_ticket"):
            self.assertIn("write", t[n][3], n)
        for n in ("status", "list_backlog", "latest_report", "list_questions", "find_setting"):
            self.assertIn("read", t[n][3], n)

    def test_propose_mode_changes_nothing(self):
        w = _w()
        api = FakeApi()
        r = _call(A.mcp_tools(w, "k1", "propose"), "create_ticket", {"title": "Fix login redirect", "detail": ["• works"]}, api)
        body = json.loads(r["result"]["content"][0]["text"])
        self.assertIn("proposed", body)
        self.assertEqual(api.calls, [])                     # the kit's API was never called
        p = A.proposals(w, "k1")[0]
        self.assertEqual((p["tool"], p["state"], p["summary"]), ("create_ticket", "open", "Add ticket “Fix login redirect”"))

    def test_reads_run_in_propose_mode(self):
        api = FakeApi({("GET", "/api/ping"): {"repo": "x"}, ("GET", "/api/fleet"): [], ("GET", "/api/gates/active"): [],
                       ("GET", "/api/needs-human"): []})
        r = _call(A.mcp_tools(_w(), "k1", "propose"), "status", {}, api)
        self.assertFalse(r["result"]["isError"])
        self.assertTrue(api.calls)

    def test_settle(self):
        w = _w()
        pid = A.propose(w, "k2", "pause_queue", {})["proposed"]
        self.assertEqual(A.settle(w, pid, "done", "{}")["state"], "done")
        self.assertEqual(A.proposals(w, "k2", "open"), [])


class Protected(unittest.TestCase):
    def test_security_and_kit_cards_are_yours(self):
        for c in ({"id": "data-1"}, {"id": "kit-abc"}, {"id": "x", "source": "permission"}, {"id": "y", "kind": "security"},
                  {"id": "autobug-e2e-1"}):
            self.assertTrue(A.protected(c), c)
        self.assertFalse(A.protected({"id": "q-123", "source": "ledger", "kind": "decision"}))

    def test_answer_refuses_protected(self):
        api = FakeApi({("GET", "/api/needs-human"): [{"id": "data-9", "question": "may it read prod?"},
                                                    {"id": "q1", "question": "which tsconfig?", "source": "ledger"}]})
        t = A.tools()
        r = _call(t, "answer_question", {"id": "data-9", "answer": "yes"}, api)
        self.assertTrue(r["result"]["isError"])
        self.assertIn("on its card", r["result"]["content"][0]["text"])
        r = _call(t, "answer_question", {"id": "q1", "answer": "the root one"}, api)
        self.assertFalse(r["result"]["isError"])
        self.assertIn(("POST", "/api/needs-human/q1/answer", {"answer": "the root one"}), api.calls)

    def test_change_setting_needs_a_real_setting(self):
        api = FakeApi()
        r = _call(A.tools(), "change_setting", {"path": "nope.nothing", "value": 1}, api)
        self.assertTrue(r["result"]["isError"])
        r = _call(A.tools(), "change_setting", {"path": "assistant.model", "value": "sonnet"}, api)
        self.assertFalse(r["result"]["isError"])


class Ask(unittest.TestCase):
    def test_command_is_restricted_and_cheap(self):
        w = _w()
        cmd = A.command(w, "http://127.0.0.1:7777", "haiku", "k1", "hi")
        self.assertIn("--strict-mcp-config", cmd); self.assertEqual(cmd[cmd.index("--model") + 1], "haiku")
        self.assertEqual(cmd[cmd.index("--max-turns") + 1], str(A.MAX_TURNS))
        for t in ("Bash", "Edit", "Write", "WebFetch"):
            self.assertIn(t, cmd)
        cfg = json.loads(Path(cmd[cmd.index("--mcp-config") + 1]).read_text())
        self.assertIn("propose", cfg["mcpServers"]["agentickit"]["args"])
        icmd = A.command(w, "http://127.0.0.1:7777", "haiku", "", "", interactive=True)
        self.assertNotIn("-p", icmd)
        allowed = icmd[icmd.index("--allowedTools") + 1]
        self.assertIn("mcp__agentickit__status", allowed); self.assertNotIn("create_ticket", allowed)   # Claude Code asks first

    def test_ask_records_and_returns_proposals(self):
        w = _w()

        async def runner(cmd):
            A.propose(w, cmd[cmd.index("--mcp-config") + 1].split("mcp-")[-1][:-5], "pause_queue", {})
            return json.dumps({"result": "I can pause it — confirm below.", "total_cost_usd": 0.002, "session_id": "s1"})
        r = asyncio.run(A.ask(w, "pause everything", "k5", "http://x", runner=runner))
        self.assertEqual(r["a"], "I can pause it — confirm below.")
        self.assertEqual([p["tool"] for p in r["proposals"]], ["pause_queue"])
        self.assertAlmostEqual(A.spent_today(w), 0.002)

    def test_daily_cap(self):
        w = _w("assistant:\n  daily_usd: 0.001\n")

        async def runner(cmd):
            return json.dumps({"result": "ok", "total_cost_usd": 0.01})
        asyncio.run(A.ask(w, "one", None, "http://x", runner=runner))
        r = asyncio.run(A.ask(w, "two", None, "http://x", runner=runner))
        self.assertIn("cap", r["error"])

    def test_settings(self):
        self.assertEqual(A.settings(_w()), {"model": "haiku", "daily_usd": 1.0})
        self.assertEqual(A.settings(_w("assistant:\n  model: opus\n"))["model"], "haiku")


class SafeReplies(unittest.TestCase):
    def test_half_an_emoji_does_not_500(self):
        from agentickit.daemon import SafeJSON
        self.assertEqual(SafeJSON({"a": "x\ud83d y"}).body, '{"a":"x? y"}'.encode())


class OddKeys(unittest.TestCase):
    def test_tuple_keys_never_break_the_fleet(self):
        from agentickit.daemon import json_safe, SafeJSON
        w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir()
        out = json_safe([{"task_id": "t", "agents": {"coder": {"x": {("a", 1): 2}}}}], w, "fleet")
        self.assertEqual(out[0]["agents"]["coder"]["x"], {"a|1": 2})
        SafeJSON(out)
        self.assertIn("fleet[].agents.coder.x.<tuple key>", (w / ".agentickit" / "errors.log").read_text())


class LeanReadsOffTheRun(unittest.TestCase):
    def test_tracker_not_in_run_data(self):
        src = (Path(__file__).resolve().parents[2] / "src/agentickit/plugins/lean_context/__init__.py").read_text(encoding="utf-8")
        self.assertNotIn('run.setdefault("lean_reads"', src)
        self.assertIn("_READS", src)


class AfkBot(unittest.TestCase):
    def test_floating_bot_on_every_page(self):
        from agentickit import daemon
        d = Path(daemon.__file__).parent / "dashboard"
        js = (d / "afk-bot.js").read_text(encoding="utf-8")
        for x in ("pointermove", "afk-bin", "drop to hide AFK", "window.afkBot", "/api/assistant/proposals", "blink"):
            self.assertIn(x, js)
        self.assertGreaterEqual(js.count('    "'), 8)                               # the greetings
        for page in pages("index.html", "brain.html", "reactor.html"):
            self.assertIn("/static/afk-bot.js", (d / page).read_text(encoding="utf-8"), page)
        html = (d / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="afk-show"', html); self.assertIn("function openAfk", html)
        self.assertNotIn('id="afk-top"', html)                                    # not in the top bar any more
        self.assertNotIn("const AFK =", html)


class Wiring(unittest.TestCase):
    def test_routes_cli_ui_feature(self):
        import inspect
        from agentickit import daemon, cli, features
        src = inspect.getsource(daemon)
        for r in ('"/api/assistant"', '"/api/assistant/proposals/{pid}"', '"/api/mcp/assistant"'):
            self.assertIn(r, src)
        self.assertIn("chat_cmd", inspect.getsource(cli))
        self.assertEqual(features.BY_ID["assistant"].tier, "core")
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        for x in ('data-m="kit"', "chProp", "chSettle", "/api/assistant"):
            self.assertIn(x, html)


if __name__ == "__main__":
    unittest.main()


class V0762Board(unittest.TestCase):
    def test_eyes_rest_and_handoff_lane(self):
        from agentickit import daemon
        d = Path(daemon.__file__).parent / "dashboard"
        js = (d / "afk-bot.js").read_text(encoding="utf-8")
        self.assertIn("IDLE_MS = 3000", js)
        self.assertIn("function rest()", js)
        html = (d / "index.html").read_text(encoding="utf-8")
        self.assertIn("handoff: ['handoff', 'var(--d1-op)'], gate: ['blocked / needs you', 'var(--c-yellow)']", html)
        self.assertNotIn("needs you · gate", html)
        self.assertIn("#board #kanban { display: grid; grid-template-columns: repeat(5", html)

    def test_recycled_lanes_and_search(self):
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function kvLane(col, rows, card)", html)
        self.assertIn('id="bl-q"', html)
        self.assertNotIn("dep && k !== 'done'", html)   # deps line on done cards too
        self.assertIn("[t.id, t.title, t.module].some(", html)


class V0764Edit(unittest.TestCase):
    def _bl(self, text):
        import tempfile
        from agentickit.backlog import load_backlog
        p = Path(tempfile.mkdtemp()) / "BACKLOG.md"; p.write_text(text, encoding="utf-8")
        return p, load_backlog(p)

    def test_full_edit_moves_epic_keeps_id(self):
        from agentickit.backlog import load_backlog
        p, bl = self._bl("## E1 — one\n- E1-T1 | todo | P1 | First | deps: -\n  module: api\n  why: x\n\n## ADHOC — Dashboard tasks\n- ADHOC-T1 | handoff | P1 | Other | deps: -\n")
        self.assertEqual(bl.edit_full("E1-T1", "First!", "why: y", {"module": "ui", "tier": "auto", "kind": "bug"}, pri="P0", deps=["ADHOC-T1"], epic="ADHOC"), "")
        bl.save(); t = load_backlog(p).get("E1-T1")
        self.assertEqual((t.epic, t.module, t.kind, t.pri, t.deps, t.title), ("ADHOC", "ui", "bug", "P0", ["ADHOC-T1"], "First!"))
        self.assertNotIn("tier:", p.read_text())

    def test_loop_refused(self):
        p, bl = self._bl("## E1 — one\n- E1-T1 | todo | P1 | A | deps: -\n- E1-T2 | todo | P1 | B | deps: E1-T1\n")
        self.assertIn("loop", bl.edit_full("E1-T1", "A", "", {}, deps=["E1-T2"]))
        self.assertIn("unknown", bl.edit_full("E1-T1", "A", "", {}, deps=["NOPE-1"]))

    def test_board_blocks_and_epics_by_section(self):
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("t.parent || t.epic ||", html)
        self.assertIn("`blocks ${bl.slice(0, 2)", html)
        self.assertIn("async function openEditTicket(id)", html)
        self.assertIn("t.status === 'handoff') && !live", html)


class V0765CoreSpeed(unittest.TestCase):
    def test_speed_scales_with_runs_and_activity(self):
        from agentickit import daemon
        d = Path(daemon.__file__).parent / "dashboard"
        js = (d / "core.js").read_text(encoding="utf-8")
        self.assertIn("static speed(runs, eps) { if (!runs) return 0.35;", js)
        self.assertIn("return 1 + 4 * (n / 5) * act;", js)
        self.assertIn("this.spd + (tgt - this.spd)", js)
        self.assertIn("eps: h.reduce(", (d / "index.html").read_text(encoding="utf-8"))


class V0766PlanModels(unittest.TestCase):
    def test_plan_poll_and_check_now(self):
        from agentickit import plan as P
        self.assertEqual((P.POLL_S, P.MANUAL_GAP_S), (600, 60))
        import inspect
        self.assertIn("force", inspect.signature(P.refresh).parameters)
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("async function planCheck()", html)
        self.assertIn("Anthropic is limiting usage checks", html)

    def test_mapped_model_gets_its_own_row(self):
        import tempfile
        from types import SimpleNamespace as N
        from agentickit import brainlive
        wd = Path(tempfile.mkdtemp()); (wd / ".agentickit").mkdir()
        (wd / ".agentickit" / "config.yaml").write_text("models:\n  base_url: http://x\n  map:\n    sonnet: qwen3-coder\n", encoding="utf-8")
        class L:
            def events_of_type_since(self, t, s, limit=0):
                return [N(data={"model": "qwen3-coder", "in": 1000, "out": 100})]
        rows = {r["model"]: r for r in brainlive.models_usage(wd, L(), None)}
        self.assertIn("qwen3-coder", rows)
        self.assertEqual(rows["qwen3-coder"]["as"], ["sonnet"])
        self.assertIn("manager", rows["qwen3-coder"]["roles"])
        self.assertNotIn("sonnet", [r["family"] for r in rows.values()])

    def test_context_bar_clamped(self):
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("width:${(Math.min(1, f) * 100).toFixed(1)}%", html)
        self.assertIn("b.style.width = (Math.min(1, f) * 100)", html)


class V0768Focus(unittest.TestCase):
    def test_focus_view(self):
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-v="focus"', html)
        self.assertIn("function d1Focus()", html)
        self.assertIn('id="fstrip"', html); self.assertIn('id="fside"', html)
        self.assertIn("body.focusview #d1main", html)
        self.assertIn("['calm', 'focus'].includes(localStorage.getItem('af-view'))", html)

    def test_focus_side_lists_and_log(self):
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function focusList(k)", html); self.assertIn("function d1FocusLog()", html)
        self.assertIn('id="fsd-log"', html)
        self.assertNotIn("body.focusview #d1foot > #ticker", html)   # same footer as the other views

    def test_needs_lane_opens_needs_you(self):
        from agentickit import daemon
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("if (c.need) openDock('needs');", html)
        self.assertIn("need: k === 'gate' && (gates.has(t.id) || asks.has(t.id))", html)


class V07611Idle(unittest.TestCase):
    def test_idle_life(self):
        from agentickit import daemon
        js = (Path(daemon.__file__).parent / "dashboard" / "afk-bot.js").read_text(encoding="utf-8")
        for n in ("look", "yawn", "wiggle", "hop", "whistle", "tilt"):
            self.assertIn(f"#afk-bot.i-{n}", js)
        self.assertIn("SLEEP_MS = 45000", js)
        self.assertIn("function wakeUp()", js)
        self.assertIn("!still() && !drag && !bot.classList.contains('busy')", js)
