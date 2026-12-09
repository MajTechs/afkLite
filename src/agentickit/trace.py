"""v0.18 trace waterfall — a run as spans on a time axis (the Langfuse / LangSmith grammar).

Built from the run's own events: an agent lane opens at `agent.started` and closes at
`agent.completed` (or the run's end); a tool span pairs `agent.tool_called` (id) with
`agent.tool_result` (tool_use_id) — FIFO per agent for events without ids; `agent.turn`
marks carry the message's tokens and cost (priced per model); `context.compact`,
`guard.blocked`, `agent.tool_failed`, `handoff.requested` and `needs_human.raised` are markers.
No new agent work: everything here was already in the event log.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _t(ts: str) -> float:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except Exception:
        return 0.0


def build(events: list, now: float | None = None) -> dict[str, Any]:
    from .model_routing import turn_cost as _turn_cost
    now = now or datetime.now(timezone.utc).timestamp()
    lanes: dict[str, dict] = {}
    order: list[str] = []
    open_tools: dict[str, dict] = {}            # tool_use_id -> span
    fifo: dict[str, list[dict]] = {}            # agent -> spans awaiting a result (no ids)
    marks: list[dict] = []
    t0 = None; t1 = 0.0; ended = False
    totals = {"tools": 0, "tool_errors": 0, "turns": 0, "out": 0, "in": 0, "cost": 0.0, "compactions": 0, "blocks": 0}

    def lane(a: str) -> dict:
        if a not in lanes:
            lanes[a] = {"agent": a, "t0": None, "t1": None, "spans": [], "turns": [], "cost": 0.0, "out": 0, "tools": 0}
            order.append(a)
        return lanes[a]

    for e in events:
        ts = _t(getattr(e, "ts", "") or ""); typ = getattr(e, "type", ""); typ = getattr(typ, "value", typ)
        d = getattr(e, "data", None) or {}; a = getattr(e, "agent", None) or "manager"
        if not ts:
            continue
        if t0 is None or ts < t0:
            t0 = ts
        t1 = max(t1, ts)
        if typ == "agent.started":
            L = lane(a); L["t0"] = L["t0"] or ts
        elif typ == "agent.completed":
            L = lane(a); L["t1"] = ts
        elif typ == "agent.tool_called":
            L = lane(a); L["t0"] = L["t0"] or ts
            sp = {"kind": "tool", "name": d.get("tool") or "", "detail": (d.get("detail") or (d.get("input") if isinstance(d.get("input"), str) else "") or "")[:140],
                  "t0": ts, "t1": None, "ok": None, "agent": a}
            L["spans"].append(sp); L["tools"] += 1; totals["tools"] += 1
            tid = d.get("id") or ""
            if tid:
                open_tools[tid] = sp
            else:
                fifo.setdefault(a, []).append(sp)
        elif typ == "agent.tool_result":
            tid = d.get("tool_use_id") or ""
            sp = open_tools.pop(tid, None) if tid else None
            if sp is None:
                q = fifo.get(a) or []
                sp = q.pop(0) if q else None
            if sp is not None:
                sp["t1"] = ts; sp["ok"] = not d.get("is_error")
                if d.get("is_error"):
                    totals["tool_errors"] += 1
        elif typ == "agent.turn":
            L = lane(a); L["t0"] = L["t0"] or ts
            cost = _turn_cost(d.get("model") or "", d.get("in", 0), d.get("out", 0), d.get("cr", 0), d.get("cw", 0),
                              d.get("c1h", 0), d.get("c5m", 0))
            L["turns"].append({"t": ts, "out": d.get("out", 0), "in": d.get("in", 0) + d.get("cr", 0) + d.get("cw", 0),
                               "cr": d.get("cr", 0), "cw": d.get("cw", 0), "cost": round(cost, 5), "model": d.get("model") or ""})
            L["cost"] += cost; L["out"] += d.get("out", 0)
            totals["turns"] += 1; totals["out"] += d.get("out", 0); totals["in"] += d.get("in", 0) + d.get("cr", 0) + d.get("cw", 0); totals["cost"] += cost
        elif typ == "context.compact":
            if d.get("phase") in ("post", "costed"):
                marks.append({"kind": "compact", "t": ts, "agent": a, "text": f"compaction ({d.get('trigger') or d.get('phase')})" + (f" · {d.get('cache_write', 0):,} cache write" if d.get("phase") == "costed" else "")})
                if d.get("phase") == "post":
                    totals["compactions"] += 1
        elif typ == "guard.blocked":
            marks.append({"kind": "block", "t": ts, "agent": a, "text": f"blocked: {d.get('detail') or d.get('tool') or ''}"}); totals["blocks"] += 1
        elif typ == "agent.tool_failed":
            marks.append({"kind": "error", "t": ts, "agent": a, "text": f"{d.get('tool') or ''} failed: {str(d.get('error') or '')[:80]}"})
        elif typ == "handoff.requested":
            marks.append({"kind": "handoff", "t": ts, "agent": a, "text": "handoff"})
        elif typ in ("needs_human.raised", "hook.permission"):
            marks.append({"kind": "needs", "t": ts, "agent": a, "text": (d.get("question") or "needs you")[:100]})
        elif typ in ("task.completed", "task.failed", "task.cancelled", "run.result"):
            ended = True
    end = t1 if ended else max(t1, now)
    for L in lanes.values():
        L["t1"] = L["t1"] or end
        for sp in L["spans"]:
            if sp["t1"] is None:
                sp["t1"] = end; sp["open"] = True
        L["cost"] = round(L["cost"], 4)
    totals["cost"] = round(totals["cost"], 4)
    return {"t0": t0 or now, "t1": end, "ended": ended, "lanes": [lanes[a] for a in order], "marks": marks, "totals": totals}
