"""NEEDS HUMAN channel (UPGRADES §47).

Cards are scanned (cheaply, on every GET) from:
  - every run ledger  (git.ledger_path with {ticket} -> *)
  - every audit ledger (audit.ledger with {date} -> *)
  - run.result events' `questions` (BLOCKED / handoff-cap escalation)
from lines like `NEEDS HUMAN: <question>` (optionally date-prefixed `<date> | NEEDS HUMAN: ...`).

Answering a card appends the answer to the ticket's brief file (so the next run reads it
through the §39 brief injection AND the ticket package) and marks it answered; dismiss hides it.
State: `.agentickit/needs_human.json {id: {raised_at, answered_at, answer, dismissed}}`.
"""
from __future__ import annotations

import glob as _glob
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .models import Event, EventType

MAX_LEDGER_FILES = 400
# v0.45: also `- 2026-10-27 09:17 NEEDS HUMAN: …` — how the kit pipeline's ledger_append writes it (those were missed)
_LINE_RE = re.compile(r"(?:^|\||^\s*-\s*\d{4}-\d{2}-\d{2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?)\s*NEEDS\s+HUMAN\s*:\s*(.+?)\s*$", re.I)


_LOCK = threading.RLock()   # v0.22: scan/answer/dismiss now run on FastAPI's thread pool


def _locked(fn):
    def w(*a, **k):
        with _LOCK:
            return fn(*a, **k)
    w.__name__ = fn.__name__; w.__doc__ = fn.__doc__
    return w


def _id(*parts: str) -> str:
    return hashlib.sha1("\0".join(parts).encode("utf-8", "replace")).hexdigest()[:10]


def _fingerprint(q: str) -> str:
    """Normalized question text for de-duplication (§56.6): lowercase, alnum-only, trimmed."""
    s = re.sub(r"[^a-z0-9 ]+", " ", (q or "").lower())
    return " ".join(s.split())[:120]


def _parse_q(text: str) -> tuple[str, str, list]:
    """Parse a NEEDS HUMAN body into (kind, question, options[]).
    Convention (v0.11): `[DECISION] <q> | OPTIONS: a | b | c` or `[INFO] <q>`.
    Default kind is 'decision'; an [INFO] tag (or an escalation) makes it a notice."""
    t = (text or "").strip()
    kind = "decision"
    m = re.match(r"\[(INFO|DECISION|FYI|NOTICE)\]\s*(.*)$", t, re.I)
    if m:
        tag = m.group(1).upper()
        kind = "info" if tag in ("INFO", "FYI", "NOTICE") else "decision"
        t = m.group(2).strip()
    options: list[str] = []
    om = re.search(r"\|\s*OPTIONS\s*:\s*(.+)$", t, re.I)
    if om:
        options = [o.strip() for o in om.group(1).split("|") if o.strip()]
        t = t[:om.start()].strip()
    return kind, t, options


def _is_escalation(q: str) -> bool:
    return q.strip().lower().startswith("escalat")


def _settle_alerts(workdir, cid: str, reason: str) -> None:
    """v0.59: the alert raised for this card leaves the inbox and the drawer (kept under resolved)."""
    try:
        from . import alerts as _al
        _al.resolve(Path(workdir), reason, ref=cid)
    except Exception:
        pass


