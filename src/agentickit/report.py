"""Run report + metrics (UPGRADES §48). Everything is computed locally from events.db.

report.build(log, workdir, task, merges) -> the §5.2 contract dict.
report.to_markdown(report) -> markdown. ticket_metrics / summary_metrics -> the metrics APIs.
"""
from __future__ import annotations

import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except Exception:
        return 0.0


def _ticket_of(title: str) -> str:
    from .native import _extract_ticket_id
    return _extract_ticket_id(title or "") or ""


_BUILD_CACHE: dict = {}
_TERMINAL = {"completed", "failed", "cancelled"}


def build(log, workdir: Path, task, merges=None) -> dict:
    """Memoised for finished tasks (their events never change): the metrics endpoints call
    this for every task in the window, which was seconds per call on a big event log."""
    status = getattr(getattr(task, "status", None), "value", getattr(task, "status", ""))
    # v0.22: Task has no updated_at, so a retried task (same id) kept its pre-retry report forever.
    # Key on the status + the newest event id of the task instead.
    try:
        last = log.max_event_id_for(task.id)
    except Exception:
        last = 0
    key = (task.id, status, last, merges is None)
    if status in _TERMINAL:
        hit = _BUILD_CACHE.get(key)
        if hit is not None:
            return dict(hit)
    r = _build(log, workdir, task, merges)
    if status in _TERMINAL:
        if len(_BUILD_CACHE) > 2000:
            _BUILD_CACHE.clear()
        _BUILD_CACHE[key] = r
    return r


