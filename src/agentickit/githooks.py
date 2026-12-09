"""v0.20 (#13) commit trailers — every commit an agent run makes says which run made it.

`AgenticKit-Run: <task_id>` and `AgenticKit-Ticket: <ticket>` are appended as git trailers by a
`prepare-commit-msg` hook. The hook lives in `.agentickit/githooks/` and is handed to git through
`GIT_CONFIG_*` environment variables on the run's process (`core.hooksPath`), so nothing in the
project's repo or its `.git/` changes and sessions you start by hand are untouched. Every other
standard hook name is a pass-through shim that runs the repo's own hook if it has one, so a
project's pre-commit / commit-msg hooks keep working inside agent runs.

Reverse lookup: `commits_for(workdir, task_id)` greps the log for the trailer, so the run view can
list the commits a run produced and `git log --grep=AgenticKit-Run:<id>` works from any shell.
"""
from __future__ import annotations

from . import legacy as _L

import os
import stat
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

HOOK_NAMES = ["applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit",
              "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge",
              "pre-push", "pre-auto-gc", "post-rewrite", "sendemail-validate", "fsmonitor-watchman", "p4-changelist",
              "post-index-change", "push-to-checkout", "reference-transaction"]

_SHIM = """#!/bin/sh
# AgenticKit pass-through: run the repository's own {name} hook if it has one (hooksPath is overridden per run)
repo_hooks="$(git rev-parse --git-common-dir 2>/dev/null)/hooks"
if [ -x "$repo_hooks/{name}" ]; then exec "$repo_hooks/{name}" "$@"; fi
exit 0
"""

_PREPARE = """#!/bin/sh
# AgenticKit v0.20: append run trailers, then defer to the repository's own prepare-commit-msg hook if any
msg="$1"; src="$2"
if [ -n "$AGENTICKIT_TASK_ID" ] && [ "$src" != "merge" ] && [ "$src" != "squash" ]; then
  if ! grep -q "^AgenticKit-Run:" "$msg" 2>/dev/null; then
    git interpret-trailers --in-place --if-exists addIfDifferent --trailer "AgenticKit-Run: $AGENTICKIT_TASK_ID" "$msg" 2>/dev/null \\
      || printf '\\nAgenticKit-Run: %s\\n' "$AGENTICKIT_TASK_ID" >> "$msg"
    if [ -n "$AGENTICKIT_TICKET" ]; then
      git interpret-trailers --in-place --if-exists addIfDifferent --trailer "AgenticKit-Ticket: $AGENTICKIT_TICKET" "$msg" 2>/dev/null \\
        || printf 'AgenticKit-Ticket: %s\\n' "$AGENTICKIT_TICKET" >> "$msg"
    fi
    # v0.44 attribution: which role and model wrote it (and the provider when it isn't your main endpoint)
    for kv in "AgenticKit-Agent:$AGENTICKIT_AGENT" "AgenticKit-Model:$AGENTICKIT_MODEL" "AgenticKit-Provider:$AGENTICKIT_PROVIDER" "Co-Authored-By:$AGENTICKIT_COAUTHOR"; do
      k="${kv%%:*}"; v="${kv#*:}"
      if [ -n "$v" ]; then
        git interpret-trailers --in-place --if-exists addIfDifferent --trailer "$k: $v" "$msg" 2>/dev/null || printf '%s: %s\\n' "$k" "$v" >> "$msg"
      fi
    done
  fi
fi
repo_hooks="$(git rev-parse --git-common-dir 2>/dev/null)/hooks"
if [ -x "$repo_hooks/prepare-commit-msg" ]; then exec "$repo_hooks/prepare-commit-msg" "$@"; fi
exit 0
"""


_PRE_PUSH = """#!/bin/sh
# AgenticKit v0.80.27: an agent run never pushes — only the kit merges and pushes (AGENTICKIT_ALLOW_PUSH=1 is set only
# for Claude Code runs whose project allows pushes: those go through the merge gate's own push check).
if [ -n "$AGENTICKIT_TASK_ID" ] && [ "$AGENTICKIT_ALLOW_PUSH" != "1" ]; then
  echo "AgenticKit: agents don't push. Commit on your branch; the kit merges and pushes when the ticket lands." >&2
  exit 1
fi
repo_hooks="$(git rev-parse --git-common-dir 2>/dev/null)/hooks"
if [ -x "$repo_hooks/pre-push" ]; then exec "$repo_hooks/pre-push" "$@"; fi
exit 0
"""


def ensure(workdir: Path) -> Path:
    """Write (idempotently) the hooks dir and return it."""
    d = workdir / ".agentickit" / "githooks"
    d.mkdir(parents=True, exist_ok=True)
    for name in HOOK_NAMES:
        p = d / name
        body = _PREPARE if name == "prepare-commit-msg" else _PRE_PUSH if name == "pre-push" else _SHIM.format(name=name)
        if not p.exists() or p.read_text(encoding="utf-8") != body:
            p.write_text(body, encoding="utf-8", newline="\n")
        try:
            p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except Exception:
            pass
    return d


def env_for(workdir: Path, env: dict) -> dict:
    """Add the hooksPath override to a run's environment (merges with any GIT_CONFIG_* already there)."""
    d = ensure(workdir)
    n = int(env.get("GIT_CONFIG_COUNT") or 0)
    env[f"GIT_CONFIG_KEY_{n}"] = "core.hooksPath"
    env[f"GIT_CONFIG_VALUE_{n}"] = d.as_posix()
    env["GIT_CONFIG_COUNT"] = str(n + 1)
    return env


def commits_for(workdir: Path, task_id: str, limit: int = 50) -> list[dict]:
    try:
        r = _bounded(["git", "log", "--all", f"--grep=AgenticKit-Run: {task_id}", f"--grep={_L.OLD_TRAILER}: {task_id}", f"-n{limit}",
                            "--format=%H%x1f%h%x1f%an%x1f%aI%x1f%s%x1f%D"], cwd=str(workdir),
                           capture_output=True, text=True, timeout=10)
        out = []
        for line in r.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) >= 5:
                out.append({"sha": parts[0], "short": parts[1], "author": parts[2], "at": parts[3], "subject": parts[4],
                            "refs": parts[5] if len(parts) > 5 else ""})
        return out
    except Exception:
        return []
