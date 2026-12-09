"""v0.80.4 one way to run a child session and to stop it.

Every place that started `claude`, an agent tool, a check or a helper had its own Popen / communicate / kill. The
differences were bugs: a reader that only drained stdout dead-locked once stderr filled its pipe; a timeout checked
only when a line arrived never fired on a silent child; `proc.kill()` stopped the launcher (a .cmd shim, `npx`, a
shell) and left the real process — and its children — running, on Windows always.

  popen_kwargs()                    start the child in its own process group / session, without a console window
  kill_tree(proc_or_pid)            stop the child AND everything it started
  run_blocking(argv, …)             run to the end with both pipes drained, a wall-clock limit and an idle limit
  communicate(proc, data, timeout)  asyncio: wait for a child; on timeout the whole tree is stopped

Standard library only.
"""
from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import threading
import time

WIN = os.name == "nt"


def popen_kwargs() -> dict:
    """Keyword arguments for subprocess.Popen / asyncio.create_subprocess_exec so kill_tree can reach the whole tree."""
    if WIN:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def _pid(p) -> int:
    return int(p if isinstance(p, int) else getattr(p, "pid", 0) or 0)


def kill_tree(p, grace_s: float = 0.0) -> bool:
    """Stop process `p` (a Popen, an asyncio Process or a pid) and all its descendants. True when a kill was sent.
    Windows: `taskkill /T /F`. POSIX: the child's process group when it leads one (popen_kwargs), else its children
    by parent pid, then the process itself. Never raises."""
    pid = _pid(p)
    if pid <= 0:
        return False
    if not isinstance(p, int) and getattr(p, "returncode", None) is not None and WIN:
        return False
    sent = False
    try:
        if WIN:
            r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            sent = r.returncode == 0
        else:
            try:
                pg = os.getpgid(pid)
            except (ProcessLookupError, PermissionError):
                pg = None
            if pg is not None and pg == pid and pg != os.getpgid(0):
                if grace_s > 0:
                    os.killpg(pg, signal.SIGTERM)
                    time.sleep(grace_s)
                try:
                    os.killpg(pg, signal.SIGKILL)
                    sent = True
                except ProcessLookupError:
                    sent = True
            else:
                for c in _children(pid):
                    kill_tree(c)
    except Exception as e:
        print(f"[sessions] kill_tree({pid}): {e}")
    if not isinstance(p, int):
        try:
            if getattr(p, "returncode", None) is None:
                p.kill()
                sent = True
        except (ProcessLookupError, OSError):
            pass
    elif not WIN and not sent:
        try:
            os.kill(pid, signal.SIGKILL)
            sent = True
        except (ProcessLookupError, PermissionError):
            pass
    return sent


def _children(pid: int) -> list[int]:
    try:
        out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, timeout=5).stdout
        return [int(x) for x in out.split() if x.isdigit()]
    except Exception:
        return []


