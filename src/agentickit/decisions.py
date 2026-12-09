"""v0.20 (#10) bi-temporal decision register.

A decision is an answer you gave a run (a NEEDS YOU card, a permission, a ledger question). It
has two clocks: `recorded_at` (when you said it) and `valid_from` / `valid_to` (when it holds).
The register is append-only JSONL (`.agentickit/decision_register.jsonl`); the current state is
folded from it on read, so nothing is ever edited in place and every supersession is auditable.

- **Supersession**: a new answer to the same question (fingerprint, per ticket / global) closes the
  old one (`valid_to` = now, `superseded_by`) and links back (`supersedes`). Identical answers are
  not recorded twice.
- **Contradiction on write**: the new record carries `contradiction: true` when it reverses an
  active decision, and a `decision.superseded` event is logged — the dashboard shows it, and the
  next ticket package says "X was decided, then reversed on <date>" instead of silently flipping.
- **Reopen**: `reopen(id)` closes the decision and raises the question as a NEEDS YOU card again
  (`decision.reopened` event); the next answer becomes a new record that supersedes it.
- `active(workdir, tickets)` is what gets injected into ticket packages: decisions valid *now*
  for the slice and its epic, plus one line per recent reversal so the agent does not re-argue it.

Old records (v0.16 and earlier: `{ticket, question, answer, at}`) are read as active decisions
recorded at `at`.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

REGISTER = ".agentickit/decision_register.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(question: str) -> str:
    q = re.sub(r"\W+", " ", (question or "").lower()).strip()
    q = re.sub(r"\s+", " ", q)
    return hashlib.sha1(q.encode("utf-8")).hexdigest()[:12]


def _rows(workdir: Path) -> list[dict]:
    p = Path(workdir) / REGISTER
    out = []
    if not p.exists():
        return out
    for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines()):
        if not ln.strip():
            continue
        try:
            r = json.loads(ln)
        except Exception:
            continue
        # legacy shape → v0.20 record
        r.setdefault("id", f"d{hashlib.sha1((str(r.get('ticket')) + '|' + str(r.get('question')) + '|' + str(r.get('at') or r.get('recorded_at'))).encode()).hexdigest()[:10]}")
        r.setdefault("recorded_at", r.get("at") or _now())
        r.setdefault("valid_from", r["recorded_at"])
        r.setdefault("valid_to", None)
        r.setdefault("kind", "decision")
        r.setdefault("fp", fingerprint(r.get("question", "")))
        out.append(r)
    return out


def fold(workdir: Path) -> list[dict]:
    """Current state: later `close` / `reopen` records applied to earlier decisions; newest last."""
    rows = _rows(workdir)
    by_id: dict[str, dict] = {}
    order: list[str] = []
    for r in rows:
        if r.get("kind") == "close":
            t = by_id.get(r.get("target") or "")
            if t:
                t["valid_to"] = r.get("at") or r.get("recorded_at"); t["superseded_by"] = r.get("by"); t["status"] = r.get("status") or "superseded"
            continue
        r.setdefault("status", "active" if not r.get("valid_to") else "superseded")
        by_id[r["id"]] = r; order.append(r["id"])
    return [by_id[i] for i in order]


def _write(workdir: Path, rec: dict) -> None:
    p = Path(workdir) / REGISTER
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def record(workdir: Path, ticket: str, question: str, answer: str, source: str = "dashboard", valid_from: str | None = None, log=None) -> dict:
    """Append a decision; supersede an active one with the same question (per ticket, or global)."""
    ticket = ticket or ""; answer = (answer or "").strip(); question = (question or "").strip()
    fp = fingerprint(question)
    now = _now()
    cur = fold(workdir)
    prev = next((d for d in reversed(cur) if d.get("fp") == fp and (d.get("ticket") or "") == ticket and d.get("status") == "active"), None)
    if prev and (prev.get("answer") or "").strip() == answer:
        return {**prev, "duplicate": True}
    rec = {"id": "d" + hashlib.sha1(f"{ticket}|{fp}|{now}|{answer}".encode()).hexdigest()[:10], "kind": "decision", "ticket": ticket,
           "question": question, "answer": answer, "fp": fp, "source": source, "recorded_at": now, "valid_from": valid_from or now,
           "valid_to": None, "supersedes": prev["id"] if prev else None, "contradiction": bool(prev), "status": "active"}
    _write(workdir, rec)
    if prev:
        _write(workdir, {"kind": "close", "target": prev["id"], "by": rec["id"], "at": now, "status": "superseded"})
        if log is not None:
            try:
                from .models import Event, EventType
                log.append(Event(task_id="decisions", type=EventType.decision_superseded,
                                 data={"id": rec["id"], "ticket": ticket, "question": question, "old": prev.get("answer"), "new": answer, "superseded": prev["id"]}))
            except Exception:
                pass
    return rec


def reopen(workdir: Path, decision_id: str, note: str = "", log=None) -> dict | None:
    cur = fold(workdir)
    d = next((x for x in cur if x["id"] == decision_id), None)
    if not d:
        return None
    now = _now()
    _write(workdir, {"kind": "close", "target": decision_id, "by": None, "at": now, "status": "reopened", "note": note})
    if log is not None:
        try:
            from .models import Event, EventType
            log.append(Event(task_id="decisions", type=EventType.decision_reopened,
                             data={"id": decision_id, "ticket": d.get("ticket") or "", "question": d.get("question"), "previous": d.get("answer"), "note": note}))
        except Exception:
            pass
    return {**d, "status": "reopened", "valid_to": now}


def active(workdir: Path, tickets) -> dict:
    """Decisions valid now for these tickets (or global), plus recent reversals to mention."""
    want = {t for t in tickets if t}
    cur = fold(workdir)
    mine = [d for d in cur if not want or (d.get("ticket") or "") in want or (d.get("ticket") or "") == ""]
    act = [d for d in mine if d.get("status") == "active"]
    reversed_ = [d for d in mine if d.get("status") == "superseded" and d.get("superseded_by")]
    by_id = {d["id"]: d for d in cur}
    rev_lines = []
    for d in reversed_[-10:]:
        new = by_id.get(d.get("superseded_by") or "")
        if new:
            rev_lines.append({"question": d.get("question"), "was": d.get("answer"), "now": new.get("answer"), "at": (new.get("recorded_at") or "")[:10]})
    return {"active": act, "reversals": rev_lines, "reopened": [d for d in mine if d.get("status") == "reopened"]}


def list_all(workdir: Path, ticket: str | None = None, include_closed: bool = True) -> list[dict]:
    cur = fold(workdir)
    if ticket:
        cur = [d for d in cur if (d.get("ticket") or "") == ticket]
    if not include_closed:
        cur = [d for d in cur if d.get("status") == "active"]
    return list(reversed(cur))
