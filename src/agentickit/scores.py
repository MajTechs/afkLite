"""v0.18 scores + eval cases (Langfuse scores, LangSmith "save run as dataset").

A **score** is one human verdict on a run that landed: 👍 / 👎 plus a note, stored next to the
automatic signals the kit already had for that run (checks, repairs/handoffs, done-gate blocks,
guard blocks, tool errors, cost, tokens). Appended to `.agentickit/scores.jsonl`. These feed the
catch-rate-per-role metric (#8): a 👎 on a run whose reviewer said COMPLETE is a missed catch.

An **eval case** is the run frozen as a replayable spec: the ticket (title, acceptance detail,
epic, deps), the brief the manager got, module / tier, the accepted result block, the cost and
tokens it took, the score, and the transcript path when the hooks recorded one. Written to
`.agentickit/evals/<ticket>-<task8>.json`. `AgenticKit eval` (#15) replays these against a kit
change and compares outcome, cost and catch rate. Saving is one click; nothing is sent anywhere.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCORES = ".agentickit/scores.jsonl"
EVALS = ".agentickit/evals"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ticket_of(title: str) -> str:
    from .ticketid import ticket_of   # v0.77.6 the one rule
    return ticket_of(title)


def auto_signals(log, task_id: str) -> dict[str, Any]:
    """What the kit already knows about a finished run, from its events."""
    out = {"checks_ok": None, "handoffs": 0, "done_gate_blocks": 0, "guard_blocks": 0, "tool_errors": 0,
           "compactions": 0, "cost_usd": None, "tokens_in": None, "tokens_out": None, "outcome": None, "stuck": False}
    for e in log.events_for_task(task_id):
        t = e.type.value if hasattr(e.type, "value") else str(e.type); d = e.data or {}
        if t == "handoff.requested":
            out["handoffs"] += 1
        elif t == "checks.finished":
            out["checks_ok"] = bool(d.get("ok", d.get("passed", True)))
        elif t == "done_gate.decision" and d.get("decision") in ("block", "blocked", "reject"):
            out["done_gate_blocks"] += 1
        elif t == "guard.blocked":
            out["guard_blocks"] += 1
        elif t in ("agent.tool_failed",) or (t == "agent.tool_result" and d.get("is_error")):
            out["tool_errors"] += 1
        elif t == "context.compact" and d.get("phase") == "post":
            out["compactions"] += 1
        elif t == "run.stuck":
            out["stuck"] = True
        elif t == "usage.recorded":
            out["cost_usd"] = d.get("cost_usd", out["cost_usd"]); out["tokens_in"] = d.get("tokens_in"); out["tokens_out"] = d.get("tokens_out")
            out["done_gate_blocks"] = max(out["done_gate_blocks"], int(d.get("done_gate_blocks") or 0))
        elif t == "run.result":
            out["outcome"] = d.get("outcome") or d.get("status")
    return out


def add_score(workdir: Path, log, task_id: str, score: int, note: str = "", by: str = "dashboard") -> dict:
    t = log.get_task(task_id)
    if t is None:
        raise KeyError("unknown task")
    rec = {"at": _now(), "task_id": task_id, "ticket": _ticket_of(t.title), "title": t.title, "module": t.module,
           "score": 1 if score > 0 else -1, "note": (note or "").strip()[:500], "by": by, "auto": auto_signals(log, task_id)}
    p = workdir / SCORES
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def list_scores(workdir: Path, limit: int = 500) -> list[dict]:
    p = workdir / SCORES
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out[-limit:]


def score_for(workdir: Path, task_id: str) -> dict | None:
    last = None
    for r in list_scores(workdir):
        if r.get("task_id") == task_id:
            last = r
    return last


def catch_rate(workdir: Path) -> dict:
    """Per role: how often a human 👎 landed on a run the role had passed. Reviewer passes = runs that
    reached COMPLETE; qa passes = checks_ok; a 👎 on either is a miss. Small numbers; honest about it."""
    rows = list_scores(workdir)
    roles = {"reviewer": {"passed": 0, "missed": 0}, "qa": {"passed": 0, "missed": 0}, "done_gate": {"passed": 0, "missed": 0}}
    for r in rows:
        a = r.get("auto") or {}
        bad = r.get("score", 0) < 0
        if (a.get("outcome") or "").upper() == "COMPLETE":
            roles["reviewer"]["passed"] += 1; roles["reviewer"]["missed"] += int(bad)
        if a.get("checks_ok"):
            roles["qa"]["passed"] += 1; roles["qa"]["missed"] += int(bad)
        if a.get("outcome") and not a.get("done_gate_blocks"):   # only runs where a gate actually ran
            roles["done_gate"]["passed"] += 1; roles["done_gate"]["missed"] += int(bad)
    for v in roles.values():
        v["catch_rate"] = round(100 * (1 - v["missed"] / v["passed"]), 1) if v["passed"] else None
    return {"n": len(rows), "up": sum(1 for r in rows if r.get("score", 0) > 0), "down": sum(1 for r in rows if r.get("score", 0) < 0), "roles": roles}


def save_eval(workdir: Path, log, task_id: str, backlog_path: Path | None = None) -> dict:
    from .backlog import load_backlog
    t = log.get_task(task_id)
    if t is None:
        raise KeyError("unknown task")
    ticket = _ticket_of(t.title)
    tk = None
    try:
        tk = load_backlog(backlog_path or (workdir / "BACKLOG.md")).get(ticket) if ticket else None
    except Exception:
        tk = None
    auto = auto_signals(log, task_id)
    result = None; transcript = ""; brief = t.initial_prompt; router = None
    for e in log.events_for_task(task_id):
        typ = e.type.value if hasattr(e.type, "value") else str(e.type); d = e.data or {}
        if typ == "run.result":
            result = d
        elif typ == "hook.session" and d.get("transcript_path"):
            transcript = d["transcript_path"]
        elif typ == "task.completed" and d.get("replayed_from"):
            transcript = d["replayed_from"]
        elif typ == "router.decided":
            router = d                 # v0.21: tier · effort · source · shadow suggestion → #76 scores suggestion vs outcome
    tier = None
    if tk is not None:
        m = re.search(r"(^|\n)\s*tier\s*:\s*(full|standard|light)", tk.detail or "", re.I)
        tier = m.group(2).lower() if m else "full"
    case = {"version": 1, "saved_at": _now(), "task_id": task_id, "ticket": ticket, "title": t.title, "module": t.module, "tier": tier,
            "backlog": ({"title": tk.title, "status": tk.status, "epic": tk.epic, "deps": tk.deps, "detail": tk.detail} if tk is not None else None),
            "brief": brief, "result": result, "signals": auto, "score": score_for(workdir, task_id),
            "transcript_path": transcript, "artifacts": (t.artifacts or {}).get("result"), "router": router}
    d = workdir / EVALS
    d.mkdir(parents=True, exist_ok=True)
    name = f"{ticket or 'run'}-{task_id[:8]}.json".replace("/", "_")
    (d / name).write_text(json.dumps(case, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"path": str(d / name), "ticket": ticket, "task_id": task_id}


def list_evals(workdir: Path) -> list[dict]:
    d = workdir / EVALS
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        try:
            c = json.loads(p.read_text(encoding="utf-8"))
            out.append({"path": str(p), "ticket": c.get("ticket"), "title": c.get("title"), "task_id": c.get("task_id"), "saved_at": c.get("saved_at"),
                        "score": (c.get("score") or {}).get("score"), "cost_usd": (c.get("signals") or {}).get("cost_usd"), "outcome": (c.get("signals") or {}).get("outcome")})
        except Exception:
            continue
    return out
