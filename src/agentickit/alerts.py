"""v0.57.1 alerts inbox — every alert the kit raises stays here until you dismiss it (in the dashboard pop-up or the
ALERTS side panel). Kept by the daemon, so it survives reloads and shows in every browser.

Fed by the same events that drive notifications (notify.KINDS: question, gate, stuck, failed, alert, budget, merged),
whatever your notification settings are. The same (kind, ticket, title) within 60 s is folded into one alert with a
count. `.agentickit/alerts.json`, at most 500 kept; dismissed ones are dropped after 7 days.

v0.59: an alert clears itself once what it was about is settled — its NEEDS YOU card answered, dismissed or
cleared; its merge gate merged, rejected or abandoned; its stuck run ended; its failed ticket merged later. It is
not deleted: it moves to "resolved" with the reason. Informational ones (merged, budget) clear after 24 h.
"""
from __future__ import annotations
from .fsutil import replace as _fsreplace

import json
import os
import threading
import time
from pathlib import Path

PATH = ".agentickit/alerts.json"
_lock = threading.Lock()
MAX = 500
INFO_KINDS = ("merged", "budget", "report")
INFO_TTL_S = 24 * 3600


def _p(w: Path) -> Path:
    return Path(w) / PATH


def _load(w: Path) -> list[dict]:
    try:
        d = json.loads(_p(w).read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _save(w: Path, items: list[dict]) -> None:
    p = _p(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    _fsreplace(tmp, p)


def add(w: Path, kind: str, title: str, body: str = "", ticket: str = "", task_id: str = "", etype: str = "", ref: str = "") -> dict:
    now = time.time()
    with _lock:
        items = _load(w)
        for a in reversed(items[-50:]):
            if kind == "budget" and (a.get("body") or "").split(" window at ")[0] != (body or "").split(" window at ")[0]:
                continue                      # another plan window: its own notice
            if not a.get("dismissed") and a["kind"] == kind and a.get("ticket") == ticket and a["title"] == title and now - a["last"] < 60:
                a["count"] = int(a.get("count", 1)) + 1
                a["last"] = now
                a["body"] = body or a.get("body", "")
                if ref:
                    a["ref"] = ref
                _save(w, items)
                return a
        if kind == "budget" and " window at " in (body or ""):
            # v0.80.13: one open notice per plan window — a newer reading replaces the older one (they piled up: 60 %,
            # 82 %, 83 % of the same window, one per daemon restart)
            win = body.split(" window at ")[0]
            for x in items:
                if not x.get("dismissed") and x.get("kind") == "budget" and (x.get("body") or "").split(" window at ")[0] == win:
                    x["dismissed"] = now; x["resolved"] = "replaced by a newer reading"
        a = {"id": f"a{int(now * 1000)}{os.urandom(2).hex()}", "at": now, "last": now, "kind": kind, "title": title, "body": body,
             "ticket": ticket, "task_id": task_id, "etype": etype, "count": 1, "dismissed": None, "ref": ref}
        items.append(a)
        cut = now - 7 * 86400
        items = [x for x in items if not (x.get("dismissed") and x["dismissed"] < cut)][-MAX:]
        _save(w, items)
        return a


def open_alerts(w: Path) -> list[dict]:
    _expire_info(w)
    return [a for a in reversed(_load(w)) if not a.get("dismissed")]


def resolved_alerts(w: Path, n: int = 50) -> list[dict]:
    return [a for a in reversed(_load(w)) if a.get("dismissed")][:n]


def _expire_info(w: Path) -> int:
    now = time.time()
    n = 0
    with _lock:
        items = _load(w)
        for a in items:
            if not a.get("dismissed") and a.get("kind") in INFO_KINDS and now - float(a.get("last") or a.get("at") or now) > INFO_TTL_S:
                a["dismissed"] = now; a["resolved"] = "cleared after 24 h"; n += 1
        if n:
            _save(w, items)
    return n


def resolve(w: Path, reason: str, ref: str = "", ticket: str = "", kinds: tuple = (), task_id: str = "") -> int:
    """Close the open alerts this settles: by card id (`ref`), or by ticket / task for the given kinds."""
    if not (ref or ticket or task_id):
        return 0
    now = time.time()
    n = 0
    t = (ticket or "").strip().lower()
    with _lock:
        items = _load(w)
        for a in items:
            if a.get("dismissed"):
                continue
            hit = bool(ref) and a.get("ref") == ref
            if not hit and kinds and a.get("kind") in kinds:
                at = str(a.get("ticket") or "").strip().lower()
                hit = (bool(t) and (at == t or at.startswith(t + ":") or at.startswith(t + " "))) or (bool(task_id) and a.get("task_id") == task_id)
            if hit:
                a["dismissed"] = now; a["resolved"] = reason; n += 1
        if n:
            _save(w, items)
    return n


# events that settle alerts: (kinds, reason) — matched on the event's ticket / task
SETTLES = {
    "merge.completed": (("gate", "failed", "stuck"), "merged"),
    "merge.abandoned": (("gate",), "merge abandoned"),
    "handoff.approved": (("gate",), "approved"),
    "handoff.rejected": (("gate",), "rejected"),
    "task.completed": (("stuck",), "the run ended"),
    "task.failed": (("stuck",), "the run ended"),
    "task.cancelled": (("stuck",), "the run ended"),
    "queue.moving": (("stuck",), "running again"),      # v0.80.15 (task_id "stall")
    "queue.stalled": (("stuck",), "replaced by a newer notice"),   # one open "stopped" notice: the newer one replaces it
}


def settle_event(w: Path, etype: str, data: dict, task_id: str = "") -> int:
    s = SETTLES.get(etype)
    if not s:
        return 0
    d = data or {}
    if etype == "merge.completed":   # v0.80.1: a failed merge settles nothing — the gate / failed alert stays open
        from .mergeinfo import merge_landed
        if not merge_landed(d):
            return 0
    by = d.get("by") or d.get("who") or ""
    reason = s[1] + (f" by {by}" if by else "") + " " + time.strftime("%H:%M")
    return resolve(w, reason, ticket=str(d.get("ticket") or ""), kinds=s[0], task_id=task_id)


def dismiss(w: Path, ids: list[str] | None = None, everything: bool = False) -> int:
    now = time.time()
    n = 0
    with _lock:
        items = _load(w)
        for a in items:
            if not a.get("dismissed") and (everything or a["id"] in (ids or [])):
                a["dismissed"] = now
                n += 1
        if n:
            _save(w, items)
    return n


def from_event(w: Path, etype: str, data: dict, task_id: str = "", title_of=None) -> dict | None:
    from .notify import message
    m = message(etype, data or {}, task_id, title_of, full=True)
    if not m:
        return None
    kind, ticket, title, body = m
    return add(w, kind, title, body, ticket, task_id, etype, ref=str((data or {}).get("id") or ""))
