"""v0.38 MCP server: the kit as tools for Claude Desktop, Claude Code or any MCP client.

Two transports, one handler:
  stdio   `afk mcp` — for an MCP client on this machine; it forwards to the local daemon (`POST /api/mcp`)
  HTTP    the remote port (`remote.*`, Settings → Remote devices) — `POST /mcp` with `Authorization: Bearer <key>`

JSON-RPC 2.0 by hand (initialize, ping, tools/list, tools/call); no MCP library, no new dependency.
Tools read the board, runs, merges, costs and the brain, and can add / import / start tickets, pause the queue,
stop or message a run, ask a model and comment on a diff. Approving or rejecting a merge is only offered when
`remote.allow_merge_decisions` is on. Answering a run's question is never offered: those stay with you.
Paid actions stop once the device's spend today reaches `remote.daily_usd`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = ("AgenticKit runs a fleet of Claude Code agents on a project's backlog. Before writing tickets, read kit_guide "
                "(how the kit runs a ticket, how to write one it can finish alone, what costs tokens). Read with status / list_backlog / "
                "list_runs / list_gates / costs_today / brain_*; act with create_ticket, start_ticket, pause_queue, "
                "message_run, ask_model, review_comment. Runs' own questions are answered by the owner, not here. "
                "Paid actions (starting runs, asking a model, sending review comments) count against a daily cap per device.")


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


@dataclass
class Ctx:
    """What a tool may use: the daemon's own API, who is calling, and the device's spend so far."""
    api: Callable[..., Any]                       # api(method, path, json=None, params=None) -> parsed JSON
    device: dict = field(default_factory=lambda: {"id": "local", "name": "this machine"})
    spend_left: Callable[[], float | None] = lambda: None    # None = no cap
    allow_merge: bool = False
    notes: dict = field(default_factory=dict)     # filled by tools: cost, task_id — for the action log


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}


def _short(rows, keys, n):
    return [{k: r.get(k) for k in keys if k in r} for r in (rows or [])[:n]]


# ---------------- tools ----------------
def t_status(a, c: Ctx):
    ping = c.api("GET", "/api/ping")
    fleet = c.api("GET", "/api/fleet")
    gates = c.api("GET", "/api/gates/active")
    needs = c.api("GET", "/api/needs-human")
    runs = fleet.get("runs", fleet) if isinstance(fleet, dict) else fleet
    return {"project": ping.get("repo"), "queue_paused": ping.get("queue_paused"), "progress": ping.get("progress"),
            "live_runs": [{"task_id": r.get("task_id"), "ticket": r.get("current_ticket"), "stage": r.get("current_agent"),
                           "tool": r.get("current_tool"), "cost": round(float(r.get("cost_usd") or r.get("cost_est") or 0), 4), "stuck": bool(r.get("stuck"))}
                          for r in (runs if isinstance(runs, list) else [])][:20],
            "merge_gates_waiting": len(gates if isinstance(gates, list) else gates.get("gates", [])),
            "questions_waiting_for_owner": len(needs if isinstance(needs, list) else needs.get("items", needs.get("cards", [])))}


def t_backlog(a, c):
    rows = c.api("GET", "/api/backlog")
    rows = rows.get("tickets", rows) if isinstance(rows, dict) else rows
    st = a.get("status")
    rows = [r for r in rows if not st or r.get("status") == st]
    return _short(rows, ("id", "title", "status", "priority", "pri", "module", "epic", "deps"), int(a.get("limit") or 60))


def t_ticket(a, c):
    rows = c.api("GET", "/api/backlog")
    rows = rows.get("tickets", rows) if isinstance(rows, dict) else rows
    for r in rows:
        if r.get("id") == a["id"]:
            return r
    raise ApiError(404, f"no ticket {a['id']}")


def t_runs(a, c):
    rows = c.api("GET", "/api/tasks")
    rows = rows.get("tasks", rows) if isinstance(rows, dict) else rows
    return _short(rows, ("id", "title", "status", "created_at", "cost"), int(a.get("limit") or 20))


def t_run_events(a, c):
    d = c.api("GET", f"/api/tasks/{a['task_id']}", params={"limit": int(a.get("limit") or 40)})
    ev = d.get("events", []) if isinstance(d, dict) else []
    return {"task": {k: (d.get("task") or {}).get(k) for k in ("id", "title", "status")},
            "events": [{"t": e.get("created_at") or e.get("ts"), "agent": e.get("agent"), "type": e.get("type"),
                        "text": str((e.get("data") or {}).get("text") or (e.get("data") or {}).get("tool") or "")[:300]} for e in ev]}


def t_gates(a, c):
    g = c.api("GET", "/api/gates/active")
    g = g.get("gates", g) if isinstance(g, dict) else g
    return _short(g, ("id", "kind", "ticket", "title", "from", "into", "status", "checks", "pass_at"), 30)


def t_merges(a, c):
    d = c.api("GET", "/api/merges", params={"offset": 0})
    rows = d.get("merges", d.get("items", d)) if isinstance(d, dict) else d
    return _short(rows, ("id", "ticket", "title", "status", "commit", "t", "files", "add", "del"), int(a.get("limit") or 20))


def t_costs(a, c):
    return c.api("GET", "/api/stats")


def t_brain_search(a, c):
    q = str(a["query"]).lower()
    g = c.api("GET", "/api/brain/graph", params={"nodes": 2000, "kinds": "link"})
    hits = [n for n in g.get("nodes", []) if q in n["id"].lower() or q in str(n.get("label", "")).lower()]
    return [{"path": n["id"], "links": n.get("deg"), "modified": n.get("m")} for n in hits[:40]]


def t_brain_note(a, c):
    return c.api("GET", "/api/brain/note", params={"path": a["path"]})


def t_decisions(a, c):
    return c.api("GET", "/api/decisions", params={"limit": int(a.get("limit") or 20)})


def t_diff(a, c):
    d = c.api("GET", f"/api/tickets/{a['ticket']}/diff")
    return {"branch": d.get("branch"), "into": d.get("into"), "error": d.get("error"),
            "files": [{"path": f.get("path"), "add": f.get("add"), "del": f.get("del"),
                       "hunks": [{"h": h.get("h"), "lines": [l[0] + str(l[3]) for l in h.get("lines", [])][:80]} for h in f.get("hunks", [])][:6]}
                      for f in d.get("files", [])][:30],
            "comments": d.get("comments", [])}


def t_guide(a, c):
    """v0.80.57 the agent guide with this project's facts."""
    return c.api("GET", "/api/agent-guide")


