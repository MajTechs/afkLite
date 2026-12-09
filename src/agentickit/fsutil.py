"""v0.80.1 file replace that survives Windows.

On Windows `os.replace` fails with PermissionError (WinError 5 / 32) while anything has the target open for a moment:
an antivirus scan, the search indexer, an editor, a sync client, another thread of the kit reading it. The write was
lost and the caller saw a 500 (adding a ticket from the dashboard did this). Retry briefly, then raise.
"""
from __future__ import annotations

import re

import os
import time


def replace(src, dst, tries: int = 10, first_wait: float = 0.03) -> None:
    """os.replace(src, dst), retried on PermissionError for about 2.5 s in total. POSIX: one call."""
    wait = first_wait
    for i in range(max(1, tries)):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or i == tries - 1:
                raise
            time.sleep(wait)
            wait = min(wait * 2, 0.5)


def read_text(path, encoding: str = "utf-8", tries: int = 10, first_wait: float = 0.03) -> str:
    """v0.85.5 Path.read_text, retried on PermissionError for about 2.5 s: on Windows a file another process is
    swapping in with os.replace can't be opened for that moment. POSIX: one call."""
    from pathlib import Path as _P
    wait = first_wait
    for i in range(max(1, tries)):
        try:
            return _P(path).read_text(encoding=encoding)
        except PermissionError:
            if not _windows() or i == tries - 1:
                raise
            time.sleep(wait)
            wait = min(wait * 2, 0.5)
    return ""


def _windows() -> bool:
    return os.name == "nt"


def write_text_atomic(path, text: str, encoding: str = "utf-8") -> None:
    """v0.80.52 a file several processes write (the daemon registry, PC-wide stores): a temp file of this process and
    thread (a shared `x.tmp` collided between dashboards), then the Windows-safe replace above."""
    import threading
    from pathlib import Path as _P
    p = _P(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        replace(tmp, p)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def read_lenient(path) -> str:
    """v0.80.31 a text file agents wrote: UTF-8, else Windows-1252. Windows PowerShell 5's Add-Content writes the ANSI
    code page by default — a Codex agent's em dash (0x97) in the run ledger made the merge gate read "no ledger"."""
    from pathlib import Path as _P
    b = _P(path).read_bytes()
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError:
        return b.decode("cp1252", errors="replace")


_WINX = re.compile(r"^/(?:cygdrive/|mnt/)?([A-Za-z])(?:/(.*))?$", re.S)


def win_path(x: str, nt: bool | None = None) -> str:
    """v0.80.43 on Windows, a Git Bash / Cygwin drive path (`/c/x`, `/cygdrive/d/x`) as the Windows path (`C:/x`).
    Python resolved `/cygdrive/d/x` against the current drive's root (`D:\\cygdrive\\d\\x`), so the guard said a
    scratch file inside the worktree "resolves outside this run's worktree". Elsewhere nothing changes."""
    s = str(x or "")
    if not (os.name == "nt" if nt is None else nt):
        return s
    m = _WINX.match(s.strip("\"'"))
    if not m:
        return s
    return f"{m.group(1).upper()}:/{m.group(2) or ''}"
