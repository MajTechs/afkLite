"""v0.17 ground truth — Claude Code's own transcript JSONL as the source of record.

Every Claude Code session writes `~/.claude/projects/<project>/<session_id>.jsonl` (subagents in
`<session_id>/subagents/agent-*.jsonl`). The SessionStart hook hands us the path per run. The file
holds what the stream never fully did:
  - `assistant` entries: one per content block, repeating the message's `usage` (dedupe by message id)
    with cache read / write (1h vs 5m) per model — the exact tokens;
  - `cost-state` entries: Claude Code's OWN running cost (`totalCostUSD`, per-model `modelUsage`) —
    the figure `/cost` shows; we cross-check our estimate against it;
  - `system/compact_boundary` entries: `compactMetadata` {trigger, preTokens, postTokens, durationMs}
    — compaction ground truth;
  - `user` entries with `toolUseResult`: tool results incl. `is_error`;
  - `isSidechain` + `agentId`: subagent attribution.

Two uses: `summary(path)` for /api/runs/{task}/truth (exact vs estimated), and `to_events(path)`
for `AgenticKit replay <file.jsonl>` — a foreign session becomes a task in our event log, so the
dashboard timeline and the reactor's replay can show it like any run. Read-only; never writes
into ~/.claude.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _lines(path: Path) -> Iterator[dict]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if isinstance(d, dict):
                    yield d
    except FileNotFoundError:
        return


def _ts(d: dict) -> float:
    t = d.get("timestamp")
    if isinstance(t, (int, float)):
        return float(t) / (1000 if t > 1e11 else 1)
    try:
        return datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def subagent_files(path: Path) -> list[Path]:
    d = path.with_suffix("")
    sub = d / "subagents"
    return sorted(sub.glob("agent-*.jsonl")) if sub.is_dir() else []


def _price(model: str):
    from .native import _price_for
    return _price_for(model)[0]


def _cost(model: str, bm: dict) -> float:
    from .model_routing import turn_cost
    return turn_cost(model, bm["in"], bm["out"], bm["cr"], bm["cw"], bm.get("cw_1h", 0), bm.get("cw_5m", 0))


def summary(path: str | Path) -> dict:
    """Exact tokens / cost / cache / compactions / tool stats for one session (+ its subagents)."""
    path = Path(path)
    files = [path] + subagent_files(path)
    by_model: dict[str, dict] = {}
    seen_msgs: set[str] = set()
    tools = 0; tool_errors = 0; turns = 0; prompts = 0
    compactions: list[dict] = []
    cost_state: dict | None = None
    first = last = 0.0
    thinking_ms = 0
    for fp in files:
        for d in _lines(fp):
            t = d.get("type")
            ts = _ts(d)
            if ts:
                first = ts if not first or ts < first else first
                last = max(last, ts)
            if t == "assistant":
                m = d.get("message") or {}
                mid = m.get("id") or d.get("uuid")
                thinking_ms += int(d.get("thinkingDurationMs") or 0)
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        tools += 1
                if mid in seen_msgs:
                    continue
                seen_msgs.add(mid); turns += 1
                u = m.get("usage") or {}
                cc = u.get("cache_creation") or {}
                bm = by_model.setdefault(m.get("model") or "?", {"in": 0, "cr": 0, "cw": 0, "cw_1h": 0, "cw_5m": 0, "out": 0, "turns": 0})
                bm["in"] += int(u.get("input_tokens") or 0); bm["cr"] += int(u.get("cache_read_input_tokens") or 0)
                bm["cw"] += int(u.get("cache_creation_input_tokens") or 0); bm["out"] += int(u.get("output_tokens") or 0)
                bm["cw_1h"] += int(cc.get("ephemeral_1h_input_tokens") or 0); bm["cw_5m"] += int(cc.get("ephemeral_5m_input_tokens") or 0)
                bm["turns"] += 1
            elif t == "user":
                m = d.get("message") or {}
                c = m.get("content")
                if d.get("toolUseResult") is not None or (isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)):
                    if isinstance(c, list):
                        for b in c:
                            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                                tool_errors += 1
                else:
                    prompts += 1
            elif t == "system" and d.get("subtype") == "compact_boundary":
                cm = d.get("compactMetadata") or {}
                compactions.append({"at": ts, "trigger": cm.get("trigger"), "pre": cm.get("preTokens"), "post": cm.get("postTokens"),
                                    "dropped": cm.get("cumulativeDroppedTokens"), "ms": cm.get("durationMs")})
            elif t == "cost-state":
                cost_state = d     # last one wins — it is cumulative
    cost = 0.0
    for model, bm in by_model.items():
        bm["cost"] = round(_cost(model, bm), 4)   # v0.23: 1 h writes at the 1 h price (aggregate: no Haiku >100k tier)
        ctx_in = bm["in"] + bm["cr"] + bm["cw"]
        bm["cache_hit_pct"] = round(100 * bm["cr"] / ctx_in, 1) if ctx_in else 0.0
        cost += bm["cost"]
    tin = sum(b["in"] + b["cr"] + b["cw"] for b in by_model.values()); tcr = sum(b["cr"] for b in by_model.values())
    own = None
    if cost_state:
        own = {"cost_usd": cost_state.get("totalCostUSD"), "api_ms": cost_state.get("totalAPIDuration"),
               "tool_ms": cost_state.get("totalToolDuration"), "lines_added": cost_state.get("totalLinesAdded"),
               "lines_removed": cost_state.get("totalLinesRemoved"),
               "models": {k: {"cost_usd": v.get("costUSD"), "in": v.get("inputTokens"), "out": v.get("outputTokens"),
                              "cr": v.get("cacheReadInputTokens"), "cw": v.get("cacheCreationInputTokens")}
                          for k, v in (cost_state.get("modelUsage") or {}).items()}}
    return {"path": str(path), "subagents": len(files) - 1, "turns": turns, "prompts": prompts, "tool_calls": tools,
            "tool_errors": tool_errors, "thinking_s": round(thinking_ms / 1000, 1),
            "tokens": {"in": tin, "out": sum(b["out"] for b in by_model.values()), "cache_read": tcr,
                       "cache_write": sum(b["cw"] for b in by_model.values()),
                       "cache_hit_pct": round(100 * tcr / tin, 1) if tin else 0.0},
            "by_model": by_model, "cost_usd": round(cost, 4), "claude_code": own,
            "compactions": compactions, "started": first, "ended": last, "duration_s": round(last - first) if first else 0}


def session_prefix(path: str | Path, n: int = 300) -> str:
    """The first user prompt (for naming a replayed session)."""
    for d in _lines(Path(path)):
        if d.get("type") == "user" and d.get("toolUseResult") is None:
            c = (d.get("message") or {}).get("content")
            if isinstance(c, str):
                return c[:n]
            if isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "text":
                        return str(b.get("text") or "")[:n]
    return ""


def to_events(path: str | Path, task_id: str) -> list[dict]:
    """Turn a transcript into AgenticKit events (dicts with ts/agent/type/data) in time order,
    the same shapes the native runner emits, so the dashboard and reactor can replay it."""
    from .native import _tool_detail
    path = Path(path)
    out: list[dict] = []
    agents = {None: "manager"}
    tool_owner: dict[str, str] = {}
    files = [(path, None)] + [(f, f.stem.replace("agent-", "")[:8]) for f in subagent_files(path)]
    seen_msgs: set[str] = set()
    for fp, aid in files:
        agent_name = "manager" if aid is None else f"sub-{aid}"
        for d in _lines(fp):
            t = d.get("type"); ts = _ts(d)
            iso = datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None
            if t == "assistant":
                m = d.get("message") or {}
                for b in m.get("content") or []:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use":
                        name = b.get("name") or ""; tin = b.get("input") or {}
                        tool_owner[b.get("id") or ""] = agent_name
                        if name in ("Agent", "Task") and isinstance(tin, dict) and tin.get("subagent_type"):
                            agents[b.get("id")] = str(tin["subagent_type"])
                        out.append({"ts": iso, "agent": agent_name, "type": "agent.tool_called",
                                    "data": {"tool": name, "id": b.get("id") or "", "input": tin if isinstance(tin, (str, dict)) else str(tin), "detail": _tool_detail(name, tin if isinstance(tin, dict) else {})}})
                    elif b.get("type") == "text" and (b.get("text") or "").strip():
                        out.append({"ts": iso, "agent": agent_name, "type": "agent.thought", "data": {"text": str(b["text"])[:2000]}})
                mid = m.get("id") or d.get("uuid")
                if mid not in seen_msgs:
                    seen_msgs.add(mid)
                    u = m.get("usage") or {}
                    out.append({"ts": iso, "agent": agent_name, "type": "usage.recorded",
                                "data": {"model": m.get("model"), "in": int(u.get("input_tokens") or 0), "out": int(u.get("output_tokens") or 0),
                                         "cache_read": int(u.get("cache_read_input_tokens") or 0), "cache_write": int(u.get("cache_creation_input_tokens") or 0)}})
                    cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
                    out.append({"ts": iso, "agent": agent_name, "type": "agent.turn",
                                "data": {"model": m.get("model"), "in": int(u.get("input_tokens") or 0), "out": int(u.get("output_tokens") or 0),
                                         "cr": int(u.get("cache_read_input_tokens") or 0), "cw": int(u.get("cache_creation_input_tokens") or 0),
                                         "c1h": int(cc.get("ephemeral_1h_input_tokens") or 0), "c5m": int(cc.get("ephemeral_5m_input_tokens") or 0)}})
            elif t == "user":
                m = d.get("message") or {}; c = m.get("content")
                if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                    for b in c:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            txt = b.get("content"); txt = txt if isinstance(txt, str) else json.dumps(txt)[:1500] if txt else ""
                            out.append({"ts": iso, "agent": tool_owner.get(b.get("tool_use_id") or "", agent_name), "type": "agent.tool_result",
                                        "data": {"ok": not b.get("is_error"), "is_error": bool(b.get("is_error")), "tool_use_id": b.get("tool_use_id") or "", "result": str(txt)[:1500]}})
                elif aid is None:
                    txt = c if isinstance(c, str) else " ".join(str(b.get("text") or "") for b in (c or []) if isinstance(b, dict))
                    out.append({"ts": iso, "agent": "user", "type": "handoff.requested",
                                "data": {"prompt_preview": str(txt)[:300]}})
            elif t == "system" and d.get("subtype") == "compact_boundary":
                cm = d.get("compactMetadata") or {}
                out.append({"ts": iso, "agent": agent_name, "type": "context.compact",
                            "data": {"phase": "post", "trigger": cm.get("trigger"), "pre": cm.get("preTokens"), "post": cm.get("postTokens"), "ms": cm.get("durationMs")}})
    out.sort(key=lambda e: e["ts"] or "")
    for e in out:      # the earliest prompt opens the run; later prompts are follow-ups
        if e["agent"] == "user":
            e["type"] = "agent.started"; e["data"]["cwd"] = ""
            break
    if out:
        out.append({"ts": out[-1]["ts"], "agent": "manager", "type": "task.completed", "data": {"replayed_from": str(path)}})
    return out


def replay_id(path: str | Path) -> str:
    return "replay-" + hashlib.sha1(str(Path(path).resolve()).encode()).hexdigest()[:8]