def t_create(a, c):
    body = {k: a[k] for k in ("title", "epic", "module", "kind", "pri", "tier") if a.get(k)}
    body["detail"] = "\n".join(a.get("detail") or [])
    body["start"] = bool(a.get("start"))
    r = c.api("POST", "/api/backlog/tickets", json=body)
    if r.get("task"):
        c.notes["task_id"] = r["task"].get("id")
    return r


def t_start(a, c):
    t = t_ticket({"id": a["id"]}, c)
    instr = (f"Work ONLY ticket {t['id']} — {t.get('title', '')}.\n"
             + (f"EXTRA INSTRUCTIONS FROM THE HUMAN (follow these first):\n{a['note']}\n" if a.get("note") else "")
             + "Follow the acceptance criteria and the board conventions. Do not pick any other ticket.")
    # v0.58.3: `note` again on its own — the prompt reaches only the manager, the kit pipeline's stages read the note
    r = c.api("POST", "/api/tasks", json={"title": f"{t['id']}: {t.get('title', '')}", "prompt": instr,
                                          "module": t.get("module") or None, "native": True, "note": a.get("note") or None})
    c.notes["task_id"] = r.get("id")
    return {"ok": True, "task_id": r.get("id"), "title": r.get("title")}


def t_pause(a, c):
    return c.api("POST", "/api/queue/pause")


def t_resume(a, c):
    return c.api("POST", "/api/queue/resume")


def t_stop(a, c):
    return c.api("POST", f"/api/tasks/{a['task_id']}/stop")


def t_message(a, c):
    return c.api("POST", f"/api/tasks/{a['task_id']}/message", json={"text": a["text"]})


def t_ask(a, c):
    r = c.api("POST", "/api/chat", json={"message": a["question"], "model": a.get("model") or "sonnet", "conv": a.get("conversation")})
    c.notes["cost"] = float(r.get("cost") or 0)
    return {"answer": r.get("a"), "conversation": r.get("conv"), "cost": r.get("cost"), "error": r.get("error")}


def t_comment(a, c):
    return c.api("POST", f"/api/tickets/{a['ticket']}/review",
                 json={"file": a["file"], "line": int(a["line"]), "side": a.get("side") or "+", "text": a["text"]})


def t_send_review(a, c):
    r = c.api("POST", f"/api/tickets/{a['ticket']}/review-send")
    if isinstance(r, dict) and (r.get("task") or {}).get("id"):
        c.notes["task_id"] = r["task"]["id"]
    return r


