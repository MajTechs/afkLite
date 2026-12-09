"""v0.83.0 attention metric: as the agents get better, your time is what runs out — so the board shows it.

A touch is something only you did: answering a NEEDS YOU card or an escalation, approving a handoff, approving a merge
by hand (a merge the kit approved on its own isn't one). The headline is touches per merged ticket over the last 7
days, with the 7 days before for the trend. No model; read from the event log.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

FEATURE = "attention"
TOUCH_TYPES = ("needs_human.answered", "escalation.answered", "handoff.approved")


def compute(events, today: date | None = None, days: int = 7) -> dict:
    """events: iterable of objects with .type (str or enum), .ts (ISO str), .data (dict)."""
    today = today or datetime.now(timezone.utc).date()
    lo_now = (today - timedelta(days=days - 1)).isoformat()
    lo_prev = (today - timedelta(days=2 * days - 1)).isoformat()
    auto, completed = set(), {}
    touches = {"now": {"answers": 0, "merges": 0, "handoffs": 0}, "prev": {"answers": 0, "merges": 0, "handoffs": 0}}
    merged = {"now": set(), "prev": set()}
    for e in events:
        t = getattr(e.type, "value", e.type)
        d = (e.ts or "")[:10]
        if d < lo_prev:
            continue
        win = "now" if d >= lo_now else "prev"
        data = e.data or {}
        if t == "merge.auto_approved":
            auto.add(data.get("gate"))
        elif t == "merge.completed":
            completed[data.get("gate")] = (win, data.get("ticket") or data.get("gate"))
        elif t in TOUCH_TYPES:
            touches[win]["handoffs" if t == "handoff.approved" else "answers"] += 1
    for gid, (win, ticket) in completed.items():
        merged[win].add(ticket)
        if gid not in auto:
            touches[win]["merges"] += 1

    def per(w):
        n, m = sum(touches[w].values()), len(merged[w])
        return round(n / m, 2) if m else None

    return {"days": days, "merged": len(merged["now"]), "touches": sum(touches["now"].values()), "by_kind": touches["now"],
            "per_ticket": per("now"), "prev_per_ticket": per("prev"), "prev_merged": len(merged["prev"])}


SERVICES: dict = {}
SETTINGS: list = []
