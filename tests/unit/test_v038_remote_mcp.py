"""v0.38: remote access (device keys, own port, cap, log) and the MCP server."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from agentickit import craft, mcp_server as M


def _w():
    w = Path(tempfile.mkdtemp()); (w / ".agentickit").mkdir(); return w


class Mcp(unittest.TestCase):
    def ctx(self, left=None, merge=False, calls=None):
        calls = [] if calls is None else calls
        def api(method, path, json=None, params=None):
            calls.append((method, path, json))
            if path == "/api/backlog":
                return [{"id": "E1-T1", "title": "A", "status": "todo", "module": "web"}]
            if path == "/api/tasks" and method == "POST":
                return {"id": "task1", "title": json["title"]}
            if path == "/api/chat":
                return {"a": "hi", "conv": "c1", "cost": 0.02}
            return {"ok": True}
        return M.Ctx(api=api, spend_left=lambda: left, allow_merge=merge), calls

    def rpc(self, ctx, method, params=None, mid=1):
        return M.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}, ctx, "0.38.0")

    def test_handshake_list_and_notifications(self):
        c, _ = self.ctx()
        r = self.rpc(c, "initialize", {"protocolVersion": "2025-03-26"})["result"]
        self.assertEqual(r["protocolVersion"], "2025-03-26"); self.assertIn("tools", r["capabilities"])
        self.assertEqual(self.rpc(c, "initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"], M.PROTOCOLS[0])
        self.assertIsNone(M.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, c))
        names = [t["name"] for t in self.rpc(c, "tools/list")["result"]["tools"]]
        self.assertIn("start_ticket", names); self.assertNotIn("decide_merge", names)
        self.assertFalse(any("answer" in n for n in names))          # a run's questions stay with the owner
        self.assertIn("decide_merge", [t["name"] for t in self.rpc(self.ctx(merge=True)[0], "tools/list")["result"]["tools"]])
        self.assertEqual(self.rpc(c, "nope")["error"]["code"], -32601)
        self.assertEqual(M.handle({"id": 1}, c)["error"]["code"], -32600)
        b = M.handle([{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/x"}], c)
        self.assertEqual(len(b), 1)

    def test_calls_validate_and_cap(self):
        c, calls = self.ctx(left=0.5)
        r = self.rpc(c, "tools/call", {"name": "start_ticket", "arguments": {"id": "E1-T1"}})["result"]
        self.assertFalse(r["isError"]); self.assertEqual(c.notes["task_id"], "task1")
        self.assertIn("Work ONLY ticket E1-T1", calls[-1][2]["prompt"])
        self.assertTrue(self.rpc(c, "tools/call", {"name": "start_ticket", "arguments": {}})["result"]["isError"])
        self.assertTrue(self.rpc(c, "tools/call", {"name": "start_ticket", "arguments": {"id": 3}})["result"]["isError"])
        self.assertTrue(self.rpc(c, "tools/call", {"name": "list_runs", "arguments": {"x": 1}})["result"]["isError"])
        self.assertTrue(self.rpc(c, "tools/call", {"name": "decide_merge", "arguments": {"gate_id": "g", "decision": "approve"}})["result"]["isError"])
        broke, calls2 = self.ctx(left=0.0)
        r = self.rpc(broke, "tools/call", {"name": "ask_model", "arguments": {"question": "q"}})["result"]
        self.assertTrue(r["isError"]); self.assertIn("daily spending cap", r["content"][0]["text"]); self.assertEqual(calls2, [])
        self.assertFalse(self.rpc(broke, "tools/call", {"name": "create_ticket", "arguments": {"title": "t"}})["result"]["isError"])   # no start: free
        self.assertTrue(self.rpc(broke, "tools/call", {"name": "create_ticket", "arguments": {"title": "t", "start": True}})["result"]["isError"])
        ok, _ = self.ctx(left=None)
        self.rpc(ok, "tools/call", {"name": "ask_model", "arguments": {"question": "q"}}); self.assertEqual(ok.notes["cost"], 0.02)

    def test_api_errors_become_tool_errors(self):
        def api(*a, **k):
            raise M.ApiError(409, "that run is not live")
        r = M.call_tool("message_run", {"task_id": "x", "text": "hi"}, M.Ctx(api=api))
        self.assertTrue(r["isError"]); self.assertIn("409", r["content"][0]["text"])


class Craft(unittest.TestCase):
    def test_rules_by_kind(self):
        self.assertIn("goes red", craft.coder_rules("Fix crash\nkind: bug")); self.assertNotIn("goes red", craft.coder_rules("kind: feature"))
        self.assertIn("public interface", craft.coder_rules(""))
        self.assertIn("vertical slice", craft.SLICES)


if __name__ == "__main__":
    unittest.main()
