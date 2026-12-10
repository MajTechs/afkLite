"""The real claude binary (core: every one-shot model call uses it).

On Windows `which` finds the npm `claude.cmd` shim, and cmd.exe cuts a multi-line `-p` argument at the first newline
(the judge got an empty question) — use the claude.exe it wraps.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path


def claude_exe() -> str:
    exe = shutil.which("claude")
    if exe and os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        pkg = Path(exe).resolve().parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if pkg.exists():
            return str(pkg)
    return exe or "claude"


_VER: dict = {}   # exe -> (checked_at, version tuple or None)
VER_TTL_S = 3600


def version(exe: str | None = None) -> tuple | None:
    """v0.85.6 Claude Code's version as a tuple, e.g. (2, 1, 302); None when it can't be read. Cached for an hour."""
    exe = exe or claude_exe()
    hit = _VER.get(exe)
    if hit and time.time() - hit[0] < VER_TTL_S:
        return hit[1]
    v = None
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20,
                             stdin=subprocess.DEVNULL).stdout or ""
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
        v = tuple(int(x) for x in m.groups()) if m else None
    except Exception:
        v = None
    _VER[exe] = (time.time(), v)
    return v


def small_model(workdir) -> str:
    """The model for short one-turn reviews: the judge's model when that feature is on, else haiku."""
    from . import ext
    return ext.call("judge.model", workdir, default="haiku") or "haiku"
