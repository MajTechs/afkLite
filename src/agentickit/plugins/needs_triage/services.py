"""v0.83.0 needs-you triage: your attention is the one thing that doesn't scale, so the NEEDS YOU list asks for it as
little as it can.

  group  the same question (normalised words) on several tickets is one group: one answer goes to every ticket's brief
         and the decision register, as if you had answered each card. Never grouped: security, secrets, credentials,
         access, deleting or spending — each of those is answered on its own card.
  rank   open cards are ordered by how many tickets an answer unblocks (the tickets that asked, plus the tickets that
         depend on them, transitively, that aren't done), then oldest first. Escalations stay on top.

No model. Each card keeps its own id; the group only adds `group`, `group_tickets`, `group_size` and `unblocks`.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

FEATURE = "needs_triage"

_NEVER_GROUP_IDS = ("data-", "allow-", "restart-", "setup-", "kit-", "autobug-", "lcheck-", "learncheck-")
_SENSITIVE = re.compile(r"\b(?:secur\w*|secrets?|credentials?|passwords?|tokens?|api[ _-]?keys?|keys?|auth\w*|permissions?|"
                        r"access|login|sign[ -]?in|delet\w*|remov\w*|drop|wipe|purge|pay\w*|billing|spend|budget|cost|"
                        r"personal data|pii|gdpr|firewall|sudo|admin)\b", re.I)


def _fp(q: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"^\(reopened\)\s*", "", (q or "").lower()))
    return " ".join(s.split())[:160]


def groupable(c: dict) -> bool:
    if c.get("source") in ("escalation", "permission") or str(c.get("id") or "").startswith(_NEVER_GROUP_IDS):
        return False
    if not c.get("ticket") or c.get("kind") == "info":
        return False
    return not _SENSITIVE.search(c.get("question") or "") and not any(_SENSITIVE.search(str(o)) for o in c.get("options") or [])


def _dependents(backlog_path) -> tuple[dict[str, set], set]:
    """ticket -> tickets that depend on it (direct), and the set of done tickets."""
    rev: dict[str, set] = {}
    done: set = set()
    if not backlog_path:
        return rev, done
    try:
        from ...backlog import load_backlog
        bl = load_backlog(Path(backlog_path))
        for t in bl.tickets:
            if (t.status or "").lower() == "done":
                done.add(t.id)
            for d in t.deps or []:
                rev.setdefault(d, set()).add(t.id)
    except Exception:
        pass
    return rev, done


def _unblocked(tickets: set, rev: dict, done: set) -> int:
    seen, todo = set(), [t for t in tickets if t]
    while todo:
        t = todo.pop()
        if t in seen or t in done:
            continue
        seen.add(t)
        todo += list(rev.get(t, ()))
    return len(seen)


def annotate(w, cards: list[dict], backlog_path=None) -> list[dict]:
    """The same cards, grouped and ranked (a new list; the input isn't changed)."""
    out = [dict(c) for c in cards]
    groups: dict[str, list[dict]] = {}
    for c in out:
        if groupable(c) and not c.get("answered") and not c.get("dismissed"):
            groups.setdefault(_fp(c["question"]), []).append(c)
    for fp, cs in groups.items():
        tickets = sorted({c["ticket"] for c in cs})
        if len(tickets) < 2:
            continue
        gid = "g-" + hashlib.sha1(fp.encode("utf-8")).hexdigest()[:10]
        for c in cs:
            c["group"], c["group_tickets"], c["group_size"] = gid, tickets, len(cs)
    rev, done = _dependents(backlog_path)
    for c in out:
        c["unblocks"] = _unblocked(set(c.get("group_tickets") or [c.get("ticket") or ""]), rev, done)
    out.sort(key=lambda c: (c.get("source") != "escalation", -int(c.get("unblocks") or 0), c.get("asked_at") or ""))
    return out


def answer_group(w, needs_human, gid: str, answer: str, backlog_path=None) -> dict:
    """Answer every open card of group `gid` with the same words."""
    cards = [c for c in annotate(w, needs_human.scan(), backlog_path) if c.get("group") == gid]
    if not cards:
        return {"ok": False, "error": "unknown or already answered group"}
    res = [needs_human.answer(c["id"], answer) for c in cards]
    return {"ok": all(r.get("ok") for r in res), "answered": sum(1 for r in res if r.get("ok")),
            "tickets": sorted({c["ticket"] for c in cards})}


SERVICES = {"needs.annotate": annotate}

SETTINGS: list = []