class NeedsHuman:
    def __init__(self, log, workdir: Path, live_fn=None, ticket_status_fn=None):
        self.log = log
        self.workdir = Path(workdir)
        self.state_path = self.workdir / ".agentickit" / "needs_human.json"
        self._state = self._load_state()
        # v0.24: cards resolve themselves when the condition that raised them clears
        self.live_fn = live_fn                    # task_id -> bool (run still live)
        self.ticket_status_fn = ticket_status_fn  # ticket -> board status ('' when unknown)

    # --- state ---
    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self._state, indent=2, ensure_ascii=False),
                                   encoding="utf-8")

    # --- config paths ---
    def _ledger_glob(self) -> str:
        from .config_file import load_config
        lp = (load_config(self.workdir).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
        return str(self.workdir / lp.replace("{ticket}", "*"))

    def _audit_glob(self) -> str:
        from .config_file import security_settings
        lp = security_settings(self.workdir)["audit"]["ledger"]
        return str(self.workdir / lp.replace("{date}", "*"))

    def _brief_dir(self) -> Path:
        from .config_file import auto_continue_settings
        return self.workdir / auto_continue_settings(self.workdir)["brief_dir"]

    # --- scanning ---
    def _ticket_from_ledger(self, path: Path) -> str:
        """The ledger path pattern is {ticket}.md, so the stem is the ticket id."""
        return path.stem

    def _scan_files(self, pattern: str, source: str) -> list[dict]:
        cards = []
        files = sorted(_glob.glob(pattern))[:MAX_LEDGER_FILES]
        for fp in files:
            p = Path(fp)
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for i, line in enumerate(text.splitlines(), start=1):
                m = _LINE_RE.search(line)
                if not m:
                    continue
                raw = m.group(1).strip()
                if not raw:
                    continue
                kind, q, options = _parse_q(raw)
                if not q:
                    continue
                # v0.22: identity by content, not line number — agents rewrite ledgers, and inserting a
                # line above an answered question used to resurrect it as a new card. Answers recorded
                # under the old (path, line) id carry over once.
                cid = _id(str(p), _fingerprint(raw))
                old_cid = _id(str(p), str(i))
                if cid not in self._state and old_cid in self._state:
                    self._state[cid] = self._state[old_cid]
                if _is_escalation(q):
                    src, kind = "escalation", "info"
                else:
                    src = source
                cards.append({"id": cid, "ticket": self._ticket_from_ledger(p) if source == "ledger" else "",
                              "task_id": "", "question": q, "source": src, "kind": kind,
                              "options": options, "file": str(p), "line": i})
        return cards

    def _scan_events(self) -> list[dict]:
        cards = []
        try:
            evs = self.log.list_events_of_type([EventType.report_written.value]) if False else []
        except Exception:
            evs = []
        # run.result carries questions[]; its event type string is "run.result"
        try:
            evs = self.log.list_events_of_type(["run.result"])
        except Exception:
            evs = []
        for e in evs:
            data = e.data or {}
            for q0 in data.get("questions", []) or []:
                kind, q, options = _parse_q(str(q0).strip())
                if not q:
                    continue
                cid = _id("run.result", e.task_id, q)
                if data.get("escalated") or _is_escalation(q):
                    src, kind = "escalation", "info"
                else:
                    src = "result"
                cards.append({"id": cid, "ticket": data.get("ticket") or "", "task_id": e.task_id,
                              "question": q, "source": src, "kind": kind, "options": options,
                              "file": "", "line": 0, "asked_at": e.ts})
        # v0.20 (#10): reopened decisions come back as cards until answered again
        try:
            from . import decisions as _dec
            for d in _dec.fold(self.workdir):
                if d.get("status") == "reopened":
                    cards.append({"id": "reopen-" + d["id"], "ticket": d.get("ticket") or "", "task_id": "decisions",
                                  "question": f"(reopened) {d.get('question')}", "source": "reopened", "kind": "decision",
                                  "options": [], "file": "", "line": 0, "asked_at": d.get("valid_to") or d.get("recorded_at")})
        except Exception:
            pass
        # v0.17: PermissionRequest hooks raised as decisions (answer allow / deny; the hook waits)
        try:
            evs = self.log.list_events_of_type(["hook.permission"], limit=200)
        except Exception:
            evs = []
        for e in evs:
            data = e.data or {}
            cid = data.get("id")
            if not cid:
                continue
            st = self._state.get(cid) or {}
            # a permission card expires with its hook wait: hide ones older than 10 min and unanswered
            try:
                from datetime import timezone as _tz
                _t = datetime.fromisoformat(str(e.ts).replace("Z", "+00:00"))
                if _t.tzinfo is None:
                    _t = _t.replace(tzinfo=_tz.utc)
                age = (datetime.now(_tz.utc) - _t).total_seconds()
            except Exception:
                age = 0
            # v0.58: a held request stays until you answer it while its run is live (nothing is decided for you);
            # a card whose run has ended goes after 10 min
            live = bool(self.live_fn and self.live_fn(e.task_id)) if self.live_fn else False
            if age > 600 and not st.get("answered_at") and not live and not str(cid).startswith(("data-", "restart-", "kit-", "learncheck-", "lcheck-", "allow-", "setup-", "autobug-", "seo-audit-")):   # holds stay until you answer
                continue
            cards.append({"id": cid, "ticket": data.get("ticket") or "", "task_id": e.task_id,
                          "question": data.get("question") or "", "source": data.get("source") or "permission", "kind": "decision",
                          "options": list(data.get("options") or ["allow", "deny"]), "file": data.get("file") or "", "line": 0,
                          "asked_at": e.ts, "detail": data.get("found") or "", "sample": list(data.get("sample") or [])})
        return cards

    @_locked
    def scan(self, include_all: bool = False) -> list[dict]:
        """All open cards (answered/dismissed hidden unless include_all). Emits
        needs_human.raised once per new id."""
        raw = []
        raw += self._scan_files(self._ledger_glob(), "ledger")
        raw += self._scan_files(self._audit_glob(), "audit")
        raw += self._scan_events()
        # §56.6: fold repeats of the same question (per ticket) into one card with a count.
        by_fp: dict[tuple, dict] = {}
        for c in raw:
            key = (c.get("ticket", ""), _fingerprint(c["question"]))
            if key in by_fp:
                by_fp[key]["count"] = by_fp[key].get("count", 1) + 1
            else:
                c["count"] = 1
                by_fp[key] = c
        seen: dict[str, dict] = {}
        for c in by_fp.values():
            seen.setdefault(c["id"], c)   # first wins (stable id)
        out = []
        dirty = False
        # v0.75.1: a question is also known by (ticket, its words). The id carries the ledger's path / the run, so a ledger
        # that moved (worktree → main checkout after the merge) or a later run asking the same thing showed an answered
        # question as new again after a restart. The answer carries over to the new id.
        by_key = {}
        for st0 in self._state.values():
            if st0.get("key") and (st0.get("answered_at") or st0.get("dismissed")):
                by_key.setdefault(st0["key"], st0)
        for cid, c in seen.items():
            key = f"{c.get('ticket') or ''}|{_fingerprint(c['question'])}"
            st = self._state.get(cid)
            if st is not None and st.get("key") != key and c.get("source") not in ("escalation",):
                st["key"] = key
                dirty = True
            if c.get("ticket") and key in by_key and (st is None or not (st.get("answered_at") or st.get("dismissed"))) \
                    and by_key[key] is not st:
                old = by_key[key]
                st = {k: old.get(k) for k in ("raised_at", "answered_at", "answer", "dismissed")}
                st["key"], st["carried"] = key, True
                self._state[cid] = st
                dirty = True
            if st is None:
                st = {"raised_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "answered_at": None, "answer": None, "dismissed": False, "key": key}
                self._state[cid] = st
                dirty = True
                try:
                    self.log.append(Event(task_id=c.get("task_id") or "needs-human",
                                          type=EventType.needs_human_raised,
                                          data={"id": cid, "ticket": c.get("ticket"),
                                                "question": c["question"], "source": c["source"]}))
                except Exception:
                    pass
            if not st.get("answered_at") and not st.get("dismissed") and not st.get("resolved_at"):
                why = self._cleared(c)
                if why:
                    st["resolved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    st["resolved"] = why
                    dirty = True
            card = {**c, "asked_at": st.get("raised_at") or c.get("asked_at", ""),
                    "answered": bool(st.get("answered_at")), "answer": st.get("answer"),
                    "answered_at": st.get("answered_at"), "dismissed": bool(st.get("dismissed")),
                    "resolved": st.get("resolved") or ""}
            if include_all or (not card["answered"] and not card["dismissed"] and not card["resolved"]):
                out.append(card)
        if dirty:
            self._save_state()
        # escalations first, then unanswered by recency
        out.sort(key=lambda c: (c["source"] != "escalation", c.get("asked_at") or ""), reverse=False)
        return out

    def _cleared(self, c: dict) -> str:
        """Why this card no longer needs anyone ('' = still open)."""
        try:
            if c.get("source") == "permission" and c.get("task_id") and self.live_fn is not None \
                    and not self.live_fn(c["task_id"]):
                return "the run that asked has ended"
            t = c.get("ticket") or ""
            if t and self.ticket_status_fn is not None:
                stt = (self.ticket_status_fn(t) or "").lower()
                if stt == "done":
                    return "the ticket is done"
                if c.get("source") == "escalation" and stt and stt != "blocked":
                    return f"the ticket is {stt} again"
        except Exception:
            return ""
        return ""

    @_locked
    def resolve(self, cid: str, why: str) -> None:
        st = self._state.setdefault(cid, {"raised_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                          "answered_at": None, "answer": None, "dismissed": False})
        if not st.get("answered_at") and not st.get("resolved_at"):
            st["resolved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            st["resolved"] = why
            self._save_state()
            _settle_alerts(self.workdir, cid, "cleared: " + str(why)[:60])

    def _find_card(self, cid: str, include_all: bool = True) -> dict | None:
        for c in self.scan(include_all=True):
            if c["id"] == cid:
                return c
        return None

    @_locked
    def answer(self, cid: str, answer: str) -> dict:
        """Append the answer to the ticket's brief file and mark answered. Returns
        {ok, appended_to} or {ok: False, error}."""
        answer = (answer or "").strip()
        if not answer:
            return {"ok": False, "error": "empty answer"}
        card = self._find_card(cid)
        if card is None:
            return {"ok": False, "error": "unknown card"}
        ticket = card.get("ticket") or ""
        brief = self._brief_dir() / (f"{ticket}.md" if ticket else "general.md")
        data_card = cid.startswith(("data-", "restart-", "kit-", "learncheck-", "lcheck-", "allow-", "setup-", "autobug-", "seo-audit-"))   # v0.58: a data-access / restart call is not a design decision for later briefs
        if not data_card:
            brief.parent.mkdir(parents=True, exist_ok=True)
            local = datetime.now().strftime("%Y-%m-%d %H:%M")
            block = (f"\n## Answer {local} (local) to: {card['question']}\n{answer}\n")
            with open(brief, "a", encoding="utf-8") as fh:
                fh.write(block)
        st = self._state.setdefault(cid, {})
        st["answered_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        st["answer"] = answer
        _settle_alerts(self.workdir, cid, "answered: " + answer[:60])
        st.setdefault("raised_at", st["answered_at"])
        st.setdefault("dismissed", False)
        self._save_state()
        # §56.6: record the decision in the register, injected into later ticket packages.
        if not data_card:
            _append_decision(self.workdir, ticket, re.sub(r"^\(reopened\)\s*", "", card["question"]), answer, log=self.log)
        try:
            self.log.append(Event(task_id=card.get("task_id") or "needs-human",
                                  type=EventType.needs_human_answered,
                                  data={"id": cid, "ticket": ticket, "appended_to": "" if data_card else str(brief)}))
        except Exception:
            pass
        return {"ok": True, "appended_to": "" if data_card else str(brief), "ticket": ticket}

    @_locked
    def dismiss(self, cid: str) -> dict:
        card = self._find_card(cid)
        if card is None:
            return {"ok": False, "error": "unknown card"}
        st = self._state.setdefault(cid, {})
        st["dismissed"] = True
        _settle_alerts(self.workdir, cid, "card dismissed")
        st.setdefault("raised_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        st.setdefault("answered_at", None)
        st.setdefault("answer", None)
        self._save_state()
        return {"ok": True}

    @_locked
    def dismiss_all(self, scope: str = "info") -> dict:
        """v0.56.2: clear the open cards at once. scope 'info' = notices and escalations only;
        'all' = decisions too (the agent never gets an answer and goes on with its own default)."""
        if scope not in ("info", "all"):
            raise ValueError("scope is info or all")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        n = 0
        for c in self.scan():
            info = c.get("kind") == "info" or c.get("source") == "escalation"
            if scope == "info" and not info:
                continue
            st = self._state.setdefault(c["id"], {})
            st["dismissed"] = True
            _settle_alerts(self.workdir, c["id"], "card dismissed")
            st.setdefault("raised_at", now); st.setdefault("answered_at", None); st.setdefault("answer", None)
            n += 1
        if n:
            self._save_state()
        return {"ok": True, "dismissed": n, "scope": scope}


# --- §56.6 decision register ---
_REGISTER = ".agentickit/decision_register.jsonl"


def _append_decision(workdir: Path, ticket: str, question: str, answer: str, log=None) -> None:
    try:
        from . import ext as _ext
        _ext.call("audit.record", workdir, "decision", {"ticket": ticket, "question": question[:500], "answer": answer[:500]})
    except Exception:
        pass
    """v0.20: through the bi-temporal register (supersession + contradiction flag)."""
    try:
        from . import decisions as _dec
        _dec.record(Path(workdir), ticket, question, answer, source="dashboard", log=log)
    except Exception:
        pass


def decisions_for(workdir: Path, tickets) -> list[dict]:
    """Decisions valid now for `tickets` (the slice + its epic), newest last — v0.20: active only."""
    try:
        from . import decisions as _dec
        return _dec.active(Path(workdir), tickets)["active"]
    except Exception:
        return []
