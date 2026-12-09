"""v0.80.20: the chat can talk to a provider from Settings → Providers (a local Ollama / LM Studio model, a gateway)
and to your main endpoint — it was Claude's servers or a CLI tool only."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from agentickit import chat


def _proj():
    w = Path(tempfile.mkdtemp())
    (w / ".agentickit").mkdir()
    (w / ".agentickit" / "providers.json").write_text(json.dumps(
        {"list": [{"id": "local-qwen", "kind": "ollama", "model": "qwen3-coder:30b"}], "roles": {"coder": "local-qwen"}}), encoding="utf-8")
    return w


class ChatProviders(unittest.TestCase):
    def test_a_provider_model_runs_claude_code_on_that_endpoint(self):
        w = _proj()
        seen = {}

        async def runner(cmd):
            seen["cmd"] = cmd
            return json.dumps({"result": "it is in api/", "total_cost_usd": 0, "session_id": "s1"})
        r = asyncio.run(chat.ask(w, "where is the api?", "prov:local-qwen", runner=runner))
        self.assertEqual(r["error"], ""); self.assertEqual(r["model"], "prov:local-qwen")
        self.assertEqual(seen["cmd"][seen["cmd"].index("--model") + 1], "qwen3-coder:30b")
        env = chat.chat_env(w, {"id": "local-qwen", "kind": "ollama", "model": "qwen3-coder:30b"})
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:11434")
        self.assertEqual(env["ANTHROPIC_MODEL"], "qwen3-coder:30b")

    def test_an_unknown_provider_is_said_plainly(self):
        r = asyncio.run(chat.ask(_proj(), "hi", "prov:nope", runner=lambda c: None))
        self.assertIn("no provider", r["error"])

    def test_fable_is_a_chat_model_and_the_list_offers_providers(self):
        self.assertIn("fable", chat.MODELS)
        html = (Path(chat.__file__).parent / "dashboard" / "index.html").read_text(encoding="utf-8")
        self.assertIn("apiGet('/api/providers')", html); self.assertIn("prov:${escape(p.id)}", html)


if __name__ == "__main__":
    unittest.main()
