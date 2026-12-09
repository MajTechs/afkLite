"""v0.31 spend ledger + quality KPIs — the numbers behind the reactor rings and the dashboard HUD.

Everything is priced from logged `agent.turn` events (model + in / out / cache read / cache write per
turn), never estimated. For the same tokens the ledger also prices two counterfactuals:

  all_opus   every turn on the heavy model (what one-model-for-everything would cost)
  no_cache   every prompt token at the fresh input price (what the run would cost without the cache)

KPIs (over `days`, with a per-day series for sparklines):
  cost_per_ticket   median $ per merged ticket
  time_to_merge_s   median first-run start → merge.completed
  caught            review / QA rework rounds (a reviewer or QA sent the coder back before merge)
  unattended_pct    finished runs that never asked a person (no needs_human / permission prompt)
  cache_hit_pct     cache read / all prompt tokens
"""
from __future__ import annotations

import re
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path

TICKET_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?:\.\d+)*)")
REVIEWERS = ("reviewer", "qa", "security-auditor", "ux-reviewer", "code-reviewer")


def family(model: str) -> str:
    m = (model or "").lower()
    for f in ("opus", "sonnet", "haiku", "fable", "mythos"):
        if f in m:
            return f
    return "other"


def _heavy(workdir: Path | None) -> str:
    try:
        from .model_routing import load_table
        return str((load_table(workdir).get("heavy_pool") if workdir else None) or "opus")
    except Exception:
        return "opus"


def _n(d: dict, k: str) -> int:
    try:
        return int(d.get(k) or 0)
    except (TypeError, ValueError):
        return 0


def ledger(turns: list, workdir: Path | None = None) -> dict:
    """turns: Event-like objects (agent, data) or dicts {agent, data}. Returns the priced ledger."""
    from .model_routing import turn_cost
    heavy = _heavy(workdir)
    rows: dict[str, dict] = {}
    tot = {"pay": 0.0, "all_opus": 0.0, "no_cache": 0.0}
    cache = {"read": 0, "write": 0, "fresh": 0, "w1h": 0, "w5m": 0}
    mix: dict[str, int] = {}
    tok_in = tok_out = 0
    for e in turns:
        agent = (e.get("agent") if isinstance(e, dict) else getattr(e, "agent", "")) or "manager"
        d = (e.get("data") if isinstance(e, dict) else getattr(e, "data", None)) or {}
        model = str(d.get("model") or "")
        i, o, cr, cw, c1h, c5m = (_n(d, k) for k in ("in", "out", "cr", "cw", "c1h", "c5m"))
        try:
            pay = turn_cost(model, i, o, cr, cw, c1h, c5m)
            opus = turn_cost(heavy, i, o, cr, cw, c1h, c5m)
            raw = turn_cost(model, i + cr + cw, o)
        except Exception:
            continue
        tot["pay"] += pay; tot["all_opus"] += opus; tot["no_cache"] += raw
        r = rows.setdefault(agent, {"agent": agent, "model": model, "family": family(model), "cost": 0.0, "turns": 0, "tokens": 0})
        r["cost"] += pay; r["turns"] += 1; r["tokens"] += i + o + cr + cw
        if model:
            r["model"] = model; r["family"] = family(model)
        cache["read"] += cr; cache["write"] += cw; cache["fresh"] += i; cache["w1h"] += c1h; cache["w5m"] += c5m
        f = family(model); mix[f] = mix.get(f, 0) + i + o + cr + cw
        tok_in += i + cr + cw; tok_out += o
    prompt = cache["read"] + cache["write"] + cache["fresh"]
    cache["hit_pct"] = round(100 * cache["read"] / prompt, 1) if prompt else None
    cache["write_pct"] = round(100 * cache["write"] / prompt, 1) if prompt else None
    cache["miss_pct"] = round(100 * cache["fresh"] / prompt, 1) if prompt else None
    mt = sum(mix.values())
    out_rows = sorted(rows.values(), key=lambda r: -r["cost"])
    for r in out_rows:
        r["cost"] = round(r["cost"], 4)
    return {"pay": round(tot["pay"], 4), "all_opus": round(tot["all_opus"], 4), "no_cache": round(tot["no_cache"], 4),
            "saved_cache": round(max(0.0, tot["no_cache"] - tot["pay"]), 4), "saved_routing": round(max(0.0, tot["all_opus"] - tot["pay"]), 4),
            "heavy": heavy, "rows": out_rows, "cache": cache, "tokens_in": tok_in, "tokens_out": tok_out,
            "mix": [{"family": f, "share": round(v / mt, 4)} for f, v in sorted(mix.items(), key=lambda kv: -kv[1]) if f != "other" or v] if mt else []}


def _midnight() -> str:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


def for_task(log, task_id: str, workdir: Path | None = None) -> dict:
    out = ledger(log.events_for_task(task_id, types=["agent.turn"]), workdir)
    out["task_id"] = task_id
    return out


def today(log, workdir: Path | None = None) -> dict:
    out = ledger(log.events_of_type_since(["agent.turn"], _midnight(), limit=80000), workdir)
    out["since"] = _midnight()
    return out