def run_blocking(argv: list[str], cwd=None, env=None, data: bytes | None = None, timeout_s: float = 1800,
                 idle_s: float = 0, on_line=None, stop: threading.Event | None = None) -> dict:
    """Run `argv` to its end. stdout lines go to on_line(bytes) as they arrive; stderr is collected. Both pipes are
    drained by their own threads, so neither can fill and block the child. Stopped — the whole tree — after
    `timeout_s` in all, after `idle_s` without any output (0 = no idle limit), or when `stop` is set.
    Returns {rc, stderr, timed_out, idle, stopped, seconds}."""
    p = subprocess.Popen(argv, cwd=str(cwd) if cwd else None, env=env,
                         stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
    last = [time.time()]
    err: list[bytes] = []

    def out_reader():
        for raw in p.stdout:
            last[0] = time.time()
            if on_line:
                try:
                    on_line(raw)
                except Exception:
                    pass

    def err_reader():
        for raw in p.stderr:
            last[0] = time.time()
            err.append(raw)
            if sum(len(x) for x in err) > 2_000_000:
                del err[: len(err) // 2]

    ts = [threading.Thread(target=out_reader, daemon=True), threading.Thread(target=err_reader, daemon=True)]
    for t in ts:
        t.start()
    if data is not None:
        try:
            p.stdin.write(data)
            p.stdin.close()
        except OSError:
            pass
    t0 = time.time()
    why = ""
    while p.poll() is None:
        now = time.time()
        if timeout_s and now - t0 > timeout_s:
            why = "timeout"
        elif idle_s and now - last[0] > idle_s:
            why = "idle"
        elif stop is not None and stop.is_set():
            why = "stopped"
        if why:
            kill_tree(p)
            break
        time.sleep(0.2)
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        kill_tree(p)
    for t in ts:
        t.join(timeout=5)
    return {"rc": p.returncode, "stderr": b"".join(err).decode("utf-8", "replace"), "timed_out": why == "timeout",
            "idle": why == "idle", "stopped": why == "stopped", "seconds": time.time() - t0}


async def communicate(proc, data: bytes | None = None, timeout_s: float = 300) -> tuple[bytes, bytes, bool]:
    """(stdout, stderr, timed_out) of an asyncio child. On timeout the whole tree is stopped (wait_for alone cancelled
    the wait and left the child running)."""
    try:
        so, se = await asyncio.wait_for(proc.communicate(data), timeout=timeout_s)
        return so or b"", se or b"", False
    except asyncio.TimeoutError:
        await asyncio.to_thread(kill_tree, proc)
        try:
            so, se = await asyncio.wait_for(proc.communicate(), timeout=10)
        except Exception:
            so, se = b"", b""
        return so or b"", se or b"", True


# ---------------- children the daemon started (so the next daemon can stop what this one left behind) ----------------
import json
from pathlib import Path

REG_PATH: Path | None = None       # set by the daemon at start: <project>/.agentickit/procs.json
_REG_LOCK = threading.Lock()


def _reg_load(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _reg_save(path: Path, d: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        from .fsutil import replace
        replace(tmp, path)
    except OSError:
        pass


def track(pid: int, exe: str, what: str = "") -> None:
    """Remember a child this daemon started (no-op until the daemon sets REG_PATH)."""
    if REG_PATH is None or not pid:
        return
    with _REG_LOCK:
        d = _reg_load(REG_PATH)
        d[str(pid)] = {"exe": os.path.basename(str(exe)).lower(), "what": what[:80], "t": time.time(), "daemon": os.getpid()}
        _reg_save(REG_PATH, d)


def untrack(pid: int) -> None:
    if REG_PATH is None or not pid:
        return
    with _REG_LOCK:
        d = _reg_load(REG_PATH)
        if d.pop(str(pid), None) is not None:
            _reg_save(REG_PATH, d)


def _same_process(pid: int, exe: str, t: float) -> bool:
    """Is `pid` still the process we started (not a new one that got the same number)?"""
    stem = exe.rsplit(".", 1)[0] if exe.endswith((".exe", ".cmd", ".bat")) else exe
    try:
        import psutil  # type: ignore
        p = psutil.Process(pid)
        return abs(p.create_time() - t) < 30 or stem in (p.name() or "").lower()
    except ImportError:
        pass
    except Exception:
        return False
    try:
        if WIN:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.lower()
            return f'"{pid}"' in out and (stem in out or "node" in out or "cmd.exe" in out or "python" in out)
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").lower()
        return stem in cmd
    except Exception:
        return False


def reap_leftovers(path: Path) -> list[dict]:
    """At daemon start: stop the children a previous daemon of this project left running (it was killed, crashed, or
    restarted mid-run). They would keep editing the worktree and spending the plan with nobody reading them."""
    killed = []
    with _REG_LOCK:
        d = _reg_load(path)
        for pid_s, e in list(d.items()):
            try:
                pid = int(pid_s)
            except ValueError:
                continue
            if int(e.get("daemon") or 0) == os.getpid():
                continue
            if _same_process(pid, str(e.get("exe") or ""), float(e.get("t") or 0)):
                if kill_tree(pid):
                    killed.append({"pid": pid, "exe": e.get("exe"), "what": e.get("what")})
            d.pop(pid_s, None)
        _reg_save(path, d)
    return killed
