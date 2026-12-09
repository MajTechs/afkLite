"""v0.20 (#1, #2) prompt-cache economics per subagent: why each cache write happened, and a TTL policy.

Every assistant turn reports what it read from the cache and what it wrote (5 m or 1 h TTL). A
write is normal growth when it is small (the new suffix of the conversation); the expensive ones
are re-writes of a prefix that should have been a hit. Causes, judged from the run's own events:

  cold        first turn of that agent in the run — unavoidable
  ttl         the gap since the agent's previous turn exceeded the TTL that turn wrote with
  compaction  a PostCompact landed between the two turns — the prefix is new by design
  prefix      cache read fell by more than half with no gap and no compaction — something ahead
              of the history changed (tool list, system prompt, CLAUDE.md, a settings reload)
  growth      the rest: a small write on top of a large read

Miss cost is what the write cost above what a read would have cost (cw × (write − read price)).
Policy (#2): the manager keeps the 1 h TTL Claude Code gives interactive main sessions; subagents
get `cache.subagent_ttl` ("1h" default since v0.23, "5m" to opt out; the kit sets
CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL and the attribution shows whether it took).
v0.23: turns are keyed by agent INSTANCE (`inst`, the spawning tool-use id), so a second coder's cold
write is not blamed on the first one's prefix; the TTL is carried forward from the last turn that
wrote (a turn that only reads keeps the earlier TTL alive); a resumed instance whose first turn
mostly reads is growth, not cold; `ttl_warn` lists 5 m writes where the policy asked for 1 h.
The kit also uses the policy to *schedule*: `fleet` reports `cache_expiry` per live agent, and the
warning fires at `cache.warn_pct` of the TTL so a stalled subagent is visible before the prefix dies.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

TTL_S = {"5m": 300, "1h": 3600}


def _t(ts: str) -> float:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except Exception:
        return 0.0


def attribute(events: list, policy: dict | None = None) -> dict[str, Any]:
    from .model_routing import price_row
    policy = policy or {}
    agents: dict[str, dict] = {}
    last_turn: dict[str, dict] = {}
    compact_at: list[float] = []
    for e in events:
        typ = e.type.value if hasattr(e.type, "value") else str(e.type); d = e.data or {}; ts = _t(e.ts); a = e.agent or "manager"
        inst = d.get("inst") or a
        if typ == "context.compact" and d.get("phase") == "post":
            compact_at.append(ts); continue
        if typ != "agent.turn" or not ts:
            continue
        A = agents.setdefault(a, {"turns": 0, "read": 0, "write": 0, "w1h": 0, "w5m": 0,
                                  "causes": {k: {"n": 0, "tokens": 0, "cost": 0.0} for k in ("cold", "ttl", "compaction", "prefix", "growth")}})
        cr = int(d.get("cr") or 0); cw = int(d.get("cw") or 0); c1h = int(d.get("c1h") or 0); c5m = int(d.get("c5m") or 0)
        A["turns"] += 1; A["read"] += cr; A["write"] += cw; A["w1h"] += c1h; A["w5m"] += c5m
        prev = last_turn.get(inst)
        cause = "growth"
        if cw:
            if prev is None:
                cause = "cold" if cr < cw else "growth"
            else:
                gap = ts - prev["t"]
                ttl = prev["ttl"]
                if any(prev["t"] < c <= ts for c in compact_at):
                    cause = "compaction"
                elif gap > ttl:
                    cause = "ttl"
                elif prev["cr"] and cr < prev["cr"] * .5 and cw > 2000:
                    cause = "prefix"
                elif cw > 20000 and cr < cw:
                    cause = "prefix"
        if cw:
            pr = price_row(d.get("model") or "")
            wp = (c1h * pr["cache_write_1h"] + max(0, cw - c1h) * pr["cache_write_5m"]) / cw   # blended write $/MTok
            c = A["causes"][cause]; c["n"] += 1; c["tokens"] += cw; c["cost"] += cw * (wp - pr["cache_read"]) / 1e6
        if c5m and a != "manager" and policy.get("subagent_ttl", "1h") == "1h" and c5m > c1h:
            A["ttl_warn"] = A.get("ttl_warn", 0) + 1
        ttl_now = 3600 if c1h and c1h >= c5m else (300 if c5m else (prev["ttl"] if prev else (3600 if a == "manager" else TTL_S.get(policy.get("subagent_ttl", "1h"), 3600))))
        last_turn[inst] = {"t": ts, "cr": cr, "cw": cw, "ttl": ttl_now}
        A.setdefault("_inst", set()).add(inst)
    tot = {"read": 0, "write": 0, "miss_cost": 0.0, "causes": {k: {"n": 0, "tokens": 0, "cost": 0.0} for k in ("cold", "ttl", "compaction", "prefix", "growth")}}
    for A in agents.values():
        A["instances"] = len(A.pop("_inst", set()))
        ctx = A["read"] + A["write"]
        A["hit_pct"] = round(100 * A["read"] / ctx, 1) if ctx else 0.0
        A["ttl_seen"] = "1h" if A["w1h"] > A["w5m"] else ("5m" if A["w5m"] else "—")
        for k, c in A["causes"].items():
            c["cost"] = round(c["cost"], 4); tot["causes"][k]["n"] += c["n"]; tot["causes"][k]["tokens"] += c["tokens"]; tot["causes"][k]["cost"] += c["cost"]
        tot["read"] += A["read"]; tot["write"] += A["write"]
    tot["miss_cost"] = round(sum(c["cost"] for k, c in tot["causes"].items() if k != "growth"), 4)
    for c in tot["causes"].values():
        c["cost"] = round(c["cost"], 4)
    ctx = tot["read"] + tot["write"]
    tot["hit_pct"] = round(100 * tot["read"] / ctx, 1) if ctx else 0.0
    warn = [n for n, A in agents.items() if A.get("ttl_warn")]
    return {"agents": agents, "totals": tot, "ttl_warn": warn,
            "policy": {"subagent_ttl": policy.get("subagent_ttl", "1h"), "manager_ttl": "1h"}}


def expiry(run: dict, policy: dict | None = None, now: float | None = None) -> dict[str, dict]:
    """Per live agent: seconds until its prompt cache expires (from its last turn + the TTL it wrote with)."""
    import time
    now = now or time.time(); out = {}
    for name, a in (run.get("agents") or {}).items():
        t = a.get("last_turn") or a.get("t") or run.get("last_event")
        if not t:
            continue
        seen = ((a.get("cache") or {}).get("ttl") or "")
        if seen in TTL_S:
            ttl = TTL_S[seen]
        elif name == "manager":
            ttl = 3600
        else:
            ttl = TTL_S.get((policy or {}).get("subagent_ttl", "1h"), 3600)
        left = ttl - (now - float(t))
        pct = round(100 * max(0.0, min(1.0, (now - float(t)) / ttl)))
        out[name] = {"ttl": ttl, "left_s": round(left), "pct": pct, "warn": pct >= int((policy or {}).get("warn_pct") or 80)}
    return out