def _build(log, workdir: Path, task, merges=None) -> dict:
    """The run report for one task (§5.2)."""
    from .config_file import report_settings
    rs = report_settings(workdir)
    build_re = re.compile(rs["build_regex"], re.I)
    evs = log.events_for_task(task.id)
    ticket = _ticket_of(task.title)
    # backlog context
    epic = ""
    try:
        from .backlog import load_backlog
        t = load_backlog(workdir / "BACKLOG.md").get(ticket) if ticket else None
        if t:
            epic = t.parent or ""
    except Exception:
        pass

    start_t = _ts(task.created_at)
    end_t = _ts(evs[-1].ts) if evs else start_t
    minutes = round((end_t - start_t) / 60.0, 1) if end_t > start_t else 0.0

    usage = next((e for e in reversed(evs) if e.type.value == "usage.recorded"), None)
    ud = usage.data if usage else {}
    tokens_in = ud.get("tokens_in", 0)
    tokens_out = ud.get("tokens_out", 0)
    cost = ud.get("cost_usd", 0.0)
    cost_est = ud.get("cost_est", cost)
    startup_tokens = ud.get("startup_tokens")
    startup_s = ud.get("startup_s")

    # agents: from usage.recorded.agents, else recompute from agent.tool_called
    agents = ud.get("agents")
    if not agents:
        agents = {}
        for e in evs:
            if e.type.value == "agent.tool_called":
                a = agents.setdefault(e.agent or "manager",
                                      {"model": "", "tokens_in": 0, "tokens_out": 0,
                                       "cost_est": 0.0, "turns": 0, "tools": {}})
                tool = (e.data or {}).get("tool", "?")
                a["tools"][tool] = a["tools"].get(tool, 0) + 1
    agents_list = []
    for name, a in agents.items():
        agents_list.append({"agent": name, **a})

    # subagents: agent.started with delegated_by
    subagents = []
    for e in evs:
        if e.type.value == "agent.started" and (e.data or {}).get("delegated_by"):
            subagents.append({"agent": e.agent, "by": e.data.get("delegated_by"),
                              "description": e.data.get("description", ""), "at": e.ts})

    # builds: Bash/PowerShell calls matching build_regex, verdict from the paired result
    builds = []
    pending = []
    for e in evs:
        d = e.data or {}
        if e.type.value == "agent.tool_called" and d.get("tool") in ("Bash", "PowerShell"):
            cmd = str(d.get("input_full") or d.get("input") or "")
            if build_re.search(cmd):
                pending.append({"agent": e.agent, "command": cmd[:200], "at": e.ts,
                                "verdict": "unknown", "summary": ""})
        elif e.type.value == "agent.tool_result" and pending:
            b = pending.pop(0)
            text = str(d.get("result_full") or d.get("result_preview") or "")
            if d.get("is_error"):
                b["verdict"] = "fail"
            elif re.search(r"\d+%\s+tests passed|\bpassed\b|\bPASS\b|Build succeeded", text):
                b["verdict"] = "pass"
            elif re.search(r"\bFAILED\b|\berror\b|tests? failed", text, re.I):
                b["verdict"] = "fail"
            m = re.search(r"\d+%\s+tests passed[^\n]*", text)
            if m:
                b["summary"] = m.group(0)[:80]
            builds.append(b)
    builds.extend(pending)

    # result / handoffs
    result_ev = next((e for e in reversed(evs) if e.type.value == "run.result"), None)
    result = result_ev.data if result_ev else (task.artifacts.get("result") if task.artifacts else None)
    handoffs = (result or {}).get("handoffs", 0)

    # merge: from the merges history (exact via task_id, else newest finished <ticket>: run)
    merge = None
    files_changed = []
    if merges is not None:
        try:
            for r in merges.history(limit=200):
                if r.get("task_id") == task.id or (ticket and r.get("ticket") == ticket and r.get("result")):
                    full = (r.get("result") or {}).get("commit")
                    merge = {"commit": (full or "")[:12], "full": full,
                             "how": (r.get("result") or {}).get("how") or r.get("how"),
                             "decision": r.get("how"), "at": r.get("finished"),
                             "gate": r.get("gate"), "history_id": r.get("id")}
                    if full:
                        files_changed = _numstat(workdir, full)
                    break
        except Exception:
            pass

    if not files_changed:
        seen = {}
        for e in evs:
            if e.type.value == "agent.tool_called" and (e.data or {}).get("tool") in ("Edit", "Write", "NotebookEdit"):
                inp = str((e.data or {}).get("input_full") or (e.data or {}).get("input") or "")
                m = re.search(r'"file_path"\s*:\s*"([^"]+)"', inp) or re.search(r'"notebook_path"\s*:\s*"([^"]+)"', inp)
                if m:
                    p = m.group(1).replace("\\", "/").rsplit("/", 1)[-1]
                    seen[p] = seen.get(p, 0) + 1
        files_changed = [{"path": p, "edits": n} for p, n in seen.items()]

    # checks / verify / security / done_gate / stuck
    checks = next((e.data for e in reversed(evs) if e.type.value == "checks.finished"), None)
    verify = None
    if merges is not None:
        mv = (merges.state or {}).get("last_verify")
        if mv and merge and (mv.get("commit") or "")[:8] and merge.get("full", "").startswith(mv.get("commit", "")[:8]):
            verify = mv
        elif merge and merge.get("history_id"):
            hg = merges.history_get(merge["history_id"]) or {}
            verify = hg.get("verify")
    sec_ev = next((e.data for e in reversed(evs) if e.type.value == "security.triggered"), None)
    security = None
    if sec_ev:
        security = {"required": sec_ev.get("required"), "paths": sec_ev.get("paths", []),
                    "passed": sec_ev.get("ledger_pass")}
    dg_evs = [e.data for e in evs if e.type.value == "done_gate.decision"]
    done_gate = None
    if dg_evs:
        blocks = sum(1 for d in dg_evs if d.get("decision") == "block")
        done_gate = {"blocks": blocks, "reasons": [d.get("reason") for d in dg_evs if d.get("decision") == "block"],
                     "decisions": len(dg_evs)}
    stuck = next((e.data for e in reversed(evs) if e.type.value == "run.stuck"), None)

    # needs human for this task's ticket
    needs = []
    try:
        from .needs_human import NeedsHuman
        for c in NeedsHuman(log, workdir).scan(include_all=True):
            if c.get("ticket") == ticket or c.get("task_id") == task.id:
                needs.append(c)
    except Exception:
        pass

    # weakened-test findings on the branch (best-effort; empty when off / no branch) — v0.62.1: testguard
    integrity_findings = []
    try:
        from . import testguard as _tg
        if _tg.settings(workdir) != "off" and merge and merge.get("full"):
            integrity_findings = [{"kind": "test", "file": "", "detail": x} for x in _tg.check(workdir, merge["full"])]
    except Exception:
        pass

    outcome = (result or {}).get("outcome") or task.status.value
    return {
        "integrity": integrity_findings,
        "task_id": task.id, "title": task.title, "ticket": ticket, "epic": epic,
        "outcome": outcome, "status": task.status.value,
        "started": task.created_at, "ended": evs[-1].ts if evs else task.created_at,
        "minutes": minutes, "cost_usd": cost, "cost_est": cost_est,
        "tokens_in": tokens_in, "tokens_out": tokens_out,
        "startup_tokens": startup_tokens, "startup_s": startup_s,
        "agents": agents_list, "subagents": subagents, "builds": builds,
        "files_changed": files_changed, "merge": merge, "checks": checks, "verify": verify,
        "security": security, "done_gate": done_gate, "stuck": stuck,
        "handoffs": handoffs, "result": result, "needs_human": needs,
    }


