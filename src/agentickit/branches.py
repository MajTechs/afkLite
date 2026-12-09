"""v0.77.6 one rule for "the integration branch" — the branch ticket work merges into.

Every module asks here: your setting (git.integration_branch, or the merge section's), else the repo's default branch
(origin's HEAD, else the one of main / master that exists), else the caller's fallback. Before, an unset setting meant
origin's default in merges, "HEAD" in native, "main" in the daemon and the digest, and the current branch in checks —
one cause of a merge into the wrong branch.
"""
from __future__ import annotations

import os
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path


def _git(d, *args) -> tuple[int, str]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    try:
        r = _bounded(["git", "-C", str(d), *args], capture_output=True, text=True, env=env, timeout=20)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def default_branch(d) -> str:
    """The repo's default branch: origin's HEAD, else the one of main / master that exists. '' when it can't be told."""
    rc, out = _git(d, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD")
    if rc == 0 and out.strip().startswith("origin/"):
        return out.strip()[len("origin/"):]
    have = [b for b in ("main", "master") if _git(d, "rev-parse", "-q", "--verify", f"refs/heads/{b}")[0] == 0]
    return have[0] if len(have) == 1 else ""


def configured(workdir) -> str:
    try:
        from .config_file import merge_settings, git_policy
        return str(merge_settings(Path(workdir)).get("integration_branch") or git_policy(Path(workdir)).get("integration_branch") or "")
    except Exception:
        return ""


def integration_branch(workdir, fallback: str = "HEAD") -> str:
    """Your setting, else the repo's default branch, else `fallback` ("HEAD" = whatever the main checkout is on)."""
    return configured(workdir) or default_branch(workdir) or fallback


def current_branch(workdir) -> str:
    return _git(workdir, "branch", "--show-current")[1].strip()
