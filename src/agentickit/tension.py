"""v0.59.1 conflicts between brain notes, for the weekly brain check.

Contradictions used to be caught only when a decision or learning was written; old notes drifting apart went
unnoticed. This looks at pairs of notes (rules, decisions, wiki, research, specs) that share many terms, and flags:
  values differ    the same key with different values: `port: 7777` vs `port: 8080`, versions, paths, URLs
  opposite wording one says always / must / use X, the other never / must not / don't use X, about the same thing
No model call. Answers: "A holds" / "B holds" marks the other note `status: superseded` and `superseded_by:` (it then
ranks lower in context packs; undoable), "not a conflict" remembers the pair until either note changes.
State: `.agentickit/tension.json`.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

STATE = ".agentickit/tension.json"
MAX_COMPARE = 400        # notes looked at per pass (newest first)
MAX_QUEUED = 5
_SCOPE = (".brain/wiki/", ".brain/rules/", ".brain/decisions/", ".brain/research/", ".brain/specs/", ".brain/adr/")
_SKIP = (".brain/wiki/learnings", ".brain/wiki/system/", ".brain/wiki/index.md")
_KV = re.compile(r"(?im)^[\s>*-]*`?([a-z][a-z0-9 _.-]{1,30}?)`?\s*[:=]\s*`?([^\s`,;]+)`?")
_VALUE = re.compile(r"^(?:\d[\d.]*|v?\d+(?:\.\d+)+[\w.-]*|[\w.-]*/[\w./-]+|https?://\S+|\d{2,5})$")
_POS = re.compile(r"\b(always|must|use|do|required|enable[ds]?|keep)\b", re.I)
_NEG = re.compile(r"\b(never|must not|mustn'?t|do not|don'?t|avoid|no longer|disable[ds]?|forbidden|not)\b", re.I)
_WORD = re.compile(r"[a-z0-9]+")


def _terms(t: str) -> set:
    return {x for x in _WORD.findall((t or "").lower()) if len(x) > 3}


def _sha(t: str) -> str:
    return hashlib.sha1((t or "").encode("utf-8", "replace")).hexdigest()[:12]


def _load(w: Path) -> dict:
    try:
        d = json.loads((Path(w) / STATE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(w: Path, d: dict) -> None:
    p = Path(w) / STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1), encoding="utf-8")


def _notes(w: Path) -> list[tuple[str, str]]:
    b = Path(w) / ".brain"
    if not b.is_dir():
        return []
    out = []
    for p in b.rglob("*.md"):
        rel = p.relative_to(w).as_posix()
        if not rel.startswith(_SCOPE) or rel.startswith(_SKIP):
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"(?im)^status:\s*(superseded|deprecated|obsolete)\b", txt[:600]):
            continue
        out.append((p.stat().st_mtime, rel, txt))
    out.sort(reverse=True)
    return [(r, t) for _, r, t in out[:MAX_COMPARE]]


def _body(txt: str) -> str:
    return re.sub(r"\A---\n.*?\n---\n", "", txt, flags=re.S)


def _kv(txt: str) -> dict[str, tuple[str, int]]:
    out = {}
    for i, ln in enumerate(_body(txt).splitlines()):
        for m in _KV.finditer(ln):
            k, v = m.group(1).strip().lower(), m.group(2).strip().rstrip(".")
            if _VALUE.match(v) and k not in out:
                out[k] = (v, i + 1)
    return out


def _lines(txt: str) -> list[tuple[int, str]]:
    return [(i + 1, l.strip()) for i, l in enumerate(_body(txt).splitlines()) if len(l.strip()) > 12]


def find(w: Path) -> list[dict]:
    """Open conflict pairs (not answered, or answered 'not a conflict' and changed since), most specific first."""
    notes = _notes(w)
    st = _load(w).get("pairs", {})
    terms = {rel: _terms(_body(t)) for rel, t in notes}
    kvs = {rel: _kv(t) for rel, t in notes}
    out = []
    for i in range(len(notes)):
        ra, ta = notes[i]
        for j in range(i + 1, len(notes)):
            rb, tb = notes[j]
            A, B = terms[ra], terms[rb]
            if not A or not B or len(A & B) / max(1, min(len(A), len(B))) < .3:
                continue
            key = "|".join(sorted([ra, rb]))
            prev = st.get(key)
            if prev and (prev.get("answer") in ("a", "b") or (prev.get("answer") == "none" and prev.get("sha") == _sha(ta) + _sha(tb))
                         or (prev.get("answer") == "none" and prev.get("sha") == _sha(tb) + _sha(ta))):
                continue
            hit = None
            for k in set(kvs[ra]) & set(kvs[rb]):
                va, la = kvs[ra][k]; vb, lb = kvs[rb][k]
                if va.lower() != vb.lower():
                    hit = {"kind": "values differ", "what": f"{k}: {va} vs {vb}", "a_line": la, "b_line": lb}
                    break
            if not hit:
                for la, xa in _lines(ta):
                    na = bool(_NEG.search(xa)); pa = bool(_POS.search(xa))
                    if not (na or pa):
                        continue
                    TA = _terms(xa)
                    for lb, xb in _lines(tb):
                        nb = bool(_NEG.search(xb))
                        if na == nb or not (nb or _POS.search(xb)):
                            continue
                        TB = _terms(xb)
                        if TA and TB and len(TA & TB) / max(1, min(len(TA), len(TB))) >= .6:
                            hit = {"kind": "opposite wording", "what": "", "a_line": la, "b_line": lb}
                            break
                    if hit:
                        break
            if hit:
                la_t = _body(ta).splitlines()[hit["a_line"] - 1].strip()
                lb_t = _body(tb).splitlines()[hit["b_line"] - 1].strip()
                out.append({"id": _sha(key), "a": ra, "b": rb, **hit, "a_text": la_t[:240], "b_text": lb_t[:240],
                            "a_date": time.strftime("%Y-%m-%d", time.localtime((Path(w) / ra).stat().st_mtime)),
                            "b_date": time.strftime("%Y-%m-%d", time.localtime((Path(w) / rb).stat().st_mtime))})
    out.sort(key=lambda x: 0 if x["kind"] == "values differ" else 1)
    return out[:MAX_QUEUED]


def _set_superseded(p: Path, by: str) -> str:
    """Mark a note superseded in its frontmatter; returns the old text (for undo)."""
    old = p.read_text(encoding="utf-8", errors="replace")
    if old.startswith("---\n") and "\n---" in old[4:]:
        end = old.index("\n---", 4)
        fm = old[4:end]
        fm = re.sub(r"(?im)^(status|superseded_by):.*\n?", "", fm + "\n").rstrip("\n")
        new = "---\n" + fm + f"\nstatus: superseded\nsuperseded_by: {by}" + old[end:]
    else:
        new = f"---\nstatus: superseded\nsuperseded_by: {by}\n---\n" + old
    p.write_text(new, encoding="utf-8")
    return old


def decide(w: Path, a: str, b: str, answer: str, by: str = "") -> dict:
    """answer: a (A holds → B superseded) | b (B holds → A superseded) | none (not a conflict) | undo."""
    w = Path(w)
    d = _load(w)
    pairs = d.setdefault("pairs", {})
    key = "|".join(sorted([a, b]))
    if answer == "undo":
        prev = pairs.pop(key, None)
        if prev and prev.get("old_text") is not None and prev.get("loser"):
            (w / prev["loser"]).write_text(prev["old_text"], encoding="utf-8")
        _save(w, d)
        return {"ok": True, "undone": bool(prev)}
    if answer not in ("a", "b", "none"):
        raise ValueError("answer is a, b, none or undo")
    for r in (a, b):
        if not r.startswith(".brain/") or ".." in r or not (w / r).is_file():
            raise ValueError(f"not a brain note: {r}")
    rec = {"answer": answer, "at": time.time(), "by": by or "unnamed"}
    if answer == "none":
        rec["sha"] = _sha((w / a).read_text(encoding="utf-8", errors="replace")) + _sha((w / b).read_text(encoding="utf-8", errors="replace"))
    else:
        winner, loser = (a, b) if answer == "a" else (b, a)
        rec["loser"] = loser
        rec["old_text"] = _set_superseded(w / loser, winner)
    pairs[key] = rec
    _save(w, d)
    try:
        from . import ext as _ext
        _ext.call("audit.record", w, "brain-conflict", {"a": a, "b": b, "answer": answer, "by": by or "unnamed"})
    except Exception:
        pass
    return {"ok": True, **{k: v for k, v in rec.items() if k != "old_text"}}
