"""v0.80.55 a command with a time limit that really ends at the limit.

Seen live on Windows: a `git` call from the dashboard hung, and `subprocess.run(timeout=20)` never returned. On Windows
`git` is a launcher (`Git\\cmd\\git.exe`) that starts the real `mingw64\\bin\\git.exe`: on the timeout Python killed the
launcher only, the real git lived on holding the output pipes, and Python then waited for those pipes with no limit. The
call ran on the dashboard's main loop (auto-continue's merge check), so the whole dashboard froze — no pings, no hooks,
the live run stalled.

`run()` is `subprocess.run` for the kit's own short commands: no stdin (a command never waits on the dashboard's console),
the whole process tree ends at the limit (taskkill /T on Windows), and the pipes are given up on after a few seconds.
It raises `subprocess.TimeoutExpired` like `subprocess.run`.
"""
from __future__ import annotations

import os
import signal
import subprocess

_GRACE = 5.0


def kill_tree(pid: int) -> None:
    """End a process and everything it started."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(int(pid))], capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)
        else:
            try:
                os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
            except (OSError, AttributeError):
                os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def run(args, *, timeout: float, cwd=None, env=None, input=None, capture_output: bool = True, text: bool = False,
        encoding=None, errors=None, check: bool = False, **kw) -> subprocess.CompletedProcess:
    if os.name == "nt":
        kw.setdefault("creationflags", 0x00000200 | 0x08000000)    # its own process group, no console window
    else:
        kw.setdefault("start_new_session", True)
    if text and encoding is None:
        # v0.80.74 text output is read as UTF-8 with bad bytes replaced, never as the console code page. On Windows that
        # is cp1252: a git diff with a curly quote or non-Latin text could not be decoded, the reader thread died, the
        # output came back as None and the caller crashed (seen: the done-gate's code scan ended a run as failed).
        encoding, errors = "utf-8", (errors or "replace")
    p = subprocess.Popen(args, cwd=None if cwd is None else str(cwd), env=env,
                         stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE if capture_output else None, stderr=subprocess.PIPE if capture_output else None,
                         text=text, encoding=encoding, errors=errors, **kw)
    try:
        out, err = p.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        try:
            p.communicate(timeout=_GRACE)
        except Exception:
            pass                                 # a grandchild still holds the pipes: leave them, never wait on them
        raise subprocess.TimeoutExpired(args, timeout)
    except BaseException:
        kill_tree(p.pid)
        raise
    if capture_output and text:                  # a reader that failed leaves None: callers get an empty string
        out, err = out or "", err or ""
    r = subprocess.CompletedProcess(args, p.returncode, out, err)
    if check:
        r.check_returncode()
    return r
