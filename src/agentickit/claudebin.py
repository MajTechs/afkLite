"""The real claude binary (core: every one-shot model call uses it).

On Windows `which` finds the npm `claude.cmd` shim, and cmd.exe cuts a multi-line `-p` argument at the first newline
(the judge got an empty question) — use the claude.exe it wraps.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def claude_exe() -> str:
    exe = shutil.which("claude")
    if exe and os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        pkg = Path(exe).resolve().parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if pkg.exists():
            return str(pkg)
    return exe or "claude"


def small_model(workdir) -> str:
    """The model for short one-turn reviews: the judge's model when that feature is on, else haiku."""
    from . import ext
    return ext.call("judge.model", workdir, default="haiku") or "haiku"