def t_decide(a, c):
    if a["decision"] not in ("approve", "reject"):
        raise ApiError(400, "decision must be approve or reject")
    return c.api("POST", f"/api/gates/{a['gate_id']}/decide",
                 json={"approved": a["decision"] == "approve", "message": a.get("reason") or f"{a['decision']}d over MCP by {c.device.get('name')}"})


# name: (handler, description, schema, flags)   flags: paid (counts against the daily cap), merge (behind a setting)
TOOLS: dict[str, tuple[Callable, str, dict, set]] = {
    "kit_guide": (t_guide, "Read first when you plan work: how the kit runs a ticket, the BACKLOG.md format, tiers, how to write "
                  "tickets it can finish alone, and this project's ticket ids, epics, modules and checks.", _obj({}), set()),
    "status": (t_status, "Project, live runs, merge gates waiting and how many questions wait for the owner.", _obj({}), set()),
    "list_backlog": (t_backlog, "Tickets on the board (id, title, status, priority, module).", _obj({"status": {"type": "string", "enum": ["todo", "running", "blocked", "done", "review"]}, "limit": I}), set()),
    "get_ticket": (t_ticket, "One ticket with its acceptance items and detail.", _obj({"id": S}, ["id"]), set()),
    "list_runs": (t_runs, "Recent runs (tasks), newest first.", _obj({"limit": I}), set()),
    "run_events": (t_run_events, "The latest events of one run: which agent did what.", _obj({"task_id": S, "limit": I}, ["task_id"]), set()),
    "list_gates": (t_gates, "Merge gates waiting for a decision, with their checks.", _obj({}), set()),
    "list_merges": (t_merges, "Merges that landed, newest first.", _obj({"limit": I}), set()),
    "costs_today": (t_costs, "Spend, tokens and run counts.", _obj({}), set()),
    "brain_search": (t_brain_search, "Find notes in the project brain by path or title.", _obj({"query": S}, ["query"]), set()),
    "brain_note": (t_brain_note, "Read one brain note (preview, links, who read it).", _obj({"path": S}, ["path"]), set()),
    "list_decisions": (t_decisions, "The decision register: questions the owner answered and what the runs follow.", _obj({"limit": I}), set()),
    "review_diff": (t_diff, "A ticket branch's diff against the integration branch, with review comments.", _obj({"ticket": S}, ["ticket"]), set()),
    "create_ticket": (t_create, "Add a ticket to the backlog; start=true also starts it (paid). title: one short imperative line, 80 chars or "
                      "less, one outcome. detail (one item per line): why (for a bug: the real input and the wrong result), the "
                      "rules with concrete values, 2-5 acceptance lines each checkable true/false, files if known, how to check "
                      "it. No 'improve'/'polish' without a target. A longer title is split; a ticket with no acceptance lines "
                      "is flagged on the board.",
                      _obj({"title": S, "detail": {"type": "array", "items": S}, "epic": S, "module": S,
                            "kind": {"type": "string", "enum": ["feature", "bug", "docs", "chore", "refactor"]},
                            "pri": {"type": "string", "enum": ["P0", "P1", "P2", "P3"]}, "tier": {"type": "string", "enum": ["light", "standard", "full"]},
                            "start": B}, ["title"]), {"paid?start"}),
    "start_ticket": (t_start, "Start a run on a backlog ticket (paid).", _obj({"id": S, "note": S}, ["id"]), {"paid"}),
    "pause_queue": (t_pause, "Pause the queue: nothing new starts.", _obj({}), set()),
    "resume_queue": (t_resume, "Resume the queue.", _obj({}), set()),
    "stop_run": (t_stop, "Stop a live run (its uncommitted work is saved as a patch).", _obj({"task_id": S}, ["task_id"]), set()),
    "message_run": (t_message, "Send a note to a live run's agent; it arrives at its next tool call.", _obj({"task_id": S, "text": S}, ["task_id", "text"]), set()),
    "ask_model": (t_ask, "Ask a model about the project (read-only access to the repo) (paid).",
                  _obj({"question": S, "model": {"type": "string", "enum": ["haiku", "sonnet", "opus"]}, "conversation": S}, ["question"]), {"paid"}),
    "review_comment": (t_comment, "Comment on a line of a ticket's diff; open comments hold its merge.",
                       _obj({"ticket": S, "file": S, "line": I, "text": S, "side": {"type": "string", "enum": ["+", "-", " "]}}, ["ticket", "file", "line", "text"]), set()),
    "send_review": (t_send_review, "Send a ticket's open review comments to the coder as a rework run (paid).", _obj({"ticket": S}, ["ticket"]), {"paid"}),
    "decide_merge": (t_decide, "Approve or reject a merge gate.", _obj({"gate_id": S, "decision": {"type": "string", "enum": ["approve", "reject"]}, "reason": S}, ["gate_id", "decision"]), {"merge"}),
}
# v0.62.1: tools a plugin brings (e.g. importing an issue); a build without it simply lacks them
from . import ext as _ext  # noqa: E402
TOOLS.update(_ext.mcp_tools())


