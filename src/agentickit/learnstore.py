"""v0.62.1 learnings store (the learnings feature): agents' `LEARNING:` lines as claims, promoted, filed, archived.

Moved out of brain.py so a build without the learnings feature carries none of it. Core reaches this only through the
learnings plugin's services (ext.py); lessons go to the shared brain's folder when that feature is on and linked.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .brain import settings, _lock, LEARN_RE  # noqa: F401  (the vault side of filing)


def shared_dir(w: Path):
    """The shared brain's folder when that feature is on and linked (lessons are filed there), else None."""
    from . import ext as _ext
    return _ext.call("brain.shared_dir", w, default=None)


def _auto_push(w: Path) -> None:
    from . import ext as _ext
    _ext.call("brain.shared_auto_push", w)


def learnings(text: str) -> list[str]:
    seen, out = set(), []
    for m in LEARN_RE.finditer(text or ""):
        s = m.group(1).strip()[:400]
        if s and s.lower() not in seen:
            seen.add(s.lower()); out.append(s)
    return out


def _learn_file(w: Path) -> tuple[Path, str]:
    sd = shared_dir(w)
    if sd:
        return sd / "learnings" / f"{w.name}.md", f"---\ntype: learnings\norigin: {w.name}\ntags: [learnings]\n---\n# Learnings from {w.name}\n\n"
    return w / ".brain" / "wiki" / "learnings.md", ("---\ntype: learnings\ntags: [learnings]\n---\n# Learnings\n\n"
                                                   "Append-only; written by the kit from agents' `LEARNING:` lines once verified.\n\n")


def _append_verified(w: Path, rows: list[str]) -> int:
    p, head = _learn_file(w)
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        old = p.read_text(encoding="utf-8") if p.exists() else head
        new = [r for r in rows if r.split(": ", 1)[-1] not in old]
        if new:
            p.write_text(old.rstrip("\n") + "\n" + "\n".join(new) + "\n", encoding="utf-8")
    if new:
        _auto_push(w)
    return len(new)


# ---------- v0.27.1: proposed -> verified (agents' notes become trusted facts only after a check) ----------
# A `LEARNING:` line is a claim. It is held in `.agentickit/learnings.json` (mirrored to
# `.brain/wiki/learnings-proposed.md` for Obsidian) and promoted to the learnings file only when
#   * `verify_after` different tickets propose the same lesson (word overlap >= 0.6), or
#   * you verify it (dashboard / `POST /api/brain/learnings/{id}/verify`).
# Rejected lessons are kept (so the same claim isn't re-proposed forever). `learnings_gate: off` = the old behaviour.
_WORD = re.compile(r"[a-z0-9]+")


def _words(t: str) -> set:
    return {x for x in _WORD.findall(t.lower()) if len(x) > 2}


_CODE = re.compile(r"`([^`]{3,80})`")


def _similar(a: str, b: str) -> bool:
    A, B = _words(a), _words(b)
    if not (A and B):
        return False
    r = len(A & B) / max(1, min(len(A), len(B)))
    if r >= .6:
        return True
    # v0.80.47 paraphrases of one lesson: the same code symbol and most of the words (seen: 14 near-identical lessons)
    ca, cb = {x.lower() for x in _CODE.findall(a)}, {x.lower() for x in _CODE.findall(b)}
    return bool(ca & cb) and r >= .45


def _store(w: Path) -> Path:
    return w / ".agentickit" / "learnings.json"


def load_proposals(w: Path) -> dict:
    try:
        return json.loads(_store(w).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"items": []}


def _save(w: Path, data: dict) -> None:
    p = _store(w); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(data, indent=1), encoding="utf-8"); tmp.replace(p)
    md = w / ".brain" / "wiki" / "learnings-proposed.md"
    try:
        md.parent.mkdir(parents=True, exist_ok=True)
        rows = [f"- [{'x' if i['state'] == 'verified' else ' '}] {i['text']} — {', '.join(i['tickets'])} ({i['state']})"
                for i in data["items"] if i["state"] != "rejected"]
        md.write_text("---\ntype: learnings-proposed\ntags: [learnings]\n---\n# Proposed learnings\n\n"
                      "Claims from agents' `LEARNING:` lines. One becomes a learning when another ticket proposes the same "
                      "lesson or you verify it on the brain monitor. Written by the kit — edits here are overwritten.\n\n"
                      + "\n".join(rows) + "\n", encoding="utf-8")
    except OSError:
        pass


