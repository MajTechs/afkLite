"""v0.53 conflict predictor: which open branches will collide when they merge — known before either one does.

Open branches are local branches not yet merged into the integration branch (the runs' ticket branches). For each
pair: the files both changed since they left the integration branch, and — with git 2.38+ — a dry-run merge
(`git merge-tree --write-tree`, nothing is written to any checkout) that says whether those overlaps really
conflict. No model, no cost.

Used by the merge gate (`overlap` row: this branch against the others, warn only), by `GET /api/conflicts`, and by
the morning digest.
"""
from __future__ import annotations

import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
from pathlib import Path

MAX_BRANCHES = 12
_CACHE: dict = {}
CACHE_S = 60


def _git(repo, *a, timeout: int = 60) -> subprocess.CompletedProcess:
    return _bounded(["git", "-C", str(repo), *a], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def open_branches(repo, integration: str) -> list[str]:
    r = _git(repo, "branch", "--no-merged", integration, "--format=%(refname:short)")
    if r.returncode != 0:
        return []
    out = [b.strip() for b in r.stdout.splitlines()
           if b.strip() and not b.startswith(("(", "afk-dream", "archive/", "backup/", "brain/dream", "salvage/"))]
    if len(out) > MAX_BRANCHES:   # the most recently moved ones
        r2 = _git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/heads/")
        recent = [b for b in r2.stdout.split() if b in set(out)]
        out = recent[:MAX_BRANCHES]
    return out


def changed(repo, integration: str, branch: str) -> set[str]:
    r = _git(repo, "diff", "--name-only", f"{integration}...{branch}")
    return {f for f in r.stdout.splitlines() if f and not f.startswith((".brain/", ".agentickit/"))} if r.returncode == 0 else set()


def dry_merge(repo, a: str, b: str) -> list[str] | None:
    """Conflicting paths of merging a and b, [] when clean, None when this git can't tell (pre-2.38)."""
    r = _git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", a, b)
    if r.returncode == 0:
        return []
    if r.returncode == 1:
        lines = r.stdout.splitlines()
        return [l for l in lines[1:] if l.strip()]
    return None


def predict(repo, integration: str, only: str = "") -> list[dict]:
    """[{a, b, files: [both changed], conflicts: [..] | None}] for pairs that overlap. `only`: pairs with that branch."""
    key = (str(repo), integration, only)
    hit = _CACHE.get(key)
    heads = _git(repo, "for-each-ref", "--format=%(objectname)", "refs/heads/").stdout
    if hit and hit[1] == heads and time.time() - hit[0] < CACHE_S:
        return hit[2]
    brs = open_branches(repo, integration)
    if only and only not in brs:
        brs = [only, *brs]
    files = {b: changed(repo, integration, b) for b in brs}
    out = []
    for i, a in enumerate(brs):
        for b in brs[i + 1:]:
            if only and only not in (a, b):
                continue
            both = sorted(files[a] & files[b])
            if not both:
                continue
            out.append({"a": a, "b": b, "files": both[:20], "conflicts": dry_merge(repo, a, b)})
    _CACHE[key] = (time.time(), heads, out)
    return out


def gate_row(repo, integration: str, branch: str) -> dict | None:
    if not branch or not integration:
        return None
    try:
        pairs = predict(repo, integration, only=branch)
    except Exception:
        return None
    if not pairs:
        return None
    hard = [p for p in pairs if p["conflicts"]]
    other = lambda p: p["b"] if p["a"] == branch else p["a"]
    if hard:
        d = "; ".join(f"conflicts with {other(p)} in {', '.join(p['conflicts'][:3])}" for p in hard[:2])
    else:
        d = "; ".join(f"also changed by {other(p)}: {', '.join(p['files'][:3])}" for p in pairs[:2]) + " (merges cleanly)"
    return {"id": "overlap", "ok": True, "warn": bool(hard), "detail": d}
