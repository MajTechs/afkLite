"""v0.80.57 `afk wait`: one tool call that waits for a long job, instead of an agent polling it.

Seen live: agents polled long jobs with `sleep 55; tail log` — about 380 polling turns in two days on one project, many on
a 200k-token context (every turn re-reads the whole context), and six runs stopped by the stuck detector over it.
`afk wait` returns when the log shows a pattern, a process ends, the log stops changing, or the time limit (9 min, under
the 10-minute Bash limit) is reached — then prints a status line and the log's last lines. The agent calls it again if
the job is still running: one turn per 9 minutes instead of one a minute.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

MAX_S = 540


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))     # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            k.GetExitCodeProcess(h, ctypes.byref(code))
            return code.value == 259                     # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:   # a zombie child is gone for our purposes
        with open(f"/proc/{int(pid)}/stat", encoding="ascii") as fh:
            return fh.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def _tail(p: Path | None, n: int) -> str:
    if not p:
        return ""
    try:
        with open(p, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 64 * 1024))
            data = fh.read().decode("utf-8", "replace")
        return "\n".join(data.splitlines()[-n:])
    except OSError:
        return ""


def wait(file: str = "", until: str = "", pid: int = 0, timeout: float = MAX_S, quiet_s: float = 0, tail: int = 20,
         poll: float = 2.0, clock=time.monotonic, sleep=time.sleep) -> dict:
    """{status: matched|exited|quiet|timeout|missing, seconds, tail}. `quiet_s` > 0: return when the file hasn't grown for
    that long (a job that went silent)."""
    timeout = max(1.0, min(float(timeout or MAX_S), MAX_S))
    p = Path(file) if file else None
    rx = re.compile(until, re.M) if until else None
    start = clock()
    last_size, last_change = -1, start
    while True:
        now = clock()
        if p is not None and p.exists():
            try:
                size = p.stat().st_size
            except OSError:
                size = last_size
            if size != last_size:
                last_size, last_change = size, now
            if rx is not None and rx.search(_tail(p, 400)):
                return {"status": "matched", "seconds": round(now - start), "tail": _tail(p, tail)}
            if quiet_s and now - last_change >= quiet_s:
                return {"status": "quiet", "seconds": round(now - start), "tail": _tail(p, tail)}
        if pid and not pid_alive(pid):
            return {"status": "exited", "seconds": round(now - start), "tail": _tail(p, tail)}
        if not pid and rx is None and not quiet_s and p is not None and not p.exists() and now - start > 30:
            return {"status": "missing", "seconds": round(now - start), "tail": ""}
        if now - start >= timeout:
            return {"status": "timeout", "seconds": round(now - start), "tail": _tail(p, tail)}
        sleep(poll)


HEAD = {"matched": "the pattern appeared", "exited": "the process has ended", "quiet": "the log stopped changing",
        "timeout": "still running — call afk wait again (each call waits up to 9 min)", "missing": "the file never appeared"}
