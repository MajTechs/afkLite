"""v0.36 checkpoints: a local git tag on the ticket's branch after every pipeline stage, and a rollback to any of them.

  afk-cp/<ticket>/<NN>-<stage>   e.g. afk-cp/e2-t3/03-coder

Tags are local (never pushed: the kit's push guard stops `git push --tags`, and nothing here pushes). A rollback
moves only the ticket's own branch (`afk/...`), in its worktree when it has one (`git reset --hard`), else with
`git branch -f`; it refuses the integration branch, a branch with a live run, and anything outside `afk/`.
The record of what each tag was (stage, verdict, time) is `.agentickit/checkpoints/<ticket>.jsonl`. When the ticket
lands, its tags are deleted.
"""
from __future__ import annotations

import json
import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
from pathlib import Path

PREFIX = "afk-cp"


def _safe(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", s).strip("-").lower() or "x"


def _git(cwd: Path, *args: str, timeout: int = 30) -> tuple[int, str]:
    r = _bounded(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout)
    return r.returncode, (r.stdout or r.stderr).strip()


def _log(workdir: Path, ticket: str) -> Path:
    return Path(workdir) / ".agentickit" / "checkpoints" / f"{_safe(ticket)}.jsonl"


def records(workdir: Path, ticket: str) -> list[dict]:
    try:
        return [json.loads(l) for l in _log(workdir, ticket).read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, ValueError):
        return []


def mark(workdir: Path, cwd: Path, ticket: str, stage: str, verdict: str = "") -> str:
    """Tag HEAD of `cwd` after a stage. Returns the tag ('' when nothing to tag or HEAD did not move)."""
    if not ticket:
        return ""
    rc, sha = _git(cwd, "rev-parse", "HEAD")
    if rc != 0 or not sha:
        return ""
    rc, br = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    if not br.startswith("afk/"):
        return ""
    prev = records(workdir, ticket)
    if prev and prev[-1].get("sha") == sha:
        return ""                      # nothing new since the last checkpoint (a review stage, for one)
    n = len(prev) + 1
    tag = f"{PREFIX}/{_safe(ticket)}/{n:02d}-{_safe(stage)}"
    rc, out = _git(cwd, "tag", "-f", tag, sha)
    if rc != 0:
        return ""
    p = _log(workdir, ticket)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"tag": tag, "sha": sha, "stage": stage, "verdict": verdict, "branch": br, "t": time.time()}) + "\n")
    return tag


def listing(workdir: Path, ticket: str) -> list[dict]:
    out = []
    for r in records(workdir, ticket):
        rc, subj = _git(workdir, "log", "-1", "--format=%s", r["sha"])
        rc2, ok = _git(workdir, "rev-parse", "-q", "--verify", f"refs/tags/{r['tag']}")
        out.append({**r, "subject": subj if rc == 0 else "", "exists": rc2 == 0})
    return out


def _worktree_of(workdir: Path, branch: str) -> str:
    rc, out = _git(workdir, "worktree", "list", "--porcelain")
    path = ""
    for ln in out.splitlines():
        if ln.startswith("worktree "):
            path = ln[9:].strip()
        elif ln.startswith("branch ") and ln[7:].strip() == f"refs/heads/{branch}":
            return path
    return ""


def rollback(workdir: Path, ticket: str, tag: str, integration: str = "") -> dict:
    rec = next((r for r in records(workdir, ticket) if r["tag"] == tag), None)
    if not rec:
        raise KeyError("no such checkpoint for this ticket")
    br = rec.get("branch") or ""
    if not br.startswith("afk/") or (integration and br == integration):
        raise PermissionError(f"refusing to move {br or 'that branch'} — only a ticket's own afk/ branch rolls back")
    rc, cur = _git(workdir, "rev-parse", br)
    wt = _worktree_of(workdir, br)
    if wt:
        rc, st = _git(Path(wt), "status", "--porcelain", "--untracked-files=no")
        if st.strip():
            raise PermissionError(f"the worktree for {br} has uncommitted changes — commit or discard them first")
        rc, out = _git(Path(wt), "reset", "--hard", rec["sha"])
    else:
        rc, out = _git(workdir, "branch", "-f", br, rec["sha"])
    if rc != 0:
        raise RuntimeError(out[:300] or "git refused the rollback")
    p = _log(workdir, ticket)
    with open(p.with_suffix(".rollbacks.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": time.time(), "to": tag, "sha": rec["sha"], "from": cur, "branch": br}) + "\n")
    return {"ok": True, "branch": br, "to": rec["sha"][:12], "from": (cur or "")[:12], "worktree": wt}


def prune(workdir: Path, ticket: str) -> int:
    n = 0
    for r in records(workdir, ticket):
        rc, _ = _git(workdir, "tag", "-d", r["tag"])
        n += rc == 0
    return n