def _row(i: dict) -> str:
    return f"- {i['first'][:10]} {', '.join(i['tickets'][:3])}: {i['text']}"


def _promoted_this_week(data: dict) -> int:
    cut = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    return sum(1 for i in data["items"] if i["state"] == "verified" and i.get("how", "").endswith("tickets")
               and (i.get("promoted") or "") >= cut)


def propose(w: Path, ticket: str, items: list[str], agent: str = "", seen_lessons: bool = False, task: str = "") -> dict:
    """File claims; returns {"proposed": n_new, "verified": n_promoted}.
    v0.40.2: a ticket whose agents read the learnings files (`seen_lessons`) is recorded but doesn't count toward
    `verify_after` — repeating a lesson you were shown isn't evidence for it. At most `promote_per_week` claims are
    promoted on their own each week (the rest wait); every claim keeps where it came from (`sources`)."""
    cfg = settings(w); need = max(1, int(cfg.get("verify_after") or 2))
    cap = int(cfg.get("promote_per_week", 3) or 0)
    now = datetime.now().isoformat(timespec="seconds"); added = promoted = 0
    from . import ext as _ext   # v0.62: classes and areas come from the learnings plugin (none when it is absent)
    mods = _ext.call("brain.lesson_modules", w, default={})
    auto_on = bool(cfg.get("auto_accept", True)); auto_cap = int(cfg.get("auto_accept_per_week", 20) or 0)
    wk = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    with _lock:
        data = load_proposals(w)
        verified_texts = [i["text"] for i in data["items"] if i.get("state") == "verified"]
        from .lessons import about_kit as _about_kit
        for t in items:
            hit = next((i for i in data["items"] if i["text"].lower() == t.lower() or _similar(i["text"], t)), None)
            if hit is None:
                import hashlib
                hit = {"id": hashlib.sha1(t.lower().encode()).hexdigest()[:10], "text": t, "tickets": [], "agents": [],
                       "first": now, "last": now, "state": "proposed", "how": "", "sources": []}
                data["items"].append(hit); added += 1
            if hit["state"] in ("proposed", "kit") and _about_kit(hit["text"]):   # v0.80.47 (BUGS-T13) a kit issue
                hit["state"], hit["how"] = "kit", "about the kit — in kit issues"
                if not hit.get("kit_version"):
                    from . import __version__ as _kv
                    hit["kit_version"] = _kv
                if ticket and ticket not in hit["tickets"]:
                    hit["tickets"].append(ticket)
                hit["last"] = now
                continue
            hit.setdefault("sources", [])
            if ticket and not any(x.get("ticket") == ticket for x in hit["sources"]):
                hit["sources"].append({"ticket": ticket, "agent": agent, "task": task, "at": now, "seen_lessons": bool(seen_lessons),
                                       "origin": "agent LEARNING line"})
            if ticket and ticket not in hit["tickets"]:
                hit["tickets"].append(ticket)
            if agent and agent not in hit["agents"]:
                hit["agents"].append(agent)
            hit["last"] = now
            # v0.59: routine (narrow, concrete) or critical (needs you) — fixed rules, see lessons.py
            hit["class"], hit["why"] = _ext.call("brain.lesson_class", w, hit["text"], [t for t in verified_texts if t != hit["text"]], default=("routine", []))
            hit["area"] = _ext.call("brain.lesson_area", w, hit["tickets"], hit["text"], mods, default={})
            if hit["state"] == "proposed" and hit["class"] == "routine" and auto_on:
                n_auto = sum(1 for i in data["items"] if i.get("how") == "auto · routine" and (i.get("promoted") or "") >= wk)
                if auto_cap and n_auto >= auto_cap and len(set(hit["tickets"])) < 2:   # v0.80.47 2+ tickets: file it now
                    hit["how"] = "waiting: weekly auto-accept cap"
                else:
                    hit["state"], hit["how"], hit["promoted"] = "verified", "auto · routine", now
                    promoted += _append_verified(w, [_row(hit)])
                    verified_texts.append(hit["text"])
                continue
            if hit["class"] == "critical" and hit["state"] == "proposed":
                hit["how"] = "needs you: " + ", ".join(hit["why"])[:160]
                continue                  # v0.59: a critical lesson is never promoted by repetition alone
            srcd = {x["ticket"] for x in hit["sources"]}
            clean = {x["ticket"] for x in hit["sources"] if not x.get("seen_lessons")} | {tk for tk in hit["tickets"] if tk not in srcd}
            if hit["state"] == "proposed" and len(clean) >= need:
                if cap and _promoted_this_week(data) >= cap:
                    hit["how"] = "waiting: weekly promotion cap"
                    continue
                hit["state"], hit["how"], hit["promoted"] = "verified", f"{len(clean)} tickets", now
                promoted += _append_verified(w, [_row(hit)])
        _save(w, data)
    return {"proposed": added, "verified": promoted}


