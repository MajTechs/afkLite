"""v0.80.18: work the kit does for a ticket after its agent run ended — the tests on the merged result, the merge
itself — so the fleet shows it. Before, such a ticket sat in the board's "running" column with no fleet card.

begin(key, ticket, what) / end(key) around the work; rows() gives fleet-shaped rows for /api/fleet.
"""
from __future__ import annotations

import threading
import time

_LOCK = threading.Lock()
_WORK: dict[str, dict] = {}


def begin(key: str, ticket: str, what: str, workdir: str = "") -> None:
    if not key:
        return
    with _LOCK:
        _WORK[key] = {"key": key, "ticket": ticket or "", "what": what, "workdir": str(workdir or ""), "since": time.time()}


def end(key: str) -> None:
    with _LOCK:
        _WORK.pop(key, None)


def active(workdir: str = "") -> list[dict]:
    with _LOCK:
        items = list(_WORK.values())
    w = str(workdir or "").lower().rstrip("\\/")
    return [x for x in items if not w or not x["workdir"] or x["workdir"].lower().rstrip("\\/") == w]


def rows(workdir: str = "", skip_tickets: set | None = None) -> list[dict]:
    """Fleet rows for kit work on tickets that have no live run (a live run already shows its own post-run phase)."""
    now = time.time()
    out = []
    for x in active(workdir):
        if x["ticket"] and x["ticket"] in (skip_tickets or set()):
            continue
        el = int(now - x["since"])
        out.append({"task_id": f"kit:{x['key']}", "current_ticket": x["ticket"], "current_agent": "kit", "current_tool": x["what"],
                    "post_run": True, "kit_work": True, "phase": x["what"], "started": x["since"], "elapsed_s": el,
                    "idle_s": 0, "agents": {}, "active": ["kit"], "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
                    "in_flight": {"agent": "kit", "tool": x["what"], "detail": "", "running_s": el, "count": 1},
                    "summary": {"text": f"kit: {x['what']} ({el // 60} min {el % 60} s) — no agent, no tokens"}})
    return out
