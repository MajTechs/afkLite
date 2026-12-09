"""v0.24: custom endpoint (alias map, compat env, custom prices, result cost, probe), settings merge."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentickit import config_file as CF
from agentickit import model_routing as MR
from agentickit.endpoint_probe import probe


def _td():
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def _project(d: str, models_yaml: str, token: str = "") -> Path:
    w = Path(d); (w / ".agentickit").mkdir(parents=True, exist_ok=True)
    (w / ".agentickit" / "config.yaml").write_text(models_yaml, encoding="utf-8")
    if token:
        (w / ".agentickit" / "secrets.env").write_text(f"AGENTICKIT_GATEWAY_TOKEN={token}\n", encoding="utf-8")
    return w


GW = """models:
  provider: litellm
  base_url: http://127.0.0.1:4000
  map: {sonnet: local-coder, opus: big-coder, haiku: local-small}
  custom:
    - {id: local-coder, in: 0.2, out: 0.8, window: 131072, max_output: 8192}
    - {id: local-small, in: 0, out: 0, window: 32768}
"""


class EndpointEnv(unittest.TestCase):
    def test_gateway_maps_aliases_and_sets_compat(self):
        with _td() as d:
            env = CF.endpoint_env(_project(d, GW, "sk-x"))
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4000")
        self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "sk-x")
        self.assertEqual(env["ANTHROPIC_DEFAULT_SONNET_MODEL"], "local-coder")
        self.assertEqual(env["ANTHROPIC_DEFAULT_OPUS_MODEL"], "big-coder")
        self.assertEqual(env["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "local-small")
        self.assertEqual(env["ANTHROPIC_DEFAULT_FABLE_MODEL"], "local-coder")   # v0.80.43 unmapped → the sonnet model, never a Claude id
        self.assertEqual(env["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"], "1")
        self.assertEqual(env["CLAUDE_CODE_ATTRIBUTION_HEADER"], "0")
        self.assertEqual(env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "131072")   # window of the model `sonnet` maps to

    def test_anthropic_default_adds_nothing(self):
        with _td() as d:
            self.assertEqual(CF.endpoint_env(_project(d, "queue: {paused: false}\n")), {})

    def test_compat_can_be_turned_off(self):
        with _td() as d:
            env = CF.endpoint_env(_project(d, GW + "  compat: {disable_experimental_betas: 'false', attribution_header: 'on'}\n"))
        self.assertNotIn("CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS", env)
        self.assertNotIn("CLAUDE_CODE_ATTRIBUTION_HEADER", env)


class CustomPrices(unittest.TestCase):
    def tearDown(self):
        MR.set_pricing_source(None)

    def test_custom_rows_win_by_exact_id_and_local_is_free(self):
        with _td() as d:
            MR.set_pricing_source(_project(d, GW))
            self.assertAlmostEqual(MR.turn_cost("local-coder", inp=1_000_000, out=1_000_000), 1.0)
            self.assertEqual(MR.turn_cost("local-small", inp=5_000_000), 0.0)
            from agentickit.native import _price_for
            self.assertEqual(_price_for("local-coder")[1], 131072)
            # a Claude id still prices from the table
            self.assertEqual(MR.price_row("claude-sonnet-5-5")["in"], 2.0)

    def test_result_cost_recomputes_custom_models_only(self):
        with _td() as d:
            MR.set_pricing_source(_project(d, GW))
            evt = {"total_cost_usd": 0.00575, "modelUsage": {
                "local-coder": {"inputTokens": 1000, "outputTokens": 10, "cacheReadInputTokens": 0,
                                "cacheCreationInputTokens": 0, "costUSD": 0.00575}}}
            self.assertAlmostEqual(MR.result_cost(evt), (1000 * 0.2 + 10 * 0.8) / 1e6)
            evt2 = {"total_cost_usd": 0.5, "modelUsage": {"claude-sonnet-5-5": {"costUSD": 0.5}}}
            self.assertEqual(MR.result_cost(evt2), 0.5)


class TableMerge(unittest.TestCase):
    def test_grid_edit_keeps_every_other_section(self):
        t = json.loads(json.dumps(MR.DEFAULT_TABLE))
        out = MR.merge_table_edit(t, {"roles": {"coder": {"light": "opus", "standard": ""}},
                                      "effort": {"coder": {"light": "high"}},
                                      "manager": {"full": "opus", "light": ""}, "heavy_pool": "fable"})
        self.assertEqual(out["roles"]["coder"]["light"], "opus")
        self.assertNotIn("standard", out["roles"]["coder"])          # "" removes the override
        self.assertEqual(out["effort"]["coder"]["light"], "high")
        self.assertEqual(out["manager"]["full"], "opus")
        self.assertEqual(out["manager"]["light"], "sonnet")           # blank manager cell keeps the old value
        self.assertEqual(out["heavy_pool"], "fable")
        for k in ("pricing", "kinds", "profiles", "heavy_switch", "researcher_fallback"):
            self.assertEqual(out[k], MR.DEFAULT_TABLE[k])
        self.assertEqual(out["v"], MR.TABLE_VERSION)


# ---- a tiny Anthropic-format server for the probe ----
class _Anth(BaseHTTPRequestHandler):
    mode = "good"
    seen = set()

    def log_message(self, *a):
        pass

    def _j(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            return self._j(200, {"data": [{"id": "m1"}]})
        self._j(404, {"error": {"message": "nf"}})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.mode == "openai":
            if self.path.startswith("/v1/chat/completions"):
                return self._j(200, {"choices": [{"message": {"content": "OK"}}]})
            return self._j(404, {"error": {"message": "not found"}})
        if self.path.startswith("/v1/messages/count_tokens"):
            return self._j(200, {"input_tokens": 3})
        key = json.dumps(req.get("system") or "")
        cr = 1500 if (key in self.seen and len(key) > 2000) else 0
        self.seen.add(key)
        usage = {"input_tokens": 10, "output_tokens": 2, "cache_read_input_tokens": cr}
        if req.get("tools") and self.mode == "good":
            content = [{"type": "tool_use", "id": "t1", "name": req["tools"][0]["name"], "input": {"city": "Dubai"}}]
        else:
            content = [{"type": "text", "text": "OK"}]
        if not req.get("stream"):
            return self._j(200, {"type": "message", "role": "assistant", "content": content, "usage": usage})
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for ev in ("message_start", "content_block_start", "content_block_delta", "content_block_stop", "message_delta", "message_stop"):
            self.wfile.write(f"event: {ev}\ndata: {{}}\n\n".encode()); self.wfile.flush()


class Probe(unittest.TestCase):
    def _serve(self, mode):
        H = type("H", (_Anth,), {"mode": mode, "seen": set()})
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_good_gateway_is_ready(self):
        r = probe(self._serve("good"), "tok", "m1")
        st = {c["id"]: c["status"] for c in r["checks"]}
        self.assertTrue(r["ok"], r)
        for k in ("models", "messages", "usage", "tools", "stream", "cache", "count"):
            self.assertEqual(st[k], "ok", (k, r["checks"]))

    def test_no_tool_calls_fails(self):
        r = probe(self._serve("notools"), "tok", "m1", cache_check=False)
        st = {c["id"]: c["status"] for c in r["checks"]}
        self.assertEqual(st["tools"], "fail")
        self.assertFalse(r["ok"])

    def test_openai_only_server_says_put_litellm_in_front(self):
        r = probe(self._serve("openai"), "tok", "m1")
        st = {c["id"]: c for c in r["checks"]}
        self.assertEqual(st["messages"]["status"], "fail")
        self.assertIn("LiteLLM", st["openai"]["fix"])

    def test_nothing_listening(self):
        r = probe("http://127.0.0.1:9", "tok", "m1")
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()


from agentickit import skills as SK


class Skills(unittest.TestCase):
    def test_detect_stacks_and_commands(self):
        with _td() as d:
            w = Path(d)
            (w / "package.json").write_text(json.dumps({"scripts": {"build": "vite build", "test": "vitest", "lint": "eslint ."},
                                                         "dependencies": {"react": "19", "next": "15"}}), encoding="utf-8")
            (w / "pnpm-lock.yaml").write_text("", encoding="utf-8")
            st = SK.detect_stack(w)
            self.assertTrue({"react", "web", "node"} <= set(st["stacks"]))
            self.assertEqual((st["build"], st["test"], st["gate"]), ("pnpm build", "pnpm test", "pnpm lint"))
        with _td() as d:
            w = Path(d); (w / "pubspec.yaml").write_text("name: app\ndependencies:\n  flutter:\n    sdk: flutter\n", encoding="utf-8")
            st = SK.detect_stack(w)
            self.assertTrue({"flutter", "dart"} <= set(st["stacks"]))
            self.assertEqual(st["test"], "flutter test")
        with _td() as d:
            w = Path(d); (w / "pyproject.toml").write_text("[project]\ndependencies=['mcp','pytest']\n[build-system]\n", encoding="utf-8")
            st = SK.detect_stack(w)
            self.assertIn("mcp", st["stacks"]); self.assertEqual(st["test"], "python -m pytest -q")

    def test_select_by_stack(self):
        cat = SK.load_catalog()
        names = lambda st: {e["name"] for e in SK.select(cat, {"stacks": st})}
        py = names(["python"])
        self.assertIn("build-test", py); self.assertIn("verification-before-completion", py)
        self.assertNotIn("react-best-practices", py); self.assertNotIn("flutter-add-widget-test", py)
        self.assertIn("react-best-practices", names(["react", "web"]))
        self.assertIn("flutter-add-widget-test", names(["flutter", "dart"]))
        self.assertIn("dart-add-unit-test", names(["dart"]))
        self.assertNotIn("mcp-builder", names(["web"]))
        self.assertIn("mcp-builder", {e["name"] for e in SK.select(cat, {"stacks": []}, extra=["mcp-builder"])})

    def test_sync_fills_commands_keeps_edits_and_is_idempotent(self):
        with _td() as d:
            w = Path(d); (w / ".agentickit").mkdir()
            (w / "go.mod").write_text("module x\n", encoding="utf-8")
            r = SK.sync(w)
            bt = (w / ".claude" / "skills" / "build-test" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("go test ./...", bt); self.assertNotIn("{{", bt)
            self.assertTrue(all(row["action"] == "add" for row in r["rows"]))
            self.assertFalse((w / ".claude" / "skills" / "react-best-practices").exists())
            again = SK.sync(w)
            self.assertTrue(all(row["action"] == "current" for row in again["rows"]))
            p = w / ".claude" / "skills" / "build-test" / "SKILL.md"
            p.write_text(bt + "\nmy note\n", encoding="utf-8")
            (w / "Makefile").write_text("lint:\n\techo\n", encoding="utf-8")     # changes nothing for go (gate set)
            (w / "go.mod").write_text("module y\n", encoding="utf-8")
            SK.sync(w)
            self.assertIn("my note", p.read_text(encoding="utf-8"))
            self.assertEqual(SK.installed(w)[0]["source"] in ("agentickit", "superpowers"), True)

    def test_edited_file_gets_sidecar_when_template_changes(self):
        with _td() as d:
            w = Path(d) / "p"; t = Path(d) / "tpl"
            (t / "skills" / "x").mkdir(parents=True); (t / "skills_vendor").mkdir()
            (t / "skills_vendor" / "catalog.json").write_text(json.dumps({"sources": {}, "skills": [
                {"name": "x", "source": "agentickit", "path": "skills/x", "when": {"always": True}}]}), encoding="utf-8")
            (t / "skills" / "x" / "SKILL.md").write_text("v1", encoding="utf-8")
            SK.sync(w, templates=t)
            (w / ".claude" / "skills" / "x" / "SKILL.md").write_text("mine", encoding="utf-8")
            (t / "skills" / "x" / "SKILL.md").write_text("v2", encoding="utf-8")
            r = SK.sync(w, templates=t)
            self.assertEqual(r["rows"][0]["action"], "customized")
            self.assertEqual((w / ".claude" / "skills" / "x" / "SKILL.md").read_text(encoding="utf-8"), "mine")
            self.assertEqual((w / ".claude" / "skills" / "x" / "SKILL.md.agentickit-new").read_text(encoding="utf-8"), "v2")

    def test_check_and_apply_update_with_fake_github(self):
        with _td() as d:
            w = Path(d); (w / ".agentickit").mkdir()
            SK.sync(w)
            ref = SK.load_catalog()["sources"]["superpowers"]["ref"]
            new_body = "---\nname: writing-plans\ndescription: new\n---\nNEW BODY\n"
            fake = {"json": lambda url: [{"sha": "f" * 40, "commit": {"committer": {"date": "2026-11-01T00:00:00Z"}}}] if "writing-plans" in url else [{"sha": ref}],
                    "raw": lambda repo, r, path: new_body if r == "f" * 40 else "old body\n"}
            res = SK.check_updates(w, fetch=fake)
            names = [u["name"] for u in res["updates"]]
            self.assertEqual(names, ["writing-plans"])
            self.assertIn("+NEW BODY", res["updates"][0]["diff"])
            out = SK.apply_update(w, "writing-plans", "f" * 40, fetch=fake)
            self.assertTrue(out["ok"])
            self.assertIn("NEW BODY", (w / ".claude" / "skills" / "writing-plans" / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual([e for e in SK.installed(w) if e["name"] == "writing-plans"][0]["ref"], "f" * 40)


from agentickit import diagnosis as DG
from agentickit.events import EventLog
from agentickit.models import Event, EventType


class Diagnosis(unittest.TestCase):
    def test_should_diagnose(self):
        self.assertEqual(DG.should_diagnose("handoff", 0.1, None, {}), "handoff")
        self.assertEqual(DG.should_diagnose("complete", 0.2, 1.0, {}), "")
        self.assertIn("p90", DG.should_diagnose("complete", 3.0, 2.0, {}))
        self.assertEqual(DG.should_diagnose("complete", 0.4, 0.3, {"min_cost_usd": 0.5}), "")
        self.assertEqual(DG.should_diagnose("failed", 1, None, {"enabled": False}), "")

    def test_case_file_and_report(self):
        with _td() as d:
            w = Path(d); log = EventLog(w / "e.db")
            try:
                tid = "t1"
                for i in range(3):
                    log.append(Event(task_id=tid, agent="coder", type=EventType.tool_called, data={"tool": "Read", "input": {"file_path": "src/app.py"}}))
                log.append(Event(task_id=tid, agent="coder", type=EventType.agent_tool_failed, data={"tool": "Bash", "detail": "pytest: 3 failed"}))
                log.append(Event(task_id=tid, agent="coder", type=EventType.guard_blocked, data={"tool": "WebFetch", "reason": "no web"}))
                log.append(Event(task_id=tid, type=EventType.run_result, data={"outcome": "handoff", "reason": "tests red"}))
                case = DG.build_case(log, tid, "E1-T1", [{"id": "a1", "text": "returns 200", "passes": False}])
                self.assertIn("3× coder Read src/app.py", case)
                self.assertIn("FAILED Bash", case); self.assertIn("GUARD BLOCKED WebFetch", case)
                self.assertIn("Outcome: handoff", case); self.assertIn("a1: returns 200", case)
                seen = {}
                def fake(prompt, model, effort, timeout):
                    seen.update(model=model, effort=effort)
                    return "## Stumbles\nx\n## Next run\n- read src/app.py once\n- run pytest -k health\nROOT: tests were red from the start"
                r = DG.run(w, log, tid, "E1-T1", "handoff", {"model": "sonnet"}, None, call=fake)
                self.assertEqual(seen, {"model": "sonnet", "effort": "medium"})
                self.assertEqual(r["root"], "tests were red from the start")
                self.assertTrue((w / r["path"]).exists())
                DG.append_to_brief(w, ".brain/briefs", "E1-T1", r)
                DG.append_to_brief(w, ".brain/briefs", "E1-T1", r)        # replaces, doesn't stack
                b = (w / ".brain/briefs/E1-T1.md").read_text(encoding="utf-8")
                self.assertEqual(b.count("## Diagnosis of the previous run"), 1)
                self.assertIn("run pytest -k health", b)
            finally:
                log.close()


from agentickit import failsafe as FS
from agentickit.salvage import salvage as SALV
from _support import init_repo, git


FB = GW + """fallback:
  enabled: true
  base_url: http://127.0.0.1:4100
  map: {sonnet: fb-coder, haiku: fb-small}
  near_limit_pct: 90
  errors: 2
  back_after_min: 30
