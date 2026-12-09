"""v0.74.1: the context window per model — what a server reports, your limit, what Claude Code is told, and the
fleet's warning when a run is past its window."""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from agentickit import ctxwindow as C


def _w(cfg="", providers=None):
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "config.yaml").write_text(cfg, encoding="utf-8")
    if providers is not None:
        (w / ".agentickit" / "providers.json").write_text(json.dumps({"list": providers}), encoding="utf-8")
    return w


def _server(routes: dict):
    class H(BaseHTTPRequestHandler):
        def _send(self):
            body = routes.get(self.path)
            if body is None:
                self.send_response(404); self.end_headers(); return
            raw = json.dumps(body).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(raw)

        def do_GET(self):
            self._send()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0)); self._send()

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_address[1]}"


class Detect(unittest.TestCase):
    def setUp(self):
        C._CACHE.clear()

    def test_ollama_num_ctx_wins_over_model_max(self):
        s, url = _server({"/api/show": {"parameters": "temperature 0.7\nnum_ctx 32768", "model_info": {"qwen3.context_length": 262144}}})
        self.assertEqual(C.detect(url, "qwen3:30b", kind="ollama"), (32768, "ollama"))
        s.shutdown()

    def test_ollama_model_info(self):
        s, url = _server({"/api/show": {"model_info": {"llama.context_length": 131072}}})
        self.assertEqual(C.detect(url, "m")[0], 131072)
        s.shutdown()

    def test_lmstudio_loaded_length(self):
        s, url = _server({"/api/v0/models": {"data": [{"id": "other", "loaded_context_length": 4096}, {"id": "qwen", "loaded_context_length": 16384, "max_context_length": 131072}]}})
        self.assertEqual(C.detect(url + "/v1", "qwen"), (16384, "lm studio"))
        s.shutdown()

    def test_llamacpp_props(self):
        s, url = _server({"/props": {"default_generation_settings": {"n_ctx": 8192}}})
        self.assertEqual(C.detect(url, "anything"), (8192, "llama.cpp"))
        s.shutdown()

    def test_vllm_and_openrouter_style(self):
        s, url = _server({"/v1/models": {"data": [{"id": "m1", "max_model_len": 65536}, {"id": "m2", "context_length": 200000}]}})
        self.assertEqual(C.detect(url, "m1")[0], 65536)
        self.assertEqual(C.detect(url, "m2")[0], 200000)
        s.shutdown()

    def test_nothing_answers(self):
        self.assertEqual(C.detect("http://127.0.0.1:9", "m"), (0, ""))


class Resolve(unittest.TestCase):
    def setUp(self):
        C._CACHE.clear()

    def test_claude_full_window_sets_nothing(self):
        e, r = C.env(_w("context:\n  compact_at: 0\n"), "opus")     # v0.80.57: with the kit's 150k default off
        self.assertEqual(e, {})
        self.assertEqual((r["claude"], r["window"]), (True, 1_000_000))

    def test_kit_default_compacts_at_150k(self):
        e, r = C.env(_w(), "opus")                                   # v0.80.57
        self.assertEqual(e, {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "100000"})   # v0.80.63 (was 150k)
        self.assertIn("kit default", r["source"])

    def test_claude_limit_is_the_compact_window_and_clamped(self):
        w = _w("context:\n  models:\n    opus: 400000\n    sonnet: 50000\n")
        self.assertEqual(C.env(w, "@heavy")[0], {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "400000"})
        self.assertEqual(C.env(w, "claude-sonnet-5-5")[0], {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "100000"})   # Claude Code's floor

    def test_provider_detected_then_limit(self):
        s, url = _server({"/api/show": {"parameters": "num_ctx 32768"}})
        p = {"id": "local-qwen", "kind": "ollama", "base_url": url, "model": "qwen3:30b"}
        w = _w(providers=[p])
        e, r = C.env(w, "", p)
        self.assertEqual(e, {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "32768"})
        self.assertEqual(r["source"], "reported by ollama")
        C.save_limits(w, {"local-qwen": 16384})
        self.assertEqual(C.env(w, "", p)[0], {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "16384"})
        C.save_limits(w, {"local-qwen": 999999})
        self.assertEqual(C.env(w, "", p)[0]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "32768")   # never above what it holds
        s.shutdown()

    def test_provider_not_reported_uses_its_window_or_128k(self):
        p = {"id": "x", "kind": "custom", "base_url": "http://127.0.0.1:9", "model": "m", "window": 65536}
        self.assertEqual(C.env(_w(), "", p)[1]["window"], 65536)
        p.pop("window")
        r = C.env(_w(), "", p)[1]
        self.assertEqual((r["window"], r["source"]), (128000, "assumed (128k)"))

    def test_ids(self):
        self.assertTrue(C.is_claude_id("sonnet")); self.assertTrue(C.is_claude_id("us.anthropic.claude-opus-5-5-v1:0"))
        self.assertFalse(C.is_claude_id("qwen3-coder:30b")); self.assertFalse(C.is_claude_id("deepseek-chat"))

    def test_rows_list_families_and_providers(self):
        w = _w(providers=[{"id": "p1", "kind": "custom", "base_url": "http://127.0.0.1:9", "model": "m"}])
        self.assertEqual([r["key"] for r in C.rows(w)], ["fable", "opus", "sonnet", "haiku", "p1"])

    def test_auto_and_bad_values(self):
        self.assertEqual(C.limits(_w("context:\n  models:\n    opus: auto\n    sonnet: 200k\n    x: nope\n")), {"opus": 0, "sonnet": 200000})


class FleetWarning(unittest.TestCase):
    def _runner(self):
        from agentickit.native import NativeRunner
        r = NativeRunner.__new__(NativeRunner)
        r._ctxover, r._ctxwin = {}, {}
        r.workdir = _w()

        class L:
            ev = []
            def append(self, e):
                self.ev.append(e)
        r.log = L()

        class F:
            runs = {"t1": {"current_ticket": "E1-T1"}}
        r.fleet = F()
        return r

    def test_two_turns_over_warns_once(self):
        r = self._runner()
        slot = {"context": 110, "context_limit": 100}
        r._context_over("t1", "coder", slot); self.assertFalse(slot["context_over"]); self.assertEqual(len(r.log.ev), 0)
        r._context_over("t1", "coder", slot); self.assertTrue(slot["context_over"]); self.assertEqual(len(r.log.ev), 1)
        r._context_over("t1", "coder", slot); self.assertEqual(len(r.log.ev), 1)
        from agentickit.alerts import open_alerts
        self.assertTrue(any(a.get("etype") == "context.over" for a in open_alerts(r.workdir)))

    def test_one_turn_over_then_back_is_quiet(self):
        r = self._runner()
        r._context_over("t1", "qa", {"context": 120, "context_limit": 100})
        r._context_over("t1", "qa", {"context": 50, "context_limit": 100})
        r._context_over("t1", "qa", {"context": 120, "context_limit": 100})
        self.assertEqual(len(r.log.ev), 0)


class Wiring(unittest.TestCase):
    def test_routes_ui_and_env(self):
        import inspect
        from agentickit import daemon, native
        self.assertIn('"/api/context/windows"', inspect.getsource(daemon))
        src = inspect.getsource(native)
        self.assertIn("_cws.env(self.workdir, model", src); self.assertIn("_cwm.env(self.workdir", src)
        self.assertIn('slot["context"] = last["in"] + last["cr"] + last["cw"]   #', src)
        html = (Path(daemon.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        for x in ("cw-box", "cwSave", "context.over", "· over"):
            self.assertIn(x, html)


if __name__ == "__main__":
    unittest.main()
