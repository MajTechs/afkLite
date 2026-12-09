"""v0.80.49 "pause now": stop the live runs as well as new starts; each continues on resume.

A Claude manager run keeps its session: the next start of that ticket in the same worktree resumes it (`--resume`)
with a short "you were paused, carry on" prompt — when the session file is still there; otherwise (and for a kit
pipeline run, whose stages are separate sessions) the ticket starts fresh with the salvage note of where it stopped.
Records live in `.agentickit/paused_runs.json`, one per ticket, taken (removed) when the ticket starts again.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

CONTINUE_PROMPT = ("The owner paused this run (\"pause now\") and has resumed it. Continue the same ticket from where you "
                   "stopped: check `git status` and your last steps, then carry on to the end and finish with your RESULT "
                   "block as before. Nothing about the ticket changed.")


def _path(w: Path) -> Path:
    return Path(w) / ".agentickit" / "paused_runs.json"


def load(w: Path) -> dict:
    try:
        return json.loads(_path(w).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(w: Path, d: dict) -> None:
    p = _path(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(p)


def record(w: Path, ticket: str, info: dict) -> None:
    if not ticket:
        return
    d = load(w)
    d[ticket] = {**info, "at": info.get("at") or time.time()}
    _save(w, d)


def take(w: Path, ticket: str) -> dict | None:
    """The paused-run record for this ticket (removed), or None."""
    d = load(w)
    r = d.pop(ticket, None) if ticket else None
    if r is not None:
        _save(w, d)
    return r


def tickets(w: Path) -> list[str]:
    return list(load(w).keys())


def session_exists(sid: str) -> bool:
    """Is Claude Code's transcript for this session still on disk (`--resume` fails without it)?"""
    if not sid:
        return False
    roots = [Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects"] if os.environ.get("CLAUDE_CONFIG_DIR") else []
    roots.append(Path.home() / ".claude" / "projects")
    for r in roots:
        try:
            if any(r.glob(f"*/{sid}.jsonl")):
                return True
        except OSError:
            continue
    return False


def resume_args(w: Path, ticket: str, cwd: str, pipeline: bool) -> tuple[str, str] | None:
    """(session_id, prompt) when this start should resume a paused session; None otherwise. Takes the record either way."""
    r = take(w, ticket)
    if not r or pipeline or r.get("kind") != "session":
        return None
    sid = str(r.get("session_id") or "")
    try:
        same = Path(r.get("cwd") or "").resolve() == Path(cwd).resolve()
    except OSError:
        same = False
    if not same or not session_exists(sid):
        return None
    return sid, str(r.get("prompt") or CONTINUE_PROMPT)
