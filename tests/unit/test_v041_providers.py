"""v0.41: a provider per role, on-limit switching and back, daily caps, off-PC acknowledgement, LiteLLM consent."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from agentickit import providers as pv
from agentickit.events import EventLog
from agentickit.models import Event, EventType


def _w():
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    return w


BASE = {"list": [{"id": "local", "kind": "ollama", "model": "qwen3-coder:30b"},
                 {"id": "or", "kind": "openrouter", "model": "openai/gpt-5", "daily_usd": 1.0, "price_in": 1.25, "price_out": 10},
                 {"id": "gpt", "kind": "openai", "model": "gpt-5", "price_in": 1.25, "price_out": 10}],
        "roles": {"reviewer": "local"}, "on_limit": {"enabled": True, "roles": {"coder": "or", "*": "local"}},
        "offpc_ok": ["openrouter"]}


class Config(unittest.TestCase):
    def test_validate(self):
        w = _w()
        bad = dict(BASE, roles={"coder": "nope", "wizard": "local"})
        errs = pv.save(w, bad)
        self.assertTrue(any("no provider 'nope'" in e for e in errs)); self.assertTrue(any("unknown role" in e for e in errs))
        errs = pv.save(w, dict(BASE, offpc_ok=[]))
        self.assertTrue(any("leaves this PC" in e for e in errs))
        self.assertEqual(pv.save(w, BASE), [])
        self.assertEqual(pv.load(w)["roles"], {"reviewer": "local"})
        self.assertIn("model_name: gpt", (w / ".agentickit" / "litellm.yaml").read_text())
        self.assertIn(f"os.environ/{pv.key_env('gpt')}", (w / ".agentickit" / "litellm.yaml").read_text())

    def test_roles_env_and_mixed(self):
        w = _w(); pv.save(w, BASE)
        self.assertEqual(pv.for_role(w, "lang-python")["id"], "local")     # lenses are reviewers
        self.assertIsNone(pv.for_role(w, "coder"))
        self.assertTrue(pv.mixed(w))
        e = pv.env_for(w, pv.by_id(w, "local"))
        self.assertEqual(e["ANTHROPIC_BASE_URL"], "http://127.0.0.1:11434"); self.assertEqual(e["ANTHROPIC_AUTH_TOKEN"], "ollama")
        self.assertEqual(e["ANTHROPIC_DEFAULT_SONNET_MODEL"], "qwen3-coder:30b"); self.assertEqual(e["ANTHROPIC_API_KEY"], "")
        merged = pv.apply({"CLAUDE_CODE_OAUTH_TOKEN": "x", "ANTHROPIC_DEFAULT_OPUS_MODEL": "claude-opus", "PATH": "/bin"}, e)
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", merged); self.assertEqual(merged["PATH"], "/bin")
        self.assertEqual(merged["ANTHROPIC_DEFAULT_OPUS_MODEL"], "qwen3-coder:30b")
        (w / ".agentickit" / "secrets.env").write_text(f"{pv.key_env('or')}=sk-or-1\n")
        self.assertEqual(pv.env_for(w, pv.by_id(w, "or"))["ANTHROPIC_AUTH_TOKEN"], "sk-or-1")

    def test_litellm_needs_consent_and_install(self):
        w = _w(); c = dict(BASE, roles={"coder": "gpt"}, offpc_ok=["openrouter", "openai"])
        self.assertEqual(pv.save(w, c), [])
        ok, why = pv.usable(w, pv.by_id(w, "gpt"))
        self.assertFalse(ok); self.assertIn("LiteLLM", why)
        self.assertIsNone(pv.for_role(w, "coder"))      # not usable → main endpoint
        self.assertFalse(pv.install_litellm(w)["ok"])  # no consent → nothing installed
        self.assertFalse(pv.start_litellm(w)["ok"])
        self.assertEqual(pv.cc_model(pv.by_id(w, "gpt")), "gpt")   # LiteLLM routes by our id


class Limit(unittest.TestCase):
    def test_switch_and_back_with_events(self):
        w = _w(); pv.save(w, BASE)
        log = EventLog(w / ".agentickit" / "events.db")
        self.assertTrue(pv.note_limit(w, time.time() + 3600, log, "E1-T1"))
        self.assertEqual(pv.for_role(w, "coder")["id"], "or")
        self.assertEqual(pv.for_role(w, "planner")["id"], "local")      # "*"
        self.assertFalse(pv.note_limit(w, time.time() + 3600, log, "E1-T2"))   # hit again while switched: pause instead
        pv.tick(w, [{"pct": 99}], log)
        self.assertTrue(pv.state(w)["limited"])
        st = pv.state(w); st["until"] = time.time() - 1; (w / pv.STATE).write_text(json.dumps(st))
        pv.tick(w, [], log)
        self.assertFalse(pv.state(w)["limited"])
        self.assertIsNone(pv.for_role(w, "coder"))
        ev = [e.data for e in log.list_events_of_type(["failsafe.switched"])]
        self.assertEqual([x["to"] for x in ev], ["on_limit", "primary"])
        self.assertTrue(all(x["scope"] == "providers" and x["text"] for x in ev))

    def test_no_on_limit_means_pause(self):
        w = _w(); pv.save(w, dict(BASE, on_limit={"enabled": False, "roles": {}}))
        self.assertFalse(pv.note_limit(w, time.time() + 60))


class Spend(unittest.TestCase):
    def test_prices_spend_cap(self):
        w = _w(); pv.save(w, dict(BASE, roles={"coder": "or", "reviewer": "local"}))
        rows = {r["match"]: r for r in pv.price_rows(w)}
        self.assertEqual(rows["qwen3-coder:30b"]["in"], 0.0); self.assertEqual(rows["openai/gpt-5"]["out"], 10)
        from agentickit import model_routing as mr
        mr._price_src.update({"workdir": w, "rows": None, "mtime": -1})
        log = EventLog(w / ".agentickit" / "events.db")
        log.append(Event(task_id="t", agent="coder", type=EventType.agent_turn, data={"model": "openai/gpt-5", "in": 400000, "out": 60000}))
        log.append(Event(task_id="t", agent="reviewer", type=EventType.agent_turn, data={"model": "qwen3-coder:30b", "in": 900000, "out": 9000}))
        sp = pv.spend_today(w, log)
        self.assertAlmostEqual(sp["or"], 0.4 * 1.25 + 0.06 * 10, places=3); self.assertEqual(sp["local"], 0.0)
        cap = pv.capped(w, log)
        self.assertEqual([c["id"] for c in cap], ["or"])
        s = pv.status(w, log)
        self.assertEqual(s["active"]["coder"], "or"); self.assertTrue(s["mixed"])
        self.assertEqual(next(p for p in s["providers"] if p["id"] == "local")["offpc"], False)
        mr._price_src.update({"workdir": None, "rows": None, "mtime": -1})

    def test_custom_offpc(self):
        self.assertFalse(pv.is_offpc({"kind": "custom", "base_url": "http://localhost:8080"}))
        self.assertTrue(pv.is_offpc({"kind": "custom", "base_url": "https://llm.example.com"}))


class Wiring(unittest.TestCase):
    def test_native_daemon_ui_hooks(self):
        root = Path(pv.__file__).parent
        n = (root / "native.py").read_text(encoding="utf-8")
        self.assertIn("_pvp.mixed(self.workdir)", n); self.assertIn("_pvs.pick(self.workdir, role, ticket_id)", n)
        self.assertIn("note_limit(self.workdir, _until", n)
        d = (root / "daemon.py").read_text(encoding="utf-8")
        for x in ('"/api/providers"', "provider daily cap reached", "_pvt.tick", "_pvx.stop_litellm()"):
            self.assertIn(x, d)
        h = (root / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("function loadProvidersPanel", h); self.assertIn("I agree — set up LiteLLM", h)


if __name__ == "__main__":
    unittest.main()


class Pick(unittest.TestCase):
    def test_local_down_gives_way_with_note(self):
        w = _w(); pv.save(w, BASE)
        pv._probe_cache.clear()
        p, note = pv.pick(w, "reviewer")       # nothing listens on 11434 in the test env
        if p is None:
            self.assertIn("isn't answering", note); self.assertIn("reviewer", note)
        p, note = pv.pick(w, "coder")
        self.assertIsNone(p); self.assertEqual(note, "")
