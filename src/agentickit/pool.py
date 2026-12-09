"""v0.79 reused worktrees: a project can keep a few worktrees and run each ticket in a free one instead of a new one.

Why: an engine like Unity keeps a large cache (Library/) per folder, ignored by git. A new worktree per ticket rebuilds
it every time (minutes); a reused worktree keeps it, so a ticket only re-imports what changed.

`worktree.mode`: fresh (default — a worktree per ticket, removed after it lands) | reused (`worktree.pool_size`
worktrees, default 2, named pool-1…). A ticket with a `worktree: fresh` detail line still gets its own.
Claude Code keeps its prompt cache per folder, so in a reused worktree a session's fixed start (system prompt, tools)
is read from the cache instead of written again.

Before a ticket starts in a reused worktree the kit resets it: `git reset --hard` and `git clean -fd`. That removes
leftovers git sees (changed and new files) and keeps everything .gitignore lists (Library/, node_modules/, build caches)
— which is the point. A worktree holding another ticket's unfinished work (handed off, waiting for you) is busy; when
every one is busy the ticket waits with the reason.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .worktrees import WT_ROOT, _run, ensure_worktree, is_git_repo, real_changes, safe_name, ticket_branch

MODES = ("fresh", "reused")


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        w = (load_config(Path(workdir)) or {}).get("worktree") or {}
    except Exception:
        w = {}
    mode = str(w.get("mode") or "fresh").lower()
    try:
        size = max(1, min(8, int(w.get("pool_size") or 2)))
    except (TypeError, ValueError):
        size = 2
    return {"mode": mode if mode in MODES else "fresh", "size": size, "chosen": bool(w.get("mode_chosen")),
            "lend_parked": bool(w.get("lend_parked", True))}


def _state_path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "pool.json"


def load(workdir: Path) -> dict:
    try:
        return json.loads(_state_path(workdir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(workdir: Path, st: dict) -> None:
    p = _state_path(workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    from .fsutil import replace as _replace
    _replace(tmp, p)


def slot_names(size: int) -> list[str]:
    return [f"pool-{i}" for i in range(1, size + 1)]


def slot_path(workdir: Path, slot: str) -> Path:
    return Path(workdir) / WT_ROOT / safe_name(slot)


def own_fresh(workdir: Path, ticket: str) -> Path | None:
    """v0.80.69 the ticket's own worktree from before the project moved to reused worktrees (it holds the ticket's
    branch, so no reused one could take that branch). A ticket that has one finishes in it."""
    p = Path(workdir) / WT_ROOT / safe_name(f"ticket-{ticket}")
    return p if (p / ".git").exists() else None


def wants_fresh(detail: str) -> bool:
    import re
    return bool(re.search(r"^\s*worktree\s*:\s*fresh\b", detail or "", re.M | re.I))


class Busy(Exception):
    pass


# v0.80.1: one ticket per folder. Two tickets starting together used to read the same state, both see pool-1 free,
# and both run in it. Acquire / release now run under one lock, and a slot handed out stays "held" in memory until
# its run ends — whatever the fleet list or the state file say in between.
_LOCK = threading.RLock()
_HELD: dict[str, dict[str, str]] = {}     # workdir → {slot: ticket} for runs that are live in this daemon


def _held(workdir: Path) -> dict[str, str]:
    return _HELD.setdefault(str(Path(workdir).resolve()), {})


def held(workdir: Path) -> dict[str, str]:
    with _LOCK:
        return dict(_held(workdir))


def run_ended(workdir: Path, ticket: str) -> None:
    """The ticket's run is over (landed, handed off, held, stopped, crashed): its slot is no longer live. The slot
    stays the ticket's while it holds unfinished work; without work the next ticket may take it."""
    with _LOCK:
        h = _held(workdir)
        for n in [n for n, t in h.items() if t == ticket]:
            h.pop(n, None)


def _finished(workdir: Path):
    """Tickets that are done on the board, and the set of all ids (None when the board can't be read)."""
    try:
        from .backlog import load_backlog
        bl = load_backlog(Path(workdir) / "BACKLOG.md")
        return {t.id for t in bl.tickets if t.status == "done"}, {t.id for t in bl.tickets}
    except Exception:
        return None


def _stale(workdir: Path, st: dict) -> bool:
    """A slot whose ticket is done, or no longer on the board (cancelled / deleted), is free. True when st changed."""
    fin = _finished(workdir)
    if not fin:
        return False
    done, known = fin
    if not known:
        return False
    changed = False
    h = _held(workdir)
    for n, v in list(st.items()):
        t = (v or {}).get("ticket") or ""
        if t and t not in h.values() and (t in done or t not in known):
            st[n] = {"ticket": "", "since": time.time(), "last": t}
            changed = True
    return changed