"""


class FailSafe(unittest.TestCase):
    def test_off_unless_configured(self):
        with _td() as d:
            w = _project(d, GW)
            self.assertFalse(FS.activate(w, "limit", "x"))
            env, which = FS.run_env(w)
            self.assertEqual(which, "primary")

    def test_errors_then_back_after_cooldown(self):
        with _td() as d:
            w = _project(d, FB)
            (w / ".agentickit" / "secrets.env").write_text("AGENTICKIT_FALLBACK_TOKEN=fb-tok\n", encoding="utf-8")
            self.assertFalse(FS.note_error(w, "529 overloaded"))
            self.assertTrue(FS.note_error(w, "529 overloaded"))
            env, which = FS.run_env(w)
            self.assertEqual(which, "fallback")
            self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4100")
            self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "fb-tok")
            self.assertEqual(env["ANTHROPIC_DEFAULT_SONNET_MODEL"], "fb-coder")
            st = FS.state(w); st["until"] = 1; (w / FS.STATE).write_text(json.dumps(st))
            FS.tick(w, None)
            self.assertFalse(FS.state(w)["active"])
            self.assertEqual(FS.run_env(w)[1], "primary")

    def test_near_limit_and_switch_back_when_usage_drops(self):
        with _td() as d:
            w = _project(d, FB)
            FS.tick(w, [{"key": "5h", "pct": 85}])
            self.assertFalse(FS.state(w)["active"])
            FS.tick(w, [{"key": "5h", "pct": 91}])
            self.assertEqual(FS.state(w)["reason"], "near_limit")
            FS.tick(w, [{"key": "5h", "pct": 84}])
            self.assertTrue(FS.state(w)["active"])          # hysteresis: needs < 80
            FS.tick(w, [{"key": "5h", "pct": 10}])
            self.assertFalse(FS.state(w)["active"])

    def test_ok_run_resets_error_count(self):
        with _td() as d:
            w = _project(d, FB)
            FS.note_error(w, "x"); FS.note_ok(w)
            self.assertFalse(FS.note_error(w, "x"))
            self.assertFalse(FS.state(w)["active"])

    def test_strip_primary_aliases(self):
        env = {"ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-x", "PATH": "p"}
        FS.strip_primary(env, {"ANTHROPIC_DEFAULT_SONNET_MODEL": "fb"})
        self.assertNotIn("ANTHROPIC_DEFAULT_OPUS_MODEL", env)


class Salvage(unittest.TestCase):
    def test_uncommitted_work_saved_and_worktree_untouched(self):
        with _td() as d:
            w = Path(d); init_repo(w)
            (w / "README.md").write_text("changed\n", encoding="utf-8")
            (w / "new.txt").write_text("brand new\n", encoding="utf-8")
            rel = SALV(w, w, "E1-T1", "kill switch")
            self.assertTrue(rel.startswith(".agentickit/salvage/E1-T1-"))
            body = (w / rel).read_text(encoding="utf-8")
            self.assertIn("brand new", body)
            self.assertEqual((w / "new.txt").read_text(encoding="utf-8"), "brand new\n")   # untouched
            self.assertIn("Salvaged work", (w / ".brain/briefs/E1-T1.md").read_text(encoding="utf-8"))

    def test_clean_worktree_saves_nothing(self):
        with _td() as d:
            w = Path(d); init_repo(w)
            self.assertEqual(SALV(w, w, "E1-T1", "x"), "")


from agentickit import status as STS
from agentickit.needs_human import NeedsHuman


class DerivedStatus(unittest.TestCase):
    def test_precedence(self):
        import time as _t
        now = _t.time()
        base = {"task_id": "t1", "current_ticket": "E1-T1", "last_event": now, "current_agent": "coder"}
        self.assertEqual(STS.derive(base, [], now)["key"], "working")
        self.assertEqual(STS.derive({**base, "last_event": now - 400}, [], now)["key"], "quiet")
        self.assertEqual(STS.derive({**base, "last_event": now - 1000}, [], now)["key"], "no_signal")
        self.assertEqual(STS.derive({**base, "current_agent": "reviewer"}, [], now)["key"], "reviewing")
        self.assertEqual(STS.derive({**base, "checks": {"state": "running", "items": [{"name": "tests", "state": "running"}]}}, [], now)["key"], "checks")
        card = [{"id": "c1", "ticket": "E1-T1", "question": "which db?"}]
        self.assertEqual(STS.derive({**base, "current_agent": "reviewer"}, card, now)["key"], "needs_you")
        self.assertEqual(STS.derive({**base, "blocked": {"card": "p1"}}, card, now)["key"], "blocked")


class AutoResolve(unittest.TestCase):
    def test_cards_clear_when_the_condition_clears(self):
        with _td() as d:
            w = Path(d); (w / ".agentickit").mkdir()
            (w / ".brain" / "runs").mkdir(parents=True)
            (w / ".brain" / "runs" / "E1-T1.md").write_text("NEEDS HUMAN: [DECISION] which db? | OPTIONS: pg | sqlite\n", encoding="utf-8")
            status = {"E1-T1": "in_progress"}
            log = EventLog(w / "e.db")
            try:
                nh = NeedsHuman(log, w, live_fn=lambda t: False, ticket_status_fn=lambda t: status.get(t, ""))
                self.assertEqual(len(nh.scan()), 1)
                status["E1-T1"] = "done"
                self.assertEqual(nh.scan(), [])
                allc = nh.scan(include_all=True)
                self.assertEqual(allc[0]["resolved"], "the ticket is done")
            finally:
                log.close()


from agentickit.slices import failure_signature, SliceState


class FailureSignature(unittest.TestCase):
    def test_same_failure_same_signature(self):
        a = failure_signature("pre-merge checks red: tests (3 failed in 12.4s) at /tmp/x123/a.py:45 commit 1a2b3c4d")
        b = failure_signature("pre-merge checks red: tests (5 failed in 9.0s) at /tmp/y999/a.py:46 commit 9f8e7d6c")
        c = failure_signature("pre-merge checks red: lint (1 failed)")
        self.assertEqual(a, b); self.assertNotEqual(a, c)

    def test_counts_and_reset(self):
        with _td() as d:
            st = SliceState(Path(d), "E1-T1", ".agentickit/slice_state")
            self.assertEqual(st.note_failure("x 1")[1], 1)
            self.assertEqual(st.note_failure("x 2")[1], 2)
            st.reset()
            self.assertEqual(st.note_failure("x 3")[1], 1)


class DoneGateFailOpen(unittest.TestCase):
    def test_first_stop_is_actually_checked(self):
        """Regression (v0.25): runs start with done_gate=None and the gate crashed into fail-open."""
        from agentickit.donegate import DoneGate
        from agentickit.native import FleetState
        with _td() as d:
            w = Path(d); log = EventLog(w / "e.db")
            try:
                fl = FleetState(); fl.start("t1", "-", str(w))
                self.assertIsNone(fl.runs["t1"]["done_gate"])
                r = DoneGate(w, log, fl).decide({"task_id": "t1", "hook_event_name": "Stop", "last_assistant_message": "done, no block"})
                self.assertEqual(r["decision"], "block", r)
                self.assertFalse(r.get("error"))
            finally:
                log.close()