def _numstat(workdir: Path, commit: str) -> list[dict]:
    try:
        r = _bounded(["git", "-C", str(workdir), "diff", "--numstat", f"{commit}^1", commit],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return []
        out = []
        for ln in r.stdout.splitlines():
            cols = ln.split("\t")
            if len(cols) == 3:
                out.append({"path": cols[2],
                            "added": int(cols[0]) if cols[0].isdigit() else 0,
                            "deleted": int(cols[1]) if cols[1].isdigit() else 0})
        return out
    except Exception:
        return []


def to_markdown(r: dict) -> str:
    L = [f"# Run report — {r['ticket'] or r['title']}", ""]
    L.append(f"- Outcome: **{r['outcome']}**  ·  task `{r['task_id']}`  ·  status {r['status']}")
    if r["epic"]:
        L.append(f"- Epic: {r['epic']}")
    L.append(f"- Time: {r['minutes']} min  ·  cost ${r['cost_usd']} (est ${r['cost_est']})")
    L.append(f"- Tokens: {r['tokens_in']} in / {r['tokens_out']} out"
             + (f"  ·  startup {r['startup_tokens']}" if r.get("startup_tokens") is not None else ""))
    if r.get("handoffs"):
        L.append(f"- Handoffs: {r['handoffs']}")
    if r.get("merge"):
        m = r["merge"]
        L.append(f"- Merge: {m.get('commit')} ({m.get('how')})")
    if r.get("result"):
        res = r["result"]
        L += ["", "## Result", res.get("summary", "") or "(no summary)"]
        if res.get("next"):
            L.append(f"NEXT: {res['next']}")
    if r["agents"]:
        L += ["", "## Agents"]
        for a in r["agents"]:
            tools = a.get("tools") or {}
            tally = " · ".join(f"{k} {v}" for k, v in list(tools.items())[:6]) or "none"
            c = a.get("cache") or {}
            cache = (f" · cache {c.get('hit_pct', 0)}% hit ({c.get('read', 0)} read / "
                     f"{c.get('write', 0)} write" + (", cold" if c.get("cold") else "") + ")") if c else ""
            L.append(f"- {a.get('agent')} ({a.get('model','?')}): {a.get('turns',0)} turns, "
                     f"{a.get('tokens_out',0)} out tok, ${a.get('cost_est',0)} — {tally}{cache}")
    if r["builds"]:
        L += ["", "## Builds / tests"]
        for b in r["builds"]:
            mark = {"pass": "✓", "fail": "✗"}.get(b["verdict"], "?")
            L.append(f"- {mark} {b.get('agent')}: `{b['command']}` {b.get('summary','')}")
    if r.get("checks"):
        L += ["", "## Pre-merge checks"]
        for i in r["checks"].get("items", []):
            L.append(f"- {'✓' if i.get('ok') else '✗'} {i.get('name')} ({i.get('summary','')})")
    if r.get("security"):
        s = r["security"]
        L += ["", f"## Security: {'triggered by ' + ', '.join(s.get('paths') or []) if s.get('required') else 'skipped (no matching paths)'}"
              + (f" — pass recorded" if s.get("passed") else "")]
    if r.get("done_gate"):
        L += ["", f"## Done-gate: {r['done_gate']['blocks']} block(s)"]
        for reason in r["done_gate"].get("reasons", []):
            L.append(f"- {reason}")
    if r.get("stuck"):
        L += ["", f"## Stuck: {r['stuck'].get('reason')}"]
    if r.get("needs_human"):
        L += ["", "## NEEDS HUMAN"]
        for c in r["needs_human"]:
            L.append(f"- {c['question']}" + (f" — answered: {c['answer']}" if c.get("answer") else ""))
    return "\n".join(L) + "\n"


# --- metrics ---

def ticket_metrics(log, workdir: Path, days: int = 14) -> dict:
    from .config_file import report_settings
    baselines = report_settings(workdir)["baselines"]
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    tasks = [t for t in log.list_tasks(limit=1000) if t.created_at >= cutoff]
    by_ticket: dict[str, dict] = {}
    for t in tasks:
        ticket = _ticket_of(t.title)
        if not ticket:
            continue
        r = build(log, workdir, t)
        g = by_ticket.setdefault(ticket, {"ticket": ticket, "epic": r["epic"], "runs": 0,
                                          "handoffs": 0, "gate_blocks": 0, "cost_usd": 0.0,
                                          "cost_est": 0.0, "tokens_in": 0, "tokens_out": 0,
                                          "startup_tokens_sum": 0, "startup_n": 0, "minutes": 0.0,
                                          "outcome": r["outcome"], "first_start": t.created_at,
                                          "last_end": r["ended"], "tasks": []})
        g["runs"] += 1
        g["handoffs"] = max(g["handoffs"], r["handoffs"])
        g["gate_blocks"] += (r["done_gate"] or {}).get("blocks", 0)
        g["cost_usd"] += r["cost_usd"] or 0.0
        g["cost_est"] += r["cost_est"] or 0.0
        g["tokens_in"] += r["tokens_in"]
        g["tokens_out"] += r["tokens_out"]
        if r.get("startup_tokens"):
            g["startup_tokens_sum"] += r["startup_tokens"]
            g["startup_n"] += 1
        g["minutes"] += r["minutes"]
        g["outcome"] = r["outcome"]
        g["last_end"] = r["ended"]
        g["tasks"].append(t.id)
    out = []
    for g in by_ticket.values():
        g["startup_tokens_avg"] = round(g.pop("startup_tokens_sum") / g["startup_n"]) if g["startup_n"] else None
        g.pop("startup_n")
        g["cost_usd"] = round(g["cost_usd"], 4)
        g["cost_est"] = round(g["cost_est"], 4)
        out.append(g)
    out.sort(key=lambda g: g["last_end"], reverse=True)
    return {"days": days, "tickets": out, "baselines": baselines}


def summary_metrics(log, workdir: Path, days: int = 14) -> dict:
    from .config_file import report_settings
    baselines = report_settings(workdir)["baselines"]
    tm = ticket_metrics(log, workdir, days)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    trend_map: dict[str, dict] = {}
    startup_vals = []
    for t in log.list_tasks(limit=2000):
        day = t.created_at[:10]
        if day < (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d"):
            continue
        r = build(log, workdir, t)
        d = trend_map.setdefault(day, {"day": day, "cost_usd": 0.0, "runs": 0,
                                       "startup_sum": 0, "startup_n": 0, "handoffs": 0})
        d["cost_usd"] += r["cost_usd"] or 0.0
        d["runs"] += 1
        d["handoffs"] += r["handoffs"]
        if r.get("startup_tokens"):
            d["startup_sum"] += r["startup_tokens"]
            d["startup_n"] += 1
            startup_vals.append(r["startup_tokens"])
    trend = []
    for day in sorted(trend_map):
        d = trend_map[day]
        trend.append({"day": day, "cost_usd": round(d["cost_usd"], 4), "runs": d["runs"],
                      "startup_tokens_avg": round(d["startup_sum"] / d["startup_n"]) if d["startup_n"] else None,
                      "handoffs": d["handoffs"]})
    today_row = next((d for d in trend if d["day"] == today), {"cost_usd": 0.0, "runs": 0})
    # epics
    epics = []
    try:
        from .backlog import load_backlog
        bl = load_backlog(workdir / "BACKLOG.md")
        for t in bl.tickets:
            if t.derived:
                done = sum(1 for s in bl.tickets if s.parent == t.id and s.status == "done")
                total = len(t.slices)
                cost = sum(g["cost_usd"] for g in tm["tickets"] if g["epic"] == t.id)
                epics.append({"epic": t.id, "title": t.title, "status": bl.derived_status(t),
                              "slices_done": done, "slices_total": total, "cost_usd": round(cost, 4)})
    except Exception:
        pass
    # v0.16: cost per ACCEPTED slice — the dashboard's lead figure. Accepted = the ticket's last run
    # ended COMPLETE (post-merge-verify survival is folded in once the verify ledger lands). Two
    # 7-day windows so the delta has a stated window ("vs the prior 7 days").
    def _window(start: str, end: str) -> dict:
        rows = [g for g in tm["tickets"] if start <= (g.get("last_end") or "") < end]
        acc = [g for g in rows if str(g.get("outcome", "")).upper() == "COMPLETE"]
        cost = sum((g["cost_usd"] or g.get("cost_est") or 0.0) for g in acc)
        return {"n": len(acc), "cost_usd": round(cost, 4), "per_slice": round(cost / len(acc), 4) if acc else None,
                "handoffs": sum(g["handoffs"] for g in acc), "attempted": len(rows)}
    now = datetime.now(timezone.utc)
    cur = _window((now - timedelta(days=7)).isoformat(), now.isoformat())
    prev = _window((now - timedelta(days=14)).isoformat(), (now - timedelta(days=7)).isoformat())
    delta = None
    if cur["per_slice"] is not None and prev["per_slice"]:
        delta = round(100 * (cur["per_slice"] - prev["per_slice"]) / prev["per_slice"], 1)
    accepted = {"window_days": 7, **cur, "prev_per_slice": prev["per_slice"], "prev_n": prev["n"], "delta_pct": delta}
    return {"days": days, "today": {"cost_usd": today_row["cost_usd"], "runs": today_row["runs"]},
            "trend": trend, "epics": epics, "baselines": baselines,
            "tickets_total": len(tm["tickets"]), "accepted": accepted,
            "startup_tokens_avg": round(sum(startup_vals) / len(startup_vals)) if startup_vals else None}


def hub(log, workdir: Path) -> dict:
    """v0.56 dashboard hub: spend per 5 minutes over the last hour (burn) and cost per accepted slice per day over
    the last 7 days — the two bar charts of the quality & cost card. Priced from logged turns, never estimated."""
    from .model_routing import turn_cost
    now = datetime.now(timezone.utc)
    t0 = now - timedelta(minutes=60)
    burn = [0.0] * 12
    n = lambda d, k: int(d.get(k) or 0)
    try:
        for e in log.events_of_type_since(["agent.turn"], t0.isoformat(), limit=50000):
            try:
                ts = datetime.fromisoformat(str(e.ts).replace("Z", "+00:00"))
            except ValueError:
                continue
            i = int((ts - t0).total_seconds() // 300)
            if 0 <= i < 12:
                d = e.data or {}
                burn[i] += turn_cost(str(d.get("model") or ""), n(d, "in"), n(d, "out"), n(d, "cr"), n(d, "cw"), n(d, "c1h"), n(d, "c5m"))
    except Exception:
        pass
    days = []
    try:
        tm = ticket_metrics(log, workdir, 8)
        for k in range(6, -1, -1):
            day = (now - timedelta(days=k)).strftime("%Y-%m-%d")
            acc = [g for g in tm["tickets"] if (g.get("last_end") or "")[:10] == day and str(g.get("outcome", "")).upper() == "COMPLETE"]
            cost = sum((g["cost_usd"] or g.get("cost_est") or 0.0) for g in acc)
            days.append({"day": day, "n": len(acc), "cost_usd": round(cost, 4), "per_slice": round(cost / len(acc), 4) if acc else None})
    except Exception:
        pass
    return {"burn_5min": [round(x, 4) for x in burn], "burn_window_min": 60, "accepted_daily": days}
