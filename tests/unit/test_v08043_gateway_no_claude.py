"""v0.80.43: a project whose models run on a gateway never reaches Anthropic and is never limited by a Claude plan
(seen live: a non-Claude model through an internal gateway paused at the logged-in user's plan limit; telemetry reached Anthropic and
an SSL-inspecting proxy popped a page at every flush; unmapped aliases asked the gateway for Claude ids)."""
from __future__ import annotations

import json
import os
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from _support import KitRepo, tempdir, write

from agentickit import config_file as cf
from agentickit import failures, quota
from agentickit.native import context_guard_for

ROOT = Path(__file__).resolve().parents[2]
GW = """models:
  provider: custom
  base_url: https://gw.internal.example
  auth_token_env: AGENTICKIT_GATEWAY_TOKEN
  map: {sonnet: vendor-big, haiku: vendor-small}
  custom:
    - {id: vendor-big, window: 450000}
    - {id: vendor-small, window: 900000}
"""


def _proj(cfg: str = "") -> Path:
    d = Path(tempfile.mkdtemp())
    write(d / ".agentickit" / "config.yaml", cfg or "git:\n  merge_mode: kit\n")
    return d


class Env(unittest.TestCase):
    def test_gateway_is_quiet_and_every_alias_is_mapped(self):
        d = _proj(GW)
        write(d / ".agentickit" / "secrets.env", "AGENTICKIT_GATEWAY_TOKEN=tok\n")
        e = cf.endpoint_env(d)
        self.assertEqual(e["ANTHROPIC_BASE_URL"], "https://gw.internal.example")
        for k in cf.QUIET_ENV:
            self.assertEqual(e[k], "1", k)
        self.assertEqual(e["ANTHROPIC_DEFAULT_OPUS_MODEL"], "vendor-big")       # unmapped → the sonnet model
        self.assertEqual(e["ANTHROPIC_DEFAULT_FABLE_MODEL"], "vendor-big")
        self.assertEqual(e["ANTHROPIC_DEFAULT_HAIKU_MODEL"], "vendor-small")
        self.assertEqual(e["ANTHROPIC_SMALL_FAST_MODEL"], "vendor-small")
        self.assertEqual(e["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "450000")

    def test_quiet_off(self):
        d = _proj(GW + "  compat: {quiet: off}\n")
        self.assertNotIn("DISABLE_TELEMETRY", cf.endpoint_env(d))

    def test_anthropic_project_unchanged(self):
        d = _proj()
        e = cf.endpoint_env(d)
        self.assertNotIn("DISABLE_TELEMETRY", e)
        self.assertNotIn("ANTHROPIC_SMALL_FAST_MODEL", e)

    def test_windows_cwd_carry_over_off(self):
        d = _proj()
        with mock.patch.object(cf.os, "name", "nt"):
            self.assertEqual(cf.claude_env(d)["CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"], "1")
        d2 = _proj("claude_env:\n  CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR: '0'\n")
        with mock.patch.object(cf.os, "name", "nt"):
            self.assertEqual(cf.claude_env(d2)["CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"], "0")   # yours wins

    def test_side_env_uses_the_gateway(self):
        d = _proj(GW)
        write(d / ".agentickit" / "secrets.env", "AGENTICKIT_GATEWAY_TOKEN=tok\n")
        e = cf.side_env(d, {"PATH": "x", "AGENTICKIT_TASK_ID": "t1", "CLAUDE_CODE_OAUTH_TOKEN": "oauth", "ANTHROPIC_API_KEY": "k"})
        self.assertEqual(e["ANTHROPIC_BASE_URL"], "https://gw.internal.example")
        self.assertEqual(e["ANTHROPIC_AUTH_TOKEN"], "tok")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", e)
        self.assertNotIn("ANTHROPIC_API_KEY", e)
        self.assertNotIn("AGENTICKIT_TASK_ID", e)
        self.assertEqual(e["DISABLE_TELEMETRY"], "1")

    def test_side_calls_use_side_env(self):
        for f in ("skillaudit.py", "shiftreport.py", "cli.py"):
            self.assertIn("side_env(", (ROOT / "src" / "agentickit" / f).read_text(encoding="utf-8"), f)


class Permission(unittest.TestCase):
    def test_gateway_gets_default_mode(self):
        self.assertEqual(cf.permission_flags(_proj(GW)), ["--permission-mode", "default"])
        self.assertIn("--permission-mode", cf.lean_flags(_proj(GW)))

    def test_auto_in_settings_is_replaced(self):
        d = _proj()
        write(d / ".claude" / "settings.local.json", json.dumps({"permissions": {"defaultMode": "auto"}}))
        self.assertEqual(cf.permission_flags(d), ["--permission-mode", "default"])

    def test_nothing_otherwise_and_overrides(self):
        self.assertEqual(cf.permission_flags(_proj()), [])
        self.assertEqual(cf.permission_flags(_proj("claude:\n  permission_mode: acceptEdits\n")), ["--permission-mode", "acceptEdits"])
        self.assertEqual(cf.permission_flags(_proj(GW + "claude:\n  permission_mode: inherit\n")), [])


class Plan(unittest.TestCase):
    def test_plan_applies(self):
        self.assertEqual(cf.plan_applies(_proj())[0], True)
        ok, why = cf.plan_applies(_proj(GW))
        self.assertFalse(ok)
        self.assertIn("gateway", why)
        ok, why = cf.plan_applies(_proj("cli_agents:\n  enabled: true\n  default: {tool: opencode}\n"))
        self.assertFalse(ok)
        self.assertIn("opencode", why)

    def test_no_schedule_hold_on_a_gateway(self):
        snap = {"available": True, "windows": [{"key": "5h", "label": "5 h", "pct": 99, "model": ""}]}
        with mock.patch("agentickit.plan.snapshot", return_value=snap):
            self.assertEqual(quota.hold(_proj(GW), "full"), ("off", ""))
            self.assertNotEqual(quota.hold(_proj("plan:\n  schedule: 'on'\n  full_tier_pct: 80\n"), "full")[1], "")

    def test_daemon_and_runner_respect_it(self):
        d = (ROOT / "src" / "agentickit" / "daemon.py").read_text(encoding="utf-8")
        self.assertIn("_ok_plan, _why_plan = _pa(orch.workdir)", d)
        self.assertGreaterEqual(d.count("plan_applies as _pa"), 3)          # loop, /api/plan, /api/plan/check
        n = (ROOT / "src" / "agentickit" / "native.py").read_text(encoding="utf-8")
        self.assertIn("if _pa(self.workdir)[0]:", n)                        # a gateway's rate_limit_event isn't the plan's


class Limits(unittest.TestCase):
    def test_tool_output_with_429_is_not_a_limit(self):
        stream = "\n".join(json.dumps(o) for o in [
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "retry on HTTP 429 rate limit: ok"}]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "I handled the 429 rate limit case"}]}},
            {"type": "result", "is_error": True, "subtype": "error_during_execution", "result": "boom: segfault"}])
        errs = failures.session_errors(stream)
        self.assertNotIn("429", errs)
        self.assertEqual(failures.classify(1, "", errs)[0], "agent")

    def test_api_429_is_a_limit(self):
        stream = "\n".join(json.dumps(o) for o in [
            {"type": "assistant", "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "API Error: 429 rate limit exceeded"}]}},
            {"type": "result", "is_error": True, "result": "API Error: 429"}])
        self.assertEqual(failures.classify(1, "", failures.session_errors(stream))[0], "limit")

    def test_gateway_limit_hold_clears_itself(self):
        tmp = tempdir()
        try:
            k = KitRepo(Path(tmp.name))
            write(k.repo / ".agentickit" / "config.yaml",
                  (k.repo / ".agentickit" / "config.yaml").read_text(encoding="utf-8") + GW)
            task = types.SimpleNamespace(id="t9", artifacts={})
            before = time.time()
            k.runner._paused_limit(task, k.ticket, "sid", "API Error: 429")
            st = json.loads((k.repo / ".agentickit" / "limit_state.json").read_text(encoding="utf-8"))
            from agentickit.plan import parse_reset_iso
            from datetime import datetime
            at = datetime.fromisoformat(parse_reset_iso(st["reset_at"])).timestamp()
            self.assertTrue(before + 8 * 60 <= at <= before + 12 * 60, st["reset_at"])
            k.close()
        finally:
            tmp.cleanup()


class ContextGuard(unittest.TestCase):
    def test_derived_from_the_window(self):
        d = _proj(GW)
        self.assertEqual(context_guard_for(d, "vendor-big"), 270000)
        self.assertEqual(context_guard_for(d, "vendor-small"), 300000)
        self.assertEqual(context_guard_for(_proj(), "claude-sonnet-5-5"), 80000)
        self.assertEqual(context_guard_for(_proj(GW + "router:\n  context_guard: 120000\n"), "vendor-big"), 120000)


if __name__ == "__main__":
    unittest.main()


PROV = {"list": [{"id": "gw1", "kind": "custom", "model": "some-org/vendor-big", "base_url": "https://gw.internal.example",
                  "window": 450000}],
        "offpc_ok": ["custom"]}


def _prov(extra: dict | None = None, all_roles: bool = False) -> Path:
    from agentickit.providers import ROLE_KEYS
    d = _proj()
    c = dict(PROV, **(extra or {}))
    if all_roles:
        c["roles"] = {r: "gw1" for r in ROLE_KEYS}
    write(d / ".agentickit" / "providers.json", json.dumps(c))
    write(d / ".agentickit" / "secrets.env", "AGENTICKIT_PROVIDER_GW1_KEY=tok\n")
    return d


class Providers(unittest.TestCase):
    def test_main_provider_explicit_and_detected(self):
        from agentickit.providers import main_provider
        self.assertIsNone(main_provider(_prov()))
        self.assertEqual(main_provider(_prov({"main": "gw1"}))["id"], "gw1")
        self.assertEqual(main_provider(_prov(all_roles=True))["id"], "gw1")
        partial = _prov({"roles": {"coder": "gw1"}})
        self.assertIsNone(main_provider(partial))                     # a mixed project still has Claude as main

    def test_every_role_and_side_call_goes_to_the_provider(self):
        from agentickit.providers import pick
        d = _prov({"main": "gw1"})
        for role in ("manager", "planner", "judge", "summaries"):
            self.assertEqual(pick(d, role)[0]["id"], "gw1", role)
        e = cf.side_env(d, {"PATH": "x", "CLAUDE_CODE_OAUTH_TOKEN": "oauth", "ANTHROPIC_BASE_URL": "https://api.anthropic.com"})
        self.assertEqual(e["ANTHROPIC_BASE_URL"], "https://gw.internal.example")
        self.assertEqual(e["ANTHROPIC_MODEL"], "some-org/vendor-big")
        self.assertEqual(e["ANTHROPIC_SMALL_FAST_MODEL"], "some-org/vendor-big")
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", e)
        self.assertEqual(e["DISABLE_TELEMETRY"], "1")
        self.assertEqual(cf.project_claude_env(d)["ANTHROPIC_BASE_URL"], "https://gw.internal.example")

    def test_no_claude_means_plan_and_permission(self):
        d = _prov(all_roles=True)
        self.assertFalse(cf.plan_applies(d)[0])
        self.assertEqual(cf.not_claude(d), "provider:gw1")
        self.assertEqual(cf.permission_flags(d), ["--permission-mode", "default"])
        self.assertTrue(cf.plan_applies(_prov({"roles": {"coder": "gw1"}}))[0])

    def test_never_falls_back_to_claude(self):
        from agentickit import providers as P
        d = _prov({"main": "gw1", "offpc_ok": []})                   # off-PC not acknowledged: the provider can't be used
        with self.assertRaises(P.RouteHold):
            P.pick(d, "coder")
        d2 = _prov({"list": [{"id": "loc", "kind": "ollama", "model": "qwen"}], "main": "loc"})
        with mock.patch.object(P, "reachable", return_value=(False, "not running")):
            with self.assertRaises(P.RouteHold) as cm:
                P.pick(d2, "coder")
            self.assertEqual(cm.exception.kind, "pool")                # tried again by itself
        d3 = _prov({"list": [{"id": "loc", "kind": "ollama", "model": "qwen"}], "roles": {"coder": "loc"}})
        with mock.patch.object(P, "reachable", return_value=(False, "not running")):
            p, note = P.pick(d3, "coder")                              # a mixed project keeps the old fallback, said out loud
            self.assertIsNone(p)
            self.assertIn("main endpoint", note)

    def test_provider_env_is_quiet(self):
        from agentickit.providers import env_for, load
        d = _prov({"main": "gw1"})
        e = env_for(d, load(d)["list"][0])
        for k in cf.QUIET_ENV:
            self.assertEqual(e[k], "1", k)