def _parked(workdir: Path, slot: str, holder: str) -> bool:
    """v0.80.15: may this folder be lent while `holder` is parked? Yes when nothing in it can be lost and its ticket
    is not about to run again: the tree is clean (every change is committed), it sits on the holder's own branch (so the
    commits have a name to come back to), and the holder waits on you — a merge card, a question, a block — rather
    than on its next run. The holder takes any free folder when it continues."""
    if not holder or not settings(workdir).get("lend_parked", True):
        return False
    p = slot_path(workdir, slot)
    if not p.exists():
        return False
    rc, out = _run(["git", "-C", str(p), "status", "--porcelain"], Path(workdir))
    if rc != 0 or real_changes(p, out):
        return False
    rc, cur = _run(["git", "-C", str(p), "rev-parse", "--abbrev-ref", "HEAD"], Path(workdir))
    if rc != 0 or cur.strip() != f"afk/{holder}":
        return False
    try:
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(holder)
        status = getattr(t, "status", "") if t else ""
    except Exception:
        return False
    return status in ("blocked", "in_progress", "review")     # todo / handoff run again by themselves: they keep their folder


def acquire(workdir: Path, ticket: str, base: str = "", live: set[str] | None = None) -> tuple[Path, str]:
    """(worktree path, what happened) for `ticket`. Its own slot again if it has one (a resumed ticket keeps its work);
    else a free slot, reset and put on the ticket's branch. Raises Busy when no slot can take it."""
    w = Path(workdir)
    if not is_git_repo(w):
        return w, "not a git repo — running in the main folder"
    with _LOCK:
        s = settings(w)
        st = load(w)
        if _stale(w, st):
            _save(w, st)
        names = slot_names(s["size"])
        h = _held(w)
        live = set(live or ()) | set(h.values())
        mine = next((n for n in names if (st.get(n) or {}).get("ticket") == ticket), None)
        if mine and h.get(mine) not in (None, ticket):
            mine = None
        if mine:
            if h.get(mine) == ticket:
                raise Busy(f"{ticket} is already running in {mine}")
            p = ensure_worktree(w, mine)
            r = ticket_branch(p, ticket, base)
            if r in ("dirty", "failed"):
                raise Busy(f"{mine} holds {ticket}'s earlier work but couldn't be put on its branch afk/{ticket} ({r}: "
                           "uncommitted changes on another branch, or git refused) — open the folder, commit or discard, then start it again")
            h[mine] = ticket
            return p, f"{mine} (its own, kept)"
        why = []
        for n in names:
            rec = st.get(n) or {}
            holder = rec.get("ticket") or ""
            if n in h:
                why.append(f"{n}: {h[n]} is running"); continue
            if holder and holder != ticket and (holder in live or _has_work(w, n)):
                why.append(f"{n}: {holder}" + (" is running" if holder in live else " has unfinished work")); continue
            if not holder and not rec.get("last") and _has_work(w, n):
                # a folder the pool has no record of (state file lost, or made by hand) — never wipe work on a guess
                why.append(f"{n}: has work the kit has no record of"); continue
            p = ensure_worktree(w, n)
            if p == w:
                why.append(f"{n}: couldn't be created"); continue
            _reset(p)
            r = ticket_branch(p, ticket, base)
            if r in ("dirty", "failed"):   # never run a ticket on another ticket's branch — try the next one
                why.append(f"{n}: couldn't switch to afk/{ticket} ({r})"); continue
            st[n] = {"ticket": ticket, "since": time.time()}
            _save(w, st)
            h[n] = ticket
            return p, f"{n} (reset{', ' + r if r not in ('same', 'created') else ''})"
        for n in names:                      # v0.80.15: nothing free — borrow a folder whose ticket is parked with its work committed
            rec = st.get(n) or {}
            holder = rec.get("ticket") or ""
            if n in h or not holder or holder == ticket or holder in live or not _parked(w, n, holder):
                continue
            p = ensure_worktree(w, n)
            r = ticket_branch(p, ticket, base)
            if r in ("dirty", "failed"):
                continue
            st[n] = {"ticket": ticket, "since": time.time(), "lent_from": holder}
            _save(w, st)
            h[n] = ticket
            return p, f"{n} (lent: {holder} is parked with its work committed on afk/{holder})"
        raise Busy(f"no reused worktree is free ({'; '.join(why)}) — this ticket waits for one to land, "
                   "or raise worktree.pool_size (Settings → Advanced)")


def can_take(workdir: Path, ticket: str) -> tuple[bool, str]:
    """v0.80.2: would acquire() find a folder for `ticket` right now? Nothing is changed. (True, '') or (False, why)."""
    w = Path(workdir)
    if not is_git_repo(w):
        return True, ""
    with _LOCK:
        s, st = settings(w), load(w)
        _stale(w, st)
        h = _held(w)
        live = set(h.values())
        why = []
        for n in slot_names(s["size"]):
            rec = st.get(n) or {}
            holder = rec.get("ticket") or ""
            if n in h:
                if h[n] == ticket:
                    return False, f"{ticket} is already running in {n}"
                why.append(f"{n}: {h[n]} is running"); continue
            if holder == ticket:
                return True, ""
            if holder and (holder in live or _has_work(w, n)):
                why.append(f"{n}: {holder} has unfinished work"); continue
            if not holder and not rec.get("last") and _has_work(w, n):
                why.append(f"{n}: has work the kit has no record of"); continue
            return True, ""
        for n in slot_names(s["size"]):
            holder = (st.get(n) or {}).get("ticket") or ""
            if n not in h and holder and holder not in live and _parked(w, n, holder):
                return True, ""
        return False, (f"no reused worktree is free ({'; '.join(why)}) — this ticket waits for one to land, "
                       "or raise worktree.pool_size (Settings → Advanced)")


