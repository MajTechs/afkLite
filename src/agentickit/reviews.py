"""v0.36 inline diff review: your line comments on a ticket's branch become the coder's rework brief.

A comment is {id, file, line, side ('+' new line / '-' old line / ' ' context), code (the line's text), text,
status: open | sent | resolved, round, t}. Stored in `.agentickit/reviews/<ticket>.json`.

  open      written, not sent yet
  sent      went to the coder in rework round N (still holds the merge)
  resolved  you checked the fix and closed it

While any comment is open or sent, the ticket's merge is held: the kit merge gate gets a failing `review` check
(so auto-merge waits) and approving it is refused until you resolve them. `send` withdraws a waiting gate and
starts a rework run on the same branch with the comments as its brief.
"""
from __future__ import annotations

import json
import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
import time
import uuid
from pathlib import Path

_lock = threading.Lock()
MAX_DIFF_LINES = 6000


def _path(workdir: Path, ticket: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", ticket).strip("-") or "ticket"
    return Path(workdir) / ".agentickit" / "reviews" / f"{safe}.json"


def load(workdir: Path, ticket: str) -> list[dict]:
    try:
        return json.loads(_path(workdir, ticket).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save(workdir: Path, ticket: str, rows: list[dict]) -> None:
    p = _path(workdir, ticket)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


def add(workdir: Path, ticket: str, file: str, line: int, side: str, text: str, code: str = "") -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("comment text required")
    c = {"id": uuid.uuid4().hex[:8], "file": str(file)[:400], "line": int(line or 0), "side": side if side in ("+", "-", " ") else " ",
         "code": str(code)[:400], "text": text[:4000], "status": "open", "round": 0, "t": time.time()}
    with _lock:
        rows = load(workdir, ticket)
        rows.append(c)
        _save(workdir, ticket, rows)
    return c


def set_status(workdir: Path, ticket: str, cid: str, status: str) -> dict:
    if status not in ("open", "resolved"):
        raise ValueError("status must be open or resolved")
    with _lock:
        rows = load(workdir, ticket)
        hit = next((r for r in rows if r["id"] == cid), None)
        if not hit:
            raise KeyError(cid)
        hit["status"] = status
        hit["t_status"] = time.time()
        _save(workdir, ticket, rows)
    return hit


def delete(workdir: Path, ticket: str, cid: str) -> None:
    with _lock:
        rows = [r for r in load(workdir, ticket) if not (r["id"] == cid and r["status"] == "open")]
        _save(workdir, ticket, rows)


def holding(workdir: Path, ticket: str) -> list[dict]:
    """Comments that hold the merge (open or sent to the coder, not yet resolved by you)."""
    return [r for r in load(workdir, ticket) if r.get("status") in ("open", "sent")]


def mark_sent(workdir: Path, ticket: str) -> tuple[int, list[dict]]:
    with _lock:
        rows = load(workdir, ticket)
        rnd = max([r.get("round", 0) for r in rows] or [0]) + 1
        sent = [r for r in rows if r["status"] == "open"]
        for r in sent:
            r["status"] = "sent"
            r["round"] = rnd
        _save(workdir, ticket, rows)
    return rnd, sent


def brief(ticket: str, title: str, comments: list[dict], rnd: int) -> str:
    lines = [f"Work ONLY ticket {ticket} — {title}.",
             f"REWORK ROUND {rnd} FROM THE OWNER'S DIFF REVIEW. The branch already holds your earlier work; address every "
             "comment below on it (each names the file and the line it is about), then the normal stages run again. "
             "Do not pick any other ticket.", ""]
    for c in comments:
        where = f"{c['file']}:{c['line']}" if c.get("line") else c["file"]
        code = f"  `{c['code'].strip()[:160]}`" if c.get("code") else ""
        lines.append(f"- {where}{code}\n  → {c['text']}")
    return "\n".join(lines)


def package_section(workdir: Path, ticket: str) -> str:
    """v0.55: the comments sent to the coder (latest round, not resolved) as a section of the ticket package. The
    kit pipeline briefs every stage from the ticket package, not the task prompt — without this the coder of a
    review-send rework never saw the comments ('' when nothing is sent)."""
    sent = [c for c in load(workdir, ticket) if c.get("status") == "sent"]
    if not sent:
        return ""
    rnd = max(int(c.get("round") or 1) for c in sent)
    lines = [f"## Owner's diff review — rework round {rnd}",
             "The owner reviewed this branch and sent it back. An earlier COMPLETE result, a passing review, or a note that "
             "the daemon restarted do NOT mean the ticket is done: address every comment below on this branch (each names "
             "the file and line it is about), run the tests that cover the change, commit, and say per comment what you "
             "changed. Reviewers: check each one is addressed.", ""]
    for c in sent:
        where = f"{c['file']}:{c['line']}" if c.get("line") else c["file"]
        code = f"  `{c['code'].strip()[:160]}`" if c.get("code") else ""
        lines.append(f"- {where}{code}\n  → {c['text']}")
    return "\n".join(lines)


# ---------------- the diff ----------------
def _git(workdir: Path, *args: str, timeout: int = 30) -> tuple[int, str]:
    r = _bounded(["git", "-C", str(workdir), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return r.returncode, r.stdout


def branch_of(workdir: Path, ticket: str) -> str:
    rc, out = _git(workdir, "for-each-ref", "refs/heads/afk/", "--format=%(refname:short)")
    if rc != 0:
        return ""
    names = out.split()
    exact = next((b for b in names if b.lower() == f"afk/{ticket.lower()}"), "")   # v0.80.6: the ticket's own branch first
    if exact:
        return exact
    tid = re.escape(ticket.lower())
    rx = re.compile(rf"(^|[-/]){tid}($|[^0-9a-z])")
    cands = [b for b in names if rx.search(b.lower())]
    return sorted(cands, key=len)[0] if cands else ""


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$")


def parse(diff_text: str) -> list[dict]:
    files: list[dict] = []
    cur = None
    hunk = None
    o = n = 0
    count = 0
    for ln in diff_text.splitlines():
        if ln.startswith("diff --git "):
            m = re.match(r"diff --git a/(.+?) b/(.+)$", ln)
            cur = {"path": m.group(2) if m else ln[11:], "old": m.group(1) if m else "", "add": 0, "del": 0, "hunks": [], "binary": False}
            files.append(cur)
            hunk = None
            continue
        if cur is None:
            continue
        if ln.startswith("Binary files"):
            cur["binary"] = True
            continue
        m = _HUNK.match(ln)
        if m:
            o, n = int(m.group(1)), int(m.group(2))
            hunk = {"h": ln, "lines": []}
            cur["hunks"].append(hunk)
            continue
        if hunk is None or ln.startswith(("--- ", "+++ ", "\\ ")):
            continue
        count += 1
        if count > MAX_DIFF_LINES:
            cur["truncated"] = True
            continue
        t = ln[:1] if ln[:1] in ("+", "-", " ") else " "
        if t == "+":
            hunk["lines"].append(["+", None, n, ln[1:]]); n += 1; cur["add"] += 1
        elif t == "-":
            hunk["lines"].append(["-", o, None, ln[1:]]); o += 1; cur["del"] += 1
        else:
            hunk["lines"].append([" ", o, n, ln[1:]]); o += 1; n += 1
    return files


def diff(workdir: Path, ticket: str, into: str = "", branch: str = "") -> dict:
    """`branch`: the branch a pending merge gate names for this ticket (v0.54.1) — it wins over the name lookup,
    so a ticket that ran on a branch named for another ticket can still be reviewed and its comments resolved."""
    br = branch or branch_of(workdir, ticket)
    if not br:
        return {"ticket": ticket, "branch": "", "files": [], "error": "no afk/ branch for this ticket (landed and cleaned up, or never started)"}
    if not into:
        rc, cur = _git(workdir, "rev-parse", "--abbrev-ref", "HEAD")
        into = cur.strip() or "HEAD"
    rc, out = _git(workdir, "diff", "--no-color", "--no-ext-diff", "-U3", f"{into}...{br}", timeout=60)
    if rc != 0:
        return {"ticket": ticket, "branch": br, "into": into, "files": [], "error": "git diff failed"}
    rc2, head = _git(workdir, "rev-parse", "--short=12", br)
    return {"ticket": ticket, "branch": br, "into": into, "head": head.strip(), "files": parse(out)}