def _ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def kpis(log, workdir: Path | None = None, days: int = 14) -> dict:
    """The five quality KPIs over `days` plus a per-day series for each (oldest → newest)."""
    from .model_routing import turn_cost
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    sis = since.isoformat()
    day_keys = [(since + timedelta(days=k)).strftime("%Y-%m-%d") for k in range(days + 1)]
    ev = log.events_of_type_since(["agent.turn", "agent.started", "needs_human.raised", "hook.permission",
                                   "task.completed", "task.failed", "merge.completed"], sis, limit=200000)
    tasks = {}
    try:
        for t in log.list_tasks(limit=3000):
            tasks[t.id] = t
    except Exception:
        pass
    first_start: dict[str, float] = {}   # ticket -> earliest task start
    task_ticket: dict[str, str] = {}
    for tid, t in tasks.items():
        m = TICKET_RE.match(getattr(t, "title", "") or "")
        if m:
            task_ticket[tid] = m.group(1)
            st = _ts(getattr(t, "created_at", "") or "")
            if st and (m.group(1) not in first_start or st < first_start[m.group(1)]):
                first_start[m.group(1)] = st
    cost_task: dict[str, float] = {}
    asked: set[str] = set()
    finished: dict[str, str] = {}   # task -> day finished
    caught_day: dict[str, int] = {}
    last_role: dict[str, str] = {}
    hit_day: dict[str, list[int]] = {}
    merged: list[tuple[str, str, float]] = []   # (day, ticket, ts)
    for e in ev:
        d = e.data or {}
        day = str(e.ts or "")[:10]
        t = e.type.value if hasattr(e.type, "value") else str(e.type)
        if t == "agent.turn":
            try:
                c = turn_cost(str(d.get("model") or ""), _n(d, "in"), _n(d, "out"), _n(d, "cr"), _n(d, "cw"), _n(d, "c1h"), _n(d, "c5m"))
            except Exception:
                c = 0.0
            cost_task[e.task_id] = cost_task.get(e.task_id, 0.0) + c
            h = hit_day.setdefault(day, [0, 0]); h[0] += _n(d, "cr"); h[1] += _n(d, "cr") + _n(d, "cw") + _n(d, "in")
        elif t == "agent.started":
            a = e.agent or ""
            if a == "coder" and last_role.get(e.task_id) in REVIEWERS:
                caught_day[day] = caught_day.get(day, 0) + 1
            if a and a != "manager":
                last_role[e.task_id] = a if not a.startswith("lang-") else "reviewer"
        elif t in ("needs_human.raised", "hook.permission"):
            asked.add(e.task_id)
        elif t in ("task.completed", "task.failed"):
            finished[e.task_id] = day
        elif t == "merge.completed":
            tk = str(d.get("ticket") or "")
            from .mergeinfo import merge_landed as _landed
            if tk and _landed(d):
                merged.append((day, tk, _ts(e.ts)))
    # cost per merged ticket: every run of that ticket inside the window
    tk_cost: dict[str, float] = {}
    for tid, c in cost_task.items():
        tk = task_ticket.get(tid)
        if tk:
            tk_cost[tk] = tk_cost.get(tk, 0.0) + c
    series = {k: {d: None for d in day_keys} for k in ("cost_per_ticket", "time_to_merge_s", "caught", "unattended_pct", "cache_hit_pct")}
    by_day_cost: dict[str, list[float]] = {}; by_day_ttm: dict[str, list[float]] = {}
    costs, ttms = [], []
    for day, tk, ts in merged:
        if tk in tk_cost:
            costs.append(tk_cost[tk]); by_day_cost.setdefault(day, []).append(tk_cost[tk])
        if tk in first_start and ts > first_start[tk]:
            v = ts - first_start[tk]; ttms.append(v); by_day_ttm.setdefault(day, []).append(v)
    for d in day_keys:
        if d in by_day_cost:
            series["cost_per_ticket"][d] = round(statistics.median(by_day_cost[d]), 4)
        if d in by_day_ttm:
            series["time_to_merge_s"][d] = round(statistics.median(by_day_ttm[d]))
        series["caught"][d] = caught_day.get(d, 0)
        h = hit_day.get(d)
        if h and h[1]:
            series["cache_hit_pct"][d] = round(100 * h[0] / h[1], 1)
    fin_day: dict[str, list[int]] = {}
    for tid, d in finished.items():
        fin_day.setdefault(d, [0, 0]); fin_day[d][1] += 1
        if tid not in asked:
            fin_day[d][0] += 1
    for d, (u, n) in fin_day.items():
        if d in series["unattended_pct"] and n:
            series["unattended_pct"][d] = round(100 * u / n, 1)
    fin = len(finished); un = sum(1 for t in finished if t not in asked)
    hr = sum(h[0] for h in hit_day.values()); ht = sum(h[1] for h in hit_day.values())
    return {"days": days,
            "cost_per_ticket": round(statistics.median(costs), 4) if costs else None,
            "time_to_merge_s": round(statistics.median(ttms)) if ttms else None,
            "caught": sum(caught_day.values()),
            "unattended_pct": round(100 * un / fin, 1) if fin else None,
            "cache_hit_pct": round(100 * hr / ht, 1) if ht else None,
            "merged": len(merged), "finished": fin,
            "series": {k: [v[d] for d in day_keys] for k, v in series.items()}, "day_keys": day_keys}
