"""v0.24 derived run status (idea from Orchestrator.inc: never store status — derive it from facts).

One function, one precedence order, used by /api/fleet (and later by the redesigned dashboard), so a
card's lane and its status line can't disagree:

  blocked      a permission prompt is waiting on you            (hook-set `blocked`)
  needs_you    an open NEEDS YOU card belongs to this run/ticket
  stuck        the stuck detector flagged it
  merging      the kit merge gate or merge checks are running
  checks       pre-merge checks are running
  reviewing    a review-type subagent is the active stage
  working      tools / turns in the last 5 minutes
  quiet        no event for 5–15 minutes (thinking, or a long tool)
  no_signal    no event for > 15 minutes
"""
from __future__ import annotations

import time

REVIEW_AGENTS = {"reviewer", "ux-reviewer", "security-auditor", "qa", "epic-reviewer"}
ORDER = ["blocked", "needs_you", "stuck", "merging", "checks", "reviewing", "working", "quiet", "no_signal"]


def derive(run: dict, open_cards: list[dict] | None = None, now: float | None = None) -> dict:
    now = now or time.time()
    tid = run.get("task_id", "")
    ticket = run.get("current_ticket") or ((run.get("slice") or {}).get("ticket")) or ""
    silent = now - float(run.get("last_event") or now)
    agent = run.get("current_agent") or "manager"
    b = run.get("blocked")
    if b:
        return {"key": "blocked", "label": "waiting for your permission", "detail": b.get("detail", ""), "card": b.get("card", "")}
    for c in open_cards or []:
        if (c.get("task_id") and c["task_id"] == tid) or (ticket and c.get("ticket") == ticket):
            return {"key": "needs_you", "label": "needs your answer", "detail": str(c.get("question") or "")[:160], "card": c.get("id", "")}
    if run.get("self_stuck"):
        return {"key": "stuck", "label": f"{agent} reports stuck", "detail": str(run["self_stuck"])[:160]}
    if run.get("stuck"):
        st = run["stuck"]
        return {"key": "stuck", "label": "stuck", "detail": str(st.get("reason") if isinstance(st, dict) else st)[:160]}
    ck = run.get("checks")
    if isinstance(ck, dict) and ck.get("state") == "running":
        running = [i.get("name", "") for i in ck.get("items") or [] if i.get("state") == "running"]
        return {"key": "checks", "label": "pre-merge checks", "detail": ", ".join(running)[:120]}
    if run.get("merging"):
        return {"key": "merging", "label": "merging", "detail": str(run.get("merging"))[:120]}
    if agent == "git-agent":
        return {"key": "merging", "label": "merging", "detail": "git-agent"}
    if agent in REVIEW_AGENTS:
        return {"key": "reviewing", "label": f"{agent} reviewing", "detail": run.get("current_tool") or ""}
    if silent > 900:
        return {"key": "no_signal", "label": f"no signal for {int(silent // 60)} min", "detail": agent}
    if silent > 300:
        return {"key": "quiet", "label": f"{agent} quiet for {int(silent // 60)} min", "detail": run.get("current_tool") or ""}
    return {"key": "working", "label": f"{agent} working", "detail": run.get("current_tool") or ""}