def decide(w: Path, lid: str, verify: bool) -> dict | None:
    with _lock:
        data = load_proposals(w)
        i = next((x for x in data["items"] if x["id"] == lid), None)
        if i is None:
            return None
        if verify and i["state"] != "verified":
            i["state"], i["how"] = "verified", "by you"
            _append_verified(w, [_row(i)])
        elif not verify:
            i["state"], i["how"] = "rejected", "by you"
        _save(w, data)
        return i


def record_learnings(workdir: Path, ticket: str, text: str, agent: str = "", seen_lessons: bool = False, task: str = "") -> int:
    """File a run's LEARNING lines: as proposals (default) or straight into the learnings file
    (`brain.learnings_gate: off`). Returns how many were new."""
    w = Path(workdir)
    cfg = settings(w)
    items = learnings(text)
    if not items or not cfg["learnings"]:
        return 0
    if str(cfg.get("learnings_gate", "verify")).lower() != "off":
        return propose(w, ticket, items, agent, seen_lessons=seen_lessons, task=task)["proposed"]
    day = datetime.now().strftime("%Y-%m-%d")
    return _append_verified(w, [f"- {day} {ticket}: {s}" for s in items])


# ---------- v0.54.1: remove learnings (delete or archive, one, several or all) with a one-step undo ----------
# Filed learnings are the `- ` lines of the learnings file (the shared one when a shared brain is linked). Archive moves
# a line to `.agentickit/learnings-archive.md` (agents never read .agentickit/); delete drops it. Either way the claim
# is marked in learnings.json so the same lesson isn't proposed again, and the state before the change is kept in
# `.agentickit/learnings-undo.json` so `undo` puts it back.
def _lid(line: str) -> str:
    import hashlib
    return hashlib.sha1(line.strip().encode("utf-8")).hexdigest()[:10]


def filed(w: Path) -> dict:
    p, _ = _learn_file(w)
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    items = []
    for ln in lines:
        if ln.startswith("- ") and ln.strip() != "-":
            body = ln[2:].strip()
            text = body.split(": ", 1)[-1] if re.match(r"^\d{4}-\d{2}-\d{2}\b", body) else body
            items.append({"id": _lid(ln), "text": text, "line": ln})
    try:
        arch = (w / ".agentickit" / "learnings-archive.md").read_text(encoding="utf-8").count("\n- ")
    except OSError:
        arch = 0
    return {"path": str(p.relative_to(w)) if str(p).startswith(str(w)) else str(p), "items": items, "archived": arch}


