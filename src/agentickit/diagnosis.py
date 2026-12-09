"""v0.24 auto-diagnosis of a bad run (method adapted from obra/superpowers `diagnosing-superpowers`, MIT).

When a ticket run fails, hands off, is blocked, or costs more than the project's p90, the kit builds a
compact case file from the run's own events (no transcript reading by the model) and asks one tool-less
model call (Sonnet·medium by default) to analyse four dimensions:

  stumbles        where the run stopped going forward (failed tools, guard blocks, retries, errors)
  repeated work   the same file read / command run / question asked more than once
  plan adherence  the slice's acceptance items vs what the run actually did
  cost and time   which agent and which stretch spent the money and the minutes

Output: `.brain/diagnosis/<ticket>-<task>.md` (≤ 400 words), a `run.diagnosis` event with the one-line
root cause, and — for a handoff/failure — the "next run" fixes appended to the ticket's brief so the
next run starts from them. Best effort: any failure is logged and ignored.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

DIM_PROMPT = """You diagnose one autonomous coding run that went badly, from its event log below. Be concrete and
evidence-based: cite the event numbers [#n]. No preamble.

Write markdown with exactly these sections, ≤ 400 words in total:
## Stumbles — where the run stopped going forward and why
## Repeated work — reads, commands or questions done more than once (with counts)
## Plan adherence — each acceptance item: done / not done / not attempted, and anything done that wasn't asked
## Cost and time — which agent / stretch spent the money and the minutes, and what was avoidable
## Next run — at most 5 bullets the NEXT run on this ticket must do differently (specific files, commands, decisions)
Last line exactly: ROOT: <one sentence root cause>
"""


def _t(ts: str) -> float:
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except Exception:
        return 0.0


def build_case(log, task_id: str, ticket: str = "", task_items: list | None = None, limit_chars: int = 24000) -> str:
    """The run as a numbered, compressed event list plus summary counters."""
    evs = log.events_for_task(task_id)
    if not evs:
        return ""
    t0 = _t(evs[0].ts)
    lines: list[str] = []
    keys: Counter = Counter()
    cost_by_agent: Counter = Counter()
    fails = blocks = turns = 0
    outcome = {}
    for i, e in enumerate(evs):
        typ = e.type.value if hasattr(e.type, "value") else str(e.type)
        d = e.data or {}
        a = e.agent or "manager"
        m = int((_t(e.ts) - t0) / 60)
        if typ == "agent.tool_called":
            inp = d.get("input")
            key = str(inp.get("file_path") or inp.get("command") or inp.get("pattern") or inp.get("description") or "")[:90] \
                if isinstance(inp, dict) else str(inp or "")[:90]
            keys[(a, d.get("tool"), key)] += 1
            lines.append(f"[#{i}] +{m}m {a}: {d.get('tool')} {key}")
        elif typ == "agent.tool_failed":
            fails += 1
            lines.append(f"[#{i}] +{m}m {a}: FAILED {d.get('tool')} {str(d.get('detail') or d.get('error') or '')[:140]}")
        elif typ == "guard.blocked":
            blocks += 1
            lines.append(f"[#{i}] +{m}m {a}: GUARD BLOCKED {d.get('tool')} — {str(d.get('reason') or '')[:120]}")
        elif typ == "agent.spawned":
            lines.append(f"[#{i}] +{m}m {d.get('phase') or 'subagent'} {d.get('agent_type') or a}")
        elif typ == "agent.thought" and d.get("text"):
            txt = re.sub(r"\s+", " ", str(d["text"]))[:200]
            lines.append(f"[#{i}] +{m}m {a} says: {txt}")
        elif typ == "agent.turn":
            turns += 1
            try:
                from .model_routing import turn_cost
                cost_by_agent[a] += turn_cost(d.get("model") or "", d.get("in", 0), d.get("out", 0), d.get("cr", 0), d.get("cw", 0),
                                              d.get("c1h", 0), d.get("c5m", 0))
            except Exception:
                pass
        elif typ in ("context.compact", "run.stuck", "done_gate.decision", "context.guard", "router.decided"):
            lines.append(f"[#{i}] +{m}m {typ} {json.dumps(d)[:160]}")
        elif typ == "run.result":
            outcome = d
            lines.append(f"[#{i}] +{m}m RESULT {json.dumps(d)[:300]}")
    dur = int((_t(evs[-1].ts) - t0) / 60)
    rep = [f"{n}× {a} {tool} {k}" for (a, tool, k), n in keys.most_common(12) if n > 1]
    head = [f"Ticket: {ticket or '-'}  task: {task_id}  duration: {dur} min  turns: {turns}",
            f"Outcome: {outcome.get('outcome') or outcome.get('status') or '?'}  reason: {str(outcome.get('reason') or '')[:200]}",
            f"Failed tool calls: {fails}  guard blocks: {blocks}",
            "Estimated cost by agent: " + ", ".join(f"{a} ${c:.2f}" for a, c in cost_by_agent.most_common()),
            "Repeated calls: " + ("; ".join(rep) if rep else "none")]
    if task_items:
        head.append("Acceptance items: " + "; ".join(f"{it.get('id')}: {str(it.get('text'))[:80]} [passes={it.get('passes')}]"
                                                   for it in task_items[:10]))
    body = "\n".join(lines)
    if len(body) > limit_chars:   # keep the start and the end — where runs go wrong
        half = limit_chars // 2
        body = body[:half] + "\n… (middle trimmed) …\n" + body[-half:]
    return "\n".join(head) + "\n\nEvents:\n" + body


def should_diagnose(outcome: str, cost: float, p90: float | None, cfg: dict) -> str:
    """'' or the reason this run gets a diagnosis."""
    if not cfg.get("enabled", True):
        return ""
    o = (outcome or "").lower()
    if o in ("failed", "handoff", "blocked", "stuck", "killed"):
        return o
    if p90 and cost > p90 and cost >= float(cfg.get("min_cost_usd", 0.5)):
        return f"cost ${cost:.2f} > p90 ${p90:.2f}"
    return ""


def p90_cost(log, limit: int = 60) -> float | None:
    try:
        evs = log.events_of_type_since(["usage.recorded"], "1970-01-01T00:00:00+00:00")[-limit:]
    except Exception:
        return None
    costs = sorted(float((e.data or {}).get("cost_usd") or 0) for e in evs if (e.data or {}).get("cost_usd"))
    if len(costs) < 10:
        return None
    return costs[int(0.9 * (len(costs) - 1))]


def run(workdir: Path, log, task_id: str, ticket: str, why: str, cfg: dict, task_items: list | None = None,
        call=None) -> dict | None:
    """Blocking (call via to_thread). Writes the report; returns {path, root, why} or None."""
    try:   # v0.70.2: a routing rule (sovereign ticket, local-only) keeps the run's events off the hosted model
        from . import ext as _ext
        if call is None and not _ext.call("providers.hosted_ok", Path(workdir), ticket or "", default=True):
            return None
    except Exception:
        return None
    case = build_case(log, task_id, ticket, task_items)
    if not case:
        return None
    from . import summaries as SM
    model = str(cfg.get("model") or "sonnet")
    effort = str(cfg.get("effort") or "medium")
    try:   # v0.80.42 (BUGS-T10) the ledger fact, so the diagnosis can't invent another ledger file
        from .donegate import ledger_fact as _lf, correct_stray_advice as _csa
        fact = _lf(workdir, ticket) + "\n"
    except Exception:
        fact, _csa = "", None
    prompt = DIM_PROMPT + f"\n{fact}Why this run is being diagnosed: {why}\n\n" + case
    if call is None:   # v0.80.21: follows the project's side route — never Claude in a project that runs without it
        text = SM.once(workdir, prompt, model=model, effort=effort, timeout=float(cfg.get("timeout_s", 240)))
    else:
        text = call(prompt, model=model, effort=effort, timeout=float(cfg.get("timeout_s", 240)))
    if not text:
        return None
    if _csa is not None:
        text = _csa(text, workdir, ticket)
    root = ""
    m = re.search(r"^ROOT:\s*(.+)$", text, re.M)
    if m:
        root = m.group(1).strip()[:300]
    d = Path(workdir) / ".brain" / "diagnosis"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{ticket or 'run'}-{task_id}.md"
    p.write_text(f"# Diagnosis — {ticket or task_id} ({why})\n\n{text.strip()}\n", encoding="utf-8")
    nxt = ""
    m2 = re.search(r"## Next run[^\n]*\n(.*?)(?=\n## |\nROOT:|\Z)", text, re.S)
    if m2:
        nxt = m2.group(1).strip()
        if _csa is not None:   # the brief gets these bullets on their own: the correction goes with them
            nxt = _csa(nxt, workdir, ticket).strip()
    return {"path": p.relative_to(workdir).as_posix(), "root": root, "why": why, "next": nxt[:1500]}


def append_to_brief(workdir: Path, brief_dir: str, ticket: str, diag: dict) -> None:
    """Put the 'next run' bullets where the next run's ticket package will read them."""
    if not ticket or not diag.get("next"):
        return
    p = Path(workdir) / brief_dir / f"{ticket}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    old = re.sub(r"\n## Diagnosis of the previous run.*?(?=\n## |\Z)", "", old, flags=re.S)
    p.write_text(old.rstrip() + f"\n\n## Diagnosis of the previous run ({diag['path']})\n{diag['next']}\n", encoding="utf-8")
