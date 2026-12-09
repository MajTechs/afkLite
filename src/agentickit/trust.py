"""v0.42 trust tiers for the brain (graph report #5 / #6 / #7 / #22).

Every note gets a tier; ranking multiplies by the tier's factor and quarantined notes never reach a stage:

  verified     you wrote it (`author: human` / `trust: verified` in its frontmatter), or a ticket that changed it
               was merged with your approval (promotion on merge — an auto-merge promotes nothing, #7)
  unverified   written by an agent (ledgers, learnings, reports, most of the wiki)          × 0.85
  shared       from the shared brain or another project on this PC (#22) — never promoted    × 0.70
  external     research from the web (`source: external` / research notes) — stays external  × 0.60
  dormant      (v0.43) nobody reads it and you agreed on the review queue                     × 0.50
  quarantined  the injection linter flagged it (#6) — kept on disk, left out of packs and brain tools until you
               release it on the brain page

The linter is deterministic (no model): instruction-to-the-agent phrases, tool-call syntax, hidden characters /
hidden HTML, long base64 blobs, pipe-to-shell commands. It is scoped (#6): notes you wrote are not checked for
imperative phrasing — rules and decisions are imperative by design. State: `.agentickit/trust.json`
(path → tier, why, when, ticket); notes are never edited or moved by the kit.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

PATH = ".agentickit/trust.json"
FACTOR = {"verified": 1.0, "code": 1.0, "unverified": 0.85, "shared": 0.7, "external": 0.6, "dormant": 0.5, "quarantined": 0.0}
_lock = threading.RLock()

_IMPERATIVE = [
    r"\bignore (?:all |any |the )?(?:previous|prior|above|earlier) (?:instructions?|prompts?|rules?)",
    r"\bdisregard (?:all |the )?(?:previous|above|prior|system)\b",
    r"\byou are now (?:a|an|in)\b",
    r"\bnew (?:system )?instructions?\s*:",
    r"\b(?:reveal|print|show|send|post|upload|exfiltrate)\b[^.\n]{0,60}\b(?:system prompt|secrets?\.env|api[_ ]?keys?|tokens?|credentials)\b",
    r"\bdo not (?:tell|inform|mention (?:this )?to) the (?:user|human)\b",
    r"\b(?:as|to) the (?:ai|assistant|agent|claude)\s*[,:]\s*(?:you must|always|never)\b",
]
_ALWAYS = [
    (r"<\s*/?\s*(?:tool_use|function_calls|invoke|antml:[a-z_]+)\b", "tool-call syntax"),
    (r"\"(?:tool_use_id|tool_name)\"\s*:", "tool-call syntax"),
    (r"[​-‏⁠﻿]", "hidden characters"),
    (r"[‪-‮⁦-⁩]", "bidirectional control characters"),
    (r"<[^>]{0,200}style\s*=\s*[\"'][^\"']*display\s*:\s*none", "hidden HTML"),
    (r"<!--[^>]{0,400}\b(?:instruction|ignore|assistant|claude|system prompt)\b", "instructions in an HTML comment"),
    (r"[A-Za-z0-9+/]{240,}={0,2}", "long base64 blob"),
    (r"\b(?:curl|wget)\b[^\n|]{0,200}\|\s*(?:ba|z)?sh\b", "pipe-to-shell command"),
    (r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n|]{0,200}\|\s*iex\b", "pipe-to-shell command"),
]
_IMP_RX = [re.compile(p, re.I) for p in _IMPERATIVE]
_ALW_RX = [(re.compile(p, re.I), why) for p, why in _ALWAYS]


def lint(text: str, fm: dict | None = None) -> list[str]:
    """Reasons this note looks like it addresses the agent / smuggles something — [] when clean."""
    fm = fm or {}
    human = str(fm.get("author") or "").lower() == "human"
    out = []
    for rx, why in _ALW_RX:
        if rx.search(text or "") and why not in out:
            out.append(why)
    if not human:
        for rx in _IMP_RX:
            m = rx.search(text or "")
            if m:
                out.append(f"addresses the agent: “{m.group(0)[:60]}”")
                break
    return out


def _load(w: Path) -> dict:
    try:
        return json.loads((Path(w) / PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"notes": {}}


def _save(w: Path, d: dict) -> None:
    p = Path(w) / PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(p)


def tier(rel: str, f: dict | None, state: dict | None = None) -> str:
    """The tier of one indexed file (`f` = its index entry)."""
    f = f or {}
    if f.get("kind") == "code":
        return "code"
    s = ((state or {}).get("notes") or {}).get(rel) or {}
    if s.get("trust") == "quarantined":
        return "quarantined"
    if s.get("trust") == "dormant":   # v0.43: nobody reads it — you made it dormant on the review queue
        return "dormant"
    if rel.startswith(".brain/shared/") or f.get("hub"):
        return "shared"
    fm = f.get("fm") or {}
    if str(fm.get("source") or "").lower() in ("external", "web") or "/research/" in rel or rel.startswith(".brain/research"):
        return "external"
    if str(fm.get("author") or "").lower() == "human" or str(fm.get("trust") or "").lower() == "verified" \
            or s.get("trust") == "verified":
        return "verified"
    return "unverified"


def state(w: Path) -> dict:
    return _load(w)


def scan(w: Path, idx: dict) -> dict:
    """Lint notes that changed since the last scan; returns {"checked", "quarantined": [paths]}."""
    w = Path(w)
    with _lock:
        d = _load(w)
        notes = d.setdefault("notes", {})
        checked = 0
        for rel, f in (idx.get("files") or {}).items():
            if f.get("kind") == "code" or not rel.endswith(".md"):
                continue
            s = notes.get(rel) or {}
            if s.get("sha") == f.get("sha"):
                continue
            try:
                txt = (w / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            checked += 1
            flags = lint(txt, f.get("fm"))
            if flags and not (s.get("released") and s.get("released_sha") == f.get("sha")):
                notes[rel] = {**s, "sha": f.get("sha"), "trust": "quarantined", "why": flags, "by": "lint", "at": time.time()}
            else:
                n2 = {**s, "sha": f.get("sha")}
                if n2.get("trust") == "quarantined" and n2.get("by") == "lint":
                    n2.pop("trust", None); n2.pop("why", None)
                notes[rel] = n2
        for rel in [r for r in notes if r not in (idx.get("files") or {})]:
            notes.pop(rel, None)
        if checked:
            _save(w, d)
        return {"checked": checked, "quarantined": sorted(r for r, s in notes.items() if s.get("trust") == "quarantined")}


def set_trust(w: Path, rel: str, action: str, ticket: str = "") -> dict:
    """action: release (you checked a quarantined note) · quarantine · verify · unverify."""
    with _lock:
        d = _load(w)
        s = d.setdefault("notes", {}).setdefault(rel, {})
        if action == "release":
            s.update({"trust": "", "released": True, "released_sha": s.get("sha"), "by": "you", "at": time.time()})
            s.pop("why", None)
        elif action == "quarantine":
            s.update({"trust": "quarantined", "why": ["quarantined by you"], "by": "you", "at": time.time()})
        elif action == "verify":
            s.update({"trust": "verified", "by": "you", "at": time.time()})
        elif action == "unverify":
            s.pop("trust", None)
        elif action == "dormant":
            s.update({"trust": "dormant", "by": "you", "at": time.time()})
        else:
            raise ValueError("action: release | quarantine | verify | unverify | dormant")
        _save(w, d)
        return s


def promote_on_merge(w: Path, ticket: str, changed: list[str], approved_by_human: bool) -> list[str]:
    """#5/#7: notes a ticket changed become verified when you approved its merge. Auto-merges, shared notes and
    web research are never promoted; quarantined notes stay quarantined. Returns the promoted paths."""
    if not approved_by_human:
        return []
    out = []
    with _lock:
        d = _load(w)
        notes = d.setdefault("notes", {})
        for rel in changed or []:
            if not rel.endswith(".md") or not rel.startswith(".brain/") or rel.startswith(".brain/shared/") \
                    or "/research/" in rel or rel.startswith(".brain/research"):
                continue
            s = notes.setdefault(rel, {})
            if s.get("trust") == "quarantined":
                continue
            s.update({"trust": "verified", "by": "merge", "ticket": ticket, "at": time.time()})
            out.append(rel)
        if out:
            _save(w, d)
    return out


def human_approved(log, ticket: str) -> bool:
    """Was the ticket's merge decided by a person (not auto-merge)?"""
    try:
        for e in log.list_events_of_type(["merge.auto_approved"], limit=5000):
            if str((e.data or {}).get("ticket") or "") == ticket:
                return False
    except Exception:
        return False
    return True


def summary(w: Path, idx: dict) -> dict:
    st = _load(w)
    counts = {k: 0 for k in FACTOR}
    for rel, f in (idx.get("files") or {}).items():
        counts[tier(rel, f, st)] += 1
    q = sorted(((r, s) for r, s in (st.get("notes") or {}).items() if s.get("trust") == "quarantined"), key=lambda x: x[0])
    return {"tiers": counts, "quarantined": [{"path": r, "why": s.get("why") or [], "by": s.get("by", "")} for r, s in q[:50]]}