def free(workdir: Path, slot: str, force: bool = False) -> dict:
    """You free a slot by hand. Refused while its ticket is running; with uncommitted changes only when force (they are
    dropped at the next reset). Commits stay on the ticket's branch."""
    w = Path(workdir)
    with _LOCK:
        if slot not in slot_names(settings(w)["size"]):
            return {"ok": False, "why": "no such reused worktree"}
        if slot in _held(w):
            return {"ok": False, "why": f"{_held(w)[slot]} is running in {slot} — stop the run first"}
        st = load(w)
        t = (st.get(slot) or {}).get("ticket") or ""
        dirty = _dirty(w, slot)
        if dirty and not force:
            return {"ok": False, "dirty": True, "ticket": t,
                    "why": f"{slot} has uncommitted changes" + (f" from {t}" if t else "") + " — they are dropped when the next ticket takes it"}
        st[slot] = {"ticket": "", "since": time.time(), "last": t or (st.get(slot) or {}).get("last") or "freed"}
        _save(w, st)
        return {"ok": True, "slot": slot, "was": t}


def _dirty(workdir: Path, slot: str) -> bool:
    p = slot_path(workdir, slot)
    if not p.exists():
        return False
    rc, out = _run(["git", "-C", str(p), "status", "--porcelain"], Path(workdir))
    return rc == 0 and bool(real_changes(p, out))


def _has_work(workdir: Path, slot: str) -> bool:
    """Uncommitted changes, or commits on its branch that haven't landed: the previous ticket isn't finished."""
    p = slot_path(workdir, slot)
    if not p.exists():
        return False
    rc, out = _run(["git", "-C", str(p), "status", "--porcelain"], Path(workdir))
    if rc == 0 and real_changes(p, out):   # v0.80.10: line-ending-only "changes" are not work
        return True
    try:
        from .branches import integration_branch
        base = integration_branch(Path(workdir), "")
    except Exception:
        base = ""
    if base:
        rc, out = _run(["git", "-C", str(p), "rev-list", "--count", f"{base}..HEAD"], Path(workdir))
        if rc == 0 and out.strip().isdigit() and int(out.strip()) > 0:
            return True
    return False


def _reset(p: Path) -> None:
    """Drop what git sees as changed or new; keep what .gitignore lists (the engine's cache)."""
    _run(["git", "reset", "--hard", "-q"], p)
    _run(["git", "clean", "-fdq"], p)


def release(workdir: Path, ticket: str) -> str:
    """After the ticket lands: its slot becomes free (the worktree and its cache stay)."""
    w = Path(workdir)
    with _LOCK:
        run_ended(w, ticket)
        st = load(w)
        for n, v in list(st.items()):
            if (v or {}).get("ticket") == ticket:
                st[n] = {"ticket": "", "since": time.time(), "last": ticket}
                _save(w, st)
                return n
    return ""


def status(workdir: Path) -> list[dict]:
    w = Path(workdir)
    s, st = settings(w), load(w)
    h = held(w)
    return [{"slot": n, "path": str(slot_path(w, n)), "exists": slot_path(w, n).exists(),
             "ticket": (st.get(n) or {}).get("ticket") or "", "last": (st.get(n) or {}).get("last") or "",
             "running": n in h}
            for n in slot_names(s["size"])]


# ---------------- which one fits this project ----------------
def recommend(workdir: Path) -> dict:
    """{mode, why, engine} — reused when the project builds a big ignored cache per folder."""
    w = Path(workdir)
    if (w / "ProjectSettings" / "ProjectVersion.txt").exists():
        return {"mode": "reused", "engine": "unity",
                "why": "a Unity project: every new worktree re-imports Library/ (minutes); a reused one keeps it"}
    if any(w.glob("*.uproject")):
        return {"mode": "reused", "engine": "unreal",
                "why": "an Unreal project: every new worktree rebuilds DerivedDataCache/ and Intermediate/; a reused one keeps them"}
    if (w / "pubspec.yaml").exists() and (w / "android").is_dir():
        return {"mode": "reused", "engine": "flutter",
                "why": "a Flutter app: each new worktree rebuilds its Gradle / iOS build folders"}
    return {"mode": "fresh", "engine": "", "why": "nothing heavy to rebuild per folder — a clean worktree per ticket is simplest"}