def _backup(w: Path) -> None:
    p, _ = _learn_file(w)
    snap = {"at": datetime.now().isoformat(timespec="seconds"),
            "file": p.read_text(encoding="utf-8") if p.exists() else None, "path": str(p),
            "proposals": load_proposals(w),
            "archive": (w / ".agentickit" / "learnings-archive.md").read_text(encoding="utf-8")
            if (w / ".agentickit" / "learnings-archive.md").exists() else None}
    b = w / ".agentickit" / "learnings-undo.json"
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_text(json.dumps(snap), encoding="utf-8")


def remove(w: Path, ids: list[str] | None = None, mode: str = "archive", everything: bool = False) -> dict:
    """Remove filed learnings (by id from `filed`) and/or proposed ones (by their learnings.json id)."""
    if mode not in ("archive", "delete"):
        raise ValueError("mode is archive or delete")
    ids = set(ids or [])
    with _lock:
        _backup(w)
        p, head = _learn_file(w)
        lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
        gone, keep = [], []
        for ln in lines:
            if ln.startswith("- ") and (everything or _lid(ln) in ids):
                gone.append(ln)
            else:
                keep.append(ln)
        if gone:
            p.write_text("\n".join(keep).rstrip("\n") + "\n", encoding="utf-8")
        data = load_proposals(w)
        gone_text = [g[2:].split(": ", 1)[-1] for g in gone]
        n_prop = 0
        for i in data["items"]:
            hit = i["id"] in ids or (everything and i["state"] in ("proposed", "verified")) or any(i["text"] == t for t in gone_text)
            if hit and i["state"] not in ("deleted", "archived"):
                if i["state"] == "proposed":
                    n_prop += 1
                i["prev_state"] = i["state"]
                i["state"], i["how"] = ("archived" if mode == "archive" else "deleted"), "by you"
        _save(w, data)
        if mode == "archive" and (gone or n_prop):
            ap = w / ".agentickit" / "learnings-archive.md"
            old = ap.read_text(encoding="utf-8") if ap.exists() else "# Archived learnings\n\nRemoved from what agents read; kept here.\n"
            stamp = datetime.now().strftime("%Y-%m-%d")
            extra = [f"- archived {stamp}: {g[2:]}" for g in gone] + [f"- archived {stamp} (proposed): {i['text']}" for i in data["items"]
                                                                    if i.get("state") == "archived" and i.get("prev_state") == "proposed"
                                                                    and (i["id"] in ids or everything)]
            ap.write_text(old.rstrip("\n") + "\n" + "\n".join(extra) + "\n", encoding="utf-8")
    if gone:
        _auto_push(w)
    return {"removed": len(gone), "proposed_removed": n_prop, "mode": mode}


_ARCH_RE = re.compile(r"^- archived (\d{4}-\d{2}-\d{2})( \(proposed\))?: (.*)$")


def archived(w: Path) -> dict:
    """v0.56.2: the archive file as rows: {id, at, proposed, text}, newest first."""
    ap = w / ".agentickit" / "learnings-archive.md"
    try:
        lines = ap.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    out = []
    for ln in lines:
        m = _ARCH_RE.match(ln)
        if not m:
            continue
        body = m.group(3)
        text = body.split(": ", 1)[-1] if re.match(r"^\d{4}-\d{2}-\d{2}\b", body) else body
        out.append({"id": _lid(ln), "at": m.group(1), "proposed": bool(m.group(2)), "text": text})
    out.reverse()
    return {"items": out}