def tool_list(allow_merge: bool, tools: dict | None = None) -> list[dict]:
    tools = TOOLS if tools is None else tools
    return [{"name": n, "description": d + (" [paid]" if any(f.startswith("paid") for f in fl) else ""), "inputSchema": s,
             "annotations": {"readOnlyHint": not fl and (n in _READ or "read" in fl)}}
            for n, (_, d, s, fl) in tools.items() if allow_merge or "merge" not in fl]


_READ = {"kit_guide", "status", "list_backlog", "get_ticket", "list_runs", "run_events", "list_gates", "list_merges", "costs_today",
         "brain_search", "brain_note", "list_decisions", "review_diff"}


def is_paid(name: str, args: dict, tools: dict | None = None) -> bool:
    fl = (TOOLS if tools is None else tools)[name][3]
    return "paid" in fl or ("paid?start" in fl and bool(args.get("start")))


def _check(schema: dict, args: Any) -> str:
    if not isinstance(args, dict):
        return "arguments must be an object"
    for k in schema.get("required", []):
        if k not in args or args[k] in (None, ""):
            return f"missing argument: {k}"
    props = schema.get("properties", {})
    for k, v in args.items():
        p = props.get(k)
        if p is None:
            return f"unknown argument: {k}"
        t = p.get("type")
        if t == "string" and not isinstance(v, str) or t == "integer" and (not isinstance(v, int) or isinstance(v, bool)) \
                or t == "boolean" and not isinstance(v, bool) or t == "array" and not isinstance(v, list):
            return f"{k} must be {t}"
        if "enum" in p and v not in p["enum"]:
            return f"{k} must be one of {', '.join(p['enum'])}"
    return ""


def call_tool(name: str, args: dict, ctx: Ctx, tools: dict | None = None) -> dict:
    """An MCP tools/call result: {content:[{type:text}], isError}."""
    tools = TOOLS if tools is None else tools
    def err(msg):
        return {"content": [{"type": "text", "text": msg}], "isError": True}
    if name not in tools or ("merge" in tools[name][3] and not ctx.allow_merge):
        return err(f"unknown tool: {name}" if name not in tools else "merge decisions over MCP are off (Settings → Remote devices)")
    fn, _, schema, _ = tools[name]
    bad = _check(schema, args or {})
    if bad:
        return err(bad)
    if is_paid(name, args or {}, tools):
        left = ctx.spend_left()
        if left is not None and left <= 0:
            return err("this device reached its daily spending cap (remote.daily_usd); paid actions resume tomorrow — reads still work")
    try:
        data = fn(args or {}, ctx)
    except ApiError as e:
        return err(f"{e.status}: {e.detail}")
    except Exception as e:
        return err(f"failed: {e}")
    txt = json.dumps(data, indent=1, default=str)
    if len(txt) > 60000:
        txt = txt[:60000] + "\n… (cut)"
    return {"content": [{"type": "text", "text": txt}], "isError": False}


def handle(msg: Any, ctx: Ctx, version: str = "", tools: dict | None = None, name: str = "agentickit", instructions: str = "") -> dict | list | None:
    """One JSON-RPC message (or a batch) → the response (None for notifications)."""
    if isinstance(msg, list):
        out = [r for r in (handle(m, ctx, version, tools, name, instructions) for m in msg) if r is not None]
        return out or None
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": (msg or {}).get("id") if isinstance(msg, dict) else None, "error": {"code": -32600, "message": "invalid request"}}
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None   # notifications (initialized, cancelled …) need no answer
    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        want = params.get("protocolVersion")
        return ok({"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": name, "version": version or "0"}, "instructions": instructions or INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": tool_list(ctx.allow_merge, tools)})
    if method == "tools/call":
        if not isinstance(params.get("name"), str):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "tools/call needs a name"}}
        return ok(call_tool(params["name"], params.get("arguments") or {}, ctx, tools))
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
