"""v0.43 librarian, curation half (graph report #9 / #15 / #16 / #17 / #18) — deterministic, no model.

  heat (#9)          how often agents actually read each note: from the outcome record (kept for good) plus the
                     event log's Read / Grep / brain-tool calls. A derived cache, `.agentickit/brain-heat.json`,
                     never frontmatter (no churn in your vault).
  review queue (#15) the few decisions only you should make, at most 5 at a time (the rest wait their turn):
                       · quarantined notes (release / keep out)
                       · lessons that 3+ tickets arrived at on their own → make it a rule (#18)
                       · lessons waiting for your check (verify / reject)
                       · notes nobody has read in a long time → dormant (ranked × 0.5) / keep
                     Shown on the brain page and written to `.brain/wiki/system/review-queue.md`; a box you tick
                     there is applied on the librarian's next pass.
  dream (#16 / #17)  opt-in (`librarian.dream`, off): consolidation proposed on a `brain/dream-<date>` branch, never on
                     your branch — near-duplicate learnings merged, dormant notes moved to `.brain/archive/` — scoped to
                     notes touched since the last dream. It shows up in the queue with the diff command; accepting merges
                     the branch only when your checkout is clean and on the integration branch.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
import time
from datetime import datetime
from pathlib import Path

HEAT = ".agentickit/brain-heat.json"
QSTATE = ".agentickit/review-queue.json"
PAGE = ".brain/wiki/system/review-queue.md"
MAX_SHOWN = 5
RULES = ".brain/wiki/rules/learned-rules.md"
_lock = threading.RLock()


def _load(w: Path, rel: str, default):
    try:
        return json.loads((Path(w) / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(w: Path, rel: str, data) -> None:
    p = Path(w) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(p)


# ---------------- heat (#9) ----------------
def heat(workdir: Path, log=None) -> dict:
    """{".brain/…md": {uses, tickets, last_ticket, last_by, last_at}} — merged from the outcome record and the event log."""
    w = Path(workdir)
    with _lock:
        h = _load(w, HEAT, {"notes": {}, "seen": []})
        notes = h.setdefault("notes", {})
        seen = set(h.get("seen") or [])
        try:
            from .outcomes import load as _oload
            for tk, r in _oload(w).items():
                if tk in seen:
                    continue
                for rel in r.get("reads") or []:
                    if rel.startswith(".brain/"):
                        n = notes.setdefault(rel, {"uses": 0, "tickets": 0})
                        n["uses"] += 1; n["tickets"] += 1
                        if (r.get("at") or "") >= (n.get("last_at") or ""):
                            n.update(last_ticket=tk, last_at=r.get("at") or "")
                seen.add(tk)
        except Exception:
            pass
        if log is not None:   # live reads not yet in an outcome line (open tickets)
            try:
                from .brainlive import access
                for row in access(w, log, limit=4000, scan=20000):
                    if row.get("op") not in ("READ", "SEARCH") or row["path"].startswith("“"):
                        continue
                    rel = ".brain/" + row["path"]
                    if row.get("ticket") in seen:
                        continue
                    n = notes.setdefault(rel, {"uses": 0, "tickets": 0})
                    t = str(row.get("t") or "")[:19]
                    if t > (n.get("live_at") or ""):
                        n["live_uses"] = int(n.get("live_uses") or 0) + int(row.get("count") or 1)
                        n["live_at"] = t
                        n["last_by"] = row.get("agent") or ""
                        if t >= (n.get("last_at") or ""):
                            n.update(last_ticket=row.get("ticket") or n.get("last_ticket", ""), last_at=t)
            except Exception:
                pass
        h["seen"] = sorted(seen)
        h["at"] = time.time()
        _save(w, HEAT, h)
        return notes


# ---------------- the review queue (#15, #18) ----------------
_NEVER_DORMANT = ("/runs/", "/reports/", "/briefs/", "/system/", "/rules/", "/decisions", "/shared/", "/archive/", "/_template", "/templates/", "template")


def _rid(kind: str, key: str) -> str:
    return hashlib.sha1(f"{kind}:{key}".encode()).hexdigest()[:10]


def candidates(workdir: Path, log=None) -> list[dict]:
    """Every open decision, most important first (the queue shows the first MAX_SHOWN)."""
    w = Path(workdir)
    qs = _load(w, QSTATE, {"done": {}})
    done = qs.get("done") or {}
    out = []
    # 1. quarantined notes
    try:
        from .trust import state as _tst
        for rel, s in sorted((_tst(w).get("notes") or {}).items()):
            if s.get("trust") == "quarantined":
                out.append({"id": _rid("q", rel + str(s.get("sha"))), "kind": "quarantine", "path": rel,
                            "title": f"Quarantined: {rel}", "detail": "; ".join(s.get("why") or []),
                            "actions": {"release": "I checked it — release", "keep": "keep it out"}})
    except Exception:
        pass
    # 2. a lesson 3+ tickets reached on their own → rule (#18); 3. lessons waiting for you
    try:
        from .learnstore import load_proposals
        items = load_proposals(w).get("items") or []
        rules_txt = (w / RULES).read_text(encoding="utf-8") if (w / RULES).exists() else ""
        for i in items:
            clean = {x["ticket"] for x in i.get("sources") or [] if not x.get("seen_lessons")} or set(i.get("tickets") or [])
            if i["state"] in ("verified", "proposed") and len(clean) >= 3 and i["text"] not in rules_txt:
                out.append({"id": _rid("rule", i["id"]), "kind": "rule", "lesson": i["id"], "title": "Make this a rule?",
                            "detail": f"{i['text']} — reached on their own by {len(clean)} tickets ({', '.join(sorted(clean)[:5])})",
                            "actions": {"accept": "make it a rule", "reject": "not a rule"}})
        waiting = [i for i in items if i["state"] == "proposed"]
        waiting.sort(key=lambda i: (-len(i.get("tickets") or []), i.get("first") or ""))
        for i in waiting:
            out.append({"id": _rid("lesson", i["id"]), "kind": "lesson", "lesson": i["id"], "title": "Lesson to check",
                        "detail": f"{i['text']} — from {', '.join((i.get('tickets') or [])[:4])}" + (f" · {i['how']}" if i.get("how") else ""),
                        "actions": {"verify": "it's right", "reject": "it's wrong"}})
    except Exception:
        pass
    # 4. notes nobody reads → dormant
    try:
        from .outcomes import load as _oload
        recs = _oload(w)
        if len(recs) >= 30:   # only with enough history to say "nobody reads it"
            h = heat(w, log)
            from .trust import state as _tst
            tst = _tst(w).get("notes") or {}
            cut = time.time() - 90 * 86400
            for p in sorted((w / ".brain").rglob("*.md")):
                rel = p.relative_to(w).as_posix()
                if any(x in "/" + rel for x in _NEVER_DORMANT) or p.name.lower() in ("index.md", "readme.md", "home.md"):
                    continue
                s = tst.get(rel) or {}
                if s.get("trust") in ("dormant", "quarantined") or (h.get(rel) or {}).get("uses") or (h.get(rel) or {}).get("live_uses"):
                    continue
                try:
                    if p.stat().st_mtime > cut:
                        continue
                except OSError:
                    continue
                out.append({"id": _rid("dormant", rel), "kind": "dormant", "path": rel, "title": f"Nobody reads {rel}",
                            "detail": f"Not read in any of the last {len(recs)} merged tickets and unchanged for 90+ days. Dormant notes stay on disk and rank at half weight.",
                            "actions": {"dormant": "make it dormant", "keep": "keep it as is"}})
    except Exception:
        pass
    # 5. a dream branch waiting
    d = _load(w, DREAM_STATE, {})
    if d.get("branch") and d.get("status") == "ready":
        out.append({"id": _rid("dream", d["branch"]), "kind": "dream", "branch": d["branch"], "title": f"Brain consolidation on {d['branch']}",
                    "detail": f"{d.get('summary', '')} — see it with: git diff {d.get('base', 'HEAD')}...{d['branch']}",
                    "actions": {"merge": "merge it", "drop": "delete the branch"}})
    return [c for c in out if c["id"] not in done]


def queue(workdir: Path, log=None) -> dict:
    c = candidates(workdir, log)
    return {"shown": c[:MAX_SHOWN], "waiting": max(0, len(c) - MAX_SHOWN), "total": len(c)}


def apply(workdir: Path, rid: str, action: str, log=None, by: str = "you") -> dict:
    """Apply one decision from the queue (dashboard button or a ticked box on the vault page)."""
    w = Path(workdir)
    c = next((x for x in candidates(w, log) if x["id"] == rid), None)
    if c is None:
        return {"ok": False, "error": "no such item (already decided?)"}
    if action not in c["actions"]:
        return {"ok": False, "error": f"actions: {', '.join(c['actions'])}"}
    from . import trust as _tr
    msg = ""
    if c["kind"] == "quarantine":
        if action == "release":
            _tr.set_trust(w, c["path"], "release")
    elif c["kind"] == "lesson":
        from .learnstore import decide
        decide(w, c["lesson"], action == "verify")
    elif c["kind"] == "rule":
        if action == "accept":
            from .learnstore import load_proposals, decide
            i = next((x for x in load_proposals(w).get("items") or [] if x["id"] == c["lesson"]), None)
            if i:
                if i["state"] != "verified":
                    decide(w, i["id"], True)
                p = w / RULES
                p.parent.mkdir(parents=True, exist_ok=True)
                head = ("---\ntype: rule\nauthor: human\ntrust: verified\ntags: [rules, learned]\n---\n# Learned rules\n\n"
                        "Lessons that three or more tickets reached on their own, made rules by you on the review queue.\n\n")
                txt = p.read_text(encoding="utf-8") if p.exists() else head
                txt = txt.rstrip("\n") + f"\n- {i['text']} _(from {', '.join(sorted(i.get('tickets') or [])[:6])}; accepted {datetime.now().strftime('%Y-%m-%d')})_\n"
                p.write_text(txt, encoding="utf-8")
                msg = f"added to {RULES}"
    elif c["kind"] == "dormant":
        if action == "dormant":
            _tr.set_trust(w, c["path"], "dormant")
    elif c["kind"] == "dream":
        try:
            msg = dream_merge(w) if action == "merge" else dream_drop(w)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
    with _lock:
        qs = _load(w, QSTATE, {"done": {}})
        qs.setdefault("done", {})[rid] = {"action": action, "kind": c["kind"], "at": time.time(), "by": by}
        _save(w, QSTATE, qs)
    try:
        from . import ext as _ext
        _ext.call("audit.record", w, "review-queue", {"id": rid, "kind": c["kind"], "action": action, "by": by, "what": c.get("path") or c.get("lesson") or c.get("branch")})
    except Exception:
        pass
    return {"ok": True, "kind": c["kind"], "action": action, "message": msg}


def page(workdir: Path, log=None) -> str:
    q = queue(workdir, log)
    L = ["# Review queue (generated by the librarian — tick ONE box per item; it's applied on the next pass)", "",
         f"> {q['total']} open · showing {len(q['shown'])}" + (f" · {q['waiting']} more wait their turn" if q["waiting"] else "")
         + f" · {datetime.now().strftime('%Y-%m-%d %H:%M')}", ""]
    if not q["shown"]:
        L.append("Nothing needs you.")
    for c in q["shown"]:
        L += [f"### {c['title']} <!-- rq:{c['id']} -->", c["detail"], ""]
        for a, label in c["actions"].items():
            L.append(f"- [ ] {label} <!-- {a} -->")
        L.append("")
    return "\n".join(L) + "\n"


_BOX = re.compile(r"^- \[[xX]\] .*?<!-- (\w+) -->", re.M)


def apply_ticked(workdir: Path, log=None) -> list[dict]:
    """Boxes you ticked on the vault page since the last pass."""
    p = Path(workdir) / PAGE
    if not p.exists():
        return []
    txt = p.read_text(encoding="utf-8", errors="replace")
    out = []
    for m in re.finditer(r"^### .*?<!-- rq:(\w+) -->\n(.*?)(?=^### |\Z)", txt, re.S | re.M):
        acts = _BOX.findall(m.group(2))
        if len(acts) == 1:
            out.append(apply(workdir, m.group(1), acts[0], log, by="you (vault page)"))
    return out


def write_page(workdir: Path, log=None) -> bool:
    p = Path(workdir) / PAGE
    new = page(workdir, log)
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    strip = lambda t: re.sub(r"· \d{4}-\d{2}-\d{2} \d{2}:\d{2}", "", t)
    if strip(old) == strip(new):
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(new, encoding="utf-8")
    return True


# ---------------- dream-as-branch (#16, #17) — opt-in ----------------
DREAM_STATE = ".agentickit/dream.json"


def _git(w: Path, *a, timeout: int = 60) -> tuple[int, str]:
    try:
        r = _bounded(["git", "-C", str(w), *a], capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as e:
        return 1, str(e)


def _shingles(t: str) -> set:
    ws = re.findall(r"[a-z0-9]+", t.lower())
    return {" ".join(ws[i:i + 3]) for i in range(max(1, len(ws) - 2))}


def _dupes(lines: list[str], thr: float = 0.8) -> list[tuple[int, int]]:
    """Near-duplicates: the same words (Jaccard ≥ thr) in mostly the same order (3-word shingles ≥ 0.6)."""
    sh = [_shingles(x) for x in lines]
    ws = [set(re.findall(r"[a-z0-9]+", x.lower())) for x in lines]
    j = lambda a, b: len(a & b) / len(a | b) if a and b else 0.0
    out = []
    for i in range(len(lines)):
        for k in range(i + 1, len(lines)):
            if j(ws[i], ws[k]) >= thr and j(sh[i], sh[k]) >= 0.6:
                out.append((i, k))
    return out


def dream(workdir: Path, log=None, integration: str = "") -> dict:
    """Propose consolidation on a new branch (a worktree under .agentickit/worktrees/dream): merge near-duplicate
    lines of the learnings files, move dormant notes to .brain/archive/. Scoped to notes touched since the last
    dream (#17). Never touches your branch. Returns what it did."""
    w = Path(workdir)
    st = _load(w, DREAM_STATE, {})
    if st.get("status") == "ready":
        return {"skipped": f"{st['branch']} is waiting for your review"}
    rc, base = _git(w, "rev-parse", "--abbrev-ref", "HEAD")
    base = integration or base.strip() or "HEAD"
    since = float(st.get("last") or 0)
    from .trust import state as _tst
    dormant = [r for r, s in (_tst(w).get("notes") or {}).items() if s.get("trust") == "dormant" and (w / r).exists()]
    learn = [p for p in (w / ".brain").rglob("learnings*.md") if "/shared/" not in p.as_posix() and p.stat().st_mtime > since]
    if not dormant and not learn:
        st["last"] = time.time(); _save(w, DREAM_STATE, st)
        return {"skipped": "nothing touched since the last dream"}
    branch = f"brain/dream-{datetime.now().strftime('%Y-%m-%d-%H%M')}"
    wt = w / ".agentickit" / "worktrees" / "dream"
    _git(w, "worktree", "remove", "--force", str(wt))
    rc, out = _git(w, "worktree", "add", "-b", branch, str(wt), base)
    if rc:
        return {"error": f"worktree: {out[-300:]}"}
    changes = []
    try:
        for p in learn:
            rel = p.relative_to(w).as_posix()
            q = wt / rel
            if not q.exists():
                continue
            lines = q.read_text(encoding="utf-8").splitlines()
            idx = [k for k, l in enumerate(lines) if l.startswith("- ")]
            drop = set()
            for a, b in _dupes([lines[k] for k in idx]):
                drop.add(idx[b])
            if drop:
                q.write_text("\n".join(l for k, l in enumerate(lines) if k not in drop) + "\n", encoding="utf-8")
                changes.append(f"{rel}: {len(drop)} near-duplicate lines merged")
        for rel in dormant:
            src = wt / rel
            if not src.exists():
                continue
            dst = wt / ".brain" / "archive" / Path(rel).relative_to(".brain")
            dst.parent.mkdir(parents=True, exist_ok=True)
            _git(wt, "mv", rel, dst.relative_to(wt).as_posix())
            changes.append(f"{rel} → archive")
        if not changes:
            _git(w, "worktree", "remove", "--force", str(wt)); _git(w, "branch", "-D", branch)
            st["last"] = time.time(); _save(w, DREAM_STATE, st)
            return {"skipped": "nothing to consolidate"}
        _git(wt, "add", "-A", ".brain")
        rc, out = _git(wt, "commit", "-m", f"brain: consolidation proposal ({len(changes)} changes)\n\n" + "\n".join(changes)
                       + "\n\nAgenticKit-Run: librarian-dream")
        if rc:
            raise RuntimeError(out[-300:])
    finally:
        _git(w, "worktree", "remove", "--force", str(wt))
    st.update({"branch": branch, "base": base, "status": "ready", "summary": "; ".join(changes)[:400], "at": time.time(), "last": time.time()})
    _save(w, DREAM_STATE, st)
    return {"branch": branch, "changes": changes}


def dream_merge(w: Path) -> str:
    st = _load(w, DREAM_STATE, {})
    b = st.get("branch")
    if not b:
        return "no dream branch"
    rc, cur = _git(w, "rev-parse", "--abbrev-ref", "HEAD")
    rc2, dirty = _git(w, "status", "--porcelain", "--untracked-files=no")
    if cur.strip() != st.get("base") or dirty.strip():
        raise ValueError(f"merge it yourself: your checkout must be clean and on {st.get('base')} (git merge --no-ff {b})")
    rc, out = _git(w, "merge", "--no-ff", "-m", f"Merge {b} (brain consolidation, reviewed)", b)
    if rc:
        _git(w, "merge", "--abort")
        raise ValueError(f"merge failed, nothing changed: {out[-200:]}")
    _git(w, "branch", "-d", b)
    st.update({"status": "merged", "branch": ""}); _save(w, DREAM_STATE, st)
    return f"merged {b} into {cur.strip()}"


def dream_drop(w: Path) -> str:
    st = _load(w, DREAM_STATE, {})
    b = st.get("branch")
    if b:
        _git(w, "branch", "-D", b)
    st.update({"status": "dropped", "branch": ""}); _save(w, DREAM_STATE, st)
    return f"deleted {b}" if b else "nothing to drop"