def restore(w: Path, ids: list[str] | None = None, everything: bool = False) -> dict:
    """v0.56.2: put archived learnings back. A filed one returns to the learnings file as it was;
    a waiting one goes back to waiting. One step of undo, like remove."""
    ids = set(ids or [])
    ap = w / ".agentickit" / "learnings-archive.md"
    if not ap.exists():
        return {"restored": 0}
    with _lock:
        _backup(w)
        lines = ap.read_text(encoding="utf-8").splitlines()
        keep, back, back_prop = [], [], []
        for ln in lines:
            m = _ARCH_RE.match(ln)
            if m and (everything or _lid(ln) in ids):
                (back_prop if m.group(2) else back).append(m.group(3))
            else:
                keep.append(ln)
        if not back and not back_prop:
            return {"restored": 0}
        ap.write_text("\n".join(keep).rstrip("\n") + "\n", encoding="utf-8")
        if back:
            p, head = _learn_file(w)
            old = p.read_text(encoding="utf-8") if p.exists() else (head or "")
            have = set(old.splitlines())
            add = [f"- {b}" for b in back if f"- {b}" not in have]
            if add:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(old.rstrip("\n") + "\n" + "\n".join(add) + "\n", encoding="utf-8")
        data = load_proposals(w)
        texts = set(back_prop) | {b.split(": ", 1)[-1] for b in back}
        for i in data["items"]:
            if i.get("state") == "archived" and i.get("text") in texts:
                i["state"] = i.pop("prev_state", None) or ("proposed" if i["text"] in back_prop else "verified")
                i["how"] = "restored by you"
        _save(w, data)
    if back:
        _auto_push(w)
    return {"restored": len(back) + len(back_prop)}


def undo(w: Path) -> dict:
    b = w / ".agentickit" / "learnings-undo.json"
    try:
        snap = json.loads(b.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "error": "nothing to undo"}
    with _lock:
        p = Path(snap["path"])
        if snap.get("file") is None:
            if p.exists():
                p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(snap["file"], encoding="utf-8")
        _save(w, snap.get("proposals") or {"items": []})
        ap = w / ".agentickit" / "learnings-archive.md"
        if snap.get("archive") is None:
            if ap.exists():
                ap.unlink()
        else:
            ap.write_text(snap["archive"], encoding="utf-8")
        b.unlink()
    return {"ok": True, "restored": snap.get("at")}


# ---------- v0.80.47 (BUGS-T16) tool lessons shared across this PC's projects ----------
# A verified lesson about tools, the shell or the OS (lessons.is_tool) is copied to a per-PC store; other projects get it
# as a PROPOSAL marked "from another project" — never verified on arrival (their own tickets or you confirm it).
def _pc_store() -> Path:
    import os
    d = os.environ.get("AGENTICKIT_HOME")
    return (Path(d) if d else Path.home() / ".agentickit") / "lessons" / "tools.json"


def share_tools(w: Path) -> dict:
    """Export this project's verified tool lessons, import the other projects' as proposals. {"out": n, "in": n}."""
    from .lessons import about_kit, is_tool
    if not settings(w).get("share_tool_lessons", True):
        return {"out": 0, "in": 0}
    me = w.name
    p = _pc_store()
    try:
        store = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        store = {}
    n_out = n_in = 0
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        data = load_proposals(w)
        for i in data["items"]:
            t = i.get("text", "")
            if i.get("state") != "verified" or not is_tool(t) or about_kit(t) or i.get("shared_from"):
                continue
            k = next((k for k, v in store.items() if _similar(v["text"], t)), None)
            if k is None:
                store[i["id"]] = {"text": t, "projects": [me], "first": now}
                n_out += 1
            elif me not in store[k]["projects"]:
                store[k]["projects"].append(me)
        for k, v in store.items():
            if me in v["projects"] or any(_similar(i["text"], v["text"]) for i in data["items"]):
                continue
            data["items"].append({"id": k, "text": v["text"], "tickets": [], "agents": [], "first": now, "last": now,
                                  "state": "proposed", "class": "routine", "why": [],
                                  "how": "from another project: " + ", ".join(v["projects"][:3]),
                                  "shared_from": v["projects"][:3], "area": {"modules": [], "paths": [], "tool": True},
                                  "sources": [{"ticket": "", "agent": "", "task": "", "at": now, "seen_lessons": False,
                                               "origin": "another project on this PC"}]})
            n_in += 1
        if n_in:
            _save(w, data)
    if n_out:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            from .fsutil import write_text_atomic   # v0.80.52 shared by this PC's projects
            write_text_atomic(p, json.dumps(store, indent=1))
        except OSError:
            pass
    return {"out": n_out, "in": n_in}
