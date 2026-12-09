"""v0.80.43 one build at a time on this PC (issue #1 item 9).

Two builds of one heavy toolchain on one machine (a run's pre-merge checks and another project's, or an agent's own
build) fight over the same compiler helpers and lock files; seen live with MSVC: a transient "process cannot access
the file" / C1902 failed a gate whose code was fine. The kit's pre-merge checks hold this lock for their whole run
(`checks.machine_lock`, on by default); a contender waits up to `checks.lock_wait_minutes`, then reports BUILD LOCK
BUSY as an environment failure, not a code failure. Agents' own build commands that match `checks.lock_commands` are
refused with a "wait and retry" while the lock is held.

The lock is a file in the kit's home folder holding the owner's pid, project and a heartbeat (refreshed every 30 s).
A lock whose owner is gone, or whose heartbeat is older than 3 minutes, is taken over. Standard library only.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

HEARTBEAT_S = 30
STALE_S = 180


def _home() -> Path:
    d = os.environ.get("AGENTICKIT_HOME")
    p = (Path(d) if d else Path.home() / ".agentickit") / "locks"
    p.mkdir(parents=True, exist_ok=True)
    return p


def path() -> Path:
    return _home() / "build.lock"


def _alive(pid) -> bool:
    """Is that process still running? Unknown → True (core must not import the coordinator feature for this)."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return True
    if pid <= 0 or pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return bool(ok) and code.value == 259                         # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except Exception:
        return True


def holder() -> dict | None:
    """The live holder {pid, project, what, since, beat}, or None when the lock is free (or stale)."""
    try:
        d = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not _alive(d.get("pid")) or time.time() - float(d.get("beat") or 0) > STALE_S:
        return None
    return d


def _try(project: str, what: str, token: str) -> bool:
    p = path()
    rec = {"pid": os.getpid(), "project": project, "what": what, "since": time.time(), "beat": time.time(), "token": token}
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        if holder() is not None:
            return False
        try:   # stale: take it over (whoever removes it first wins the next create)
            p.unlink()
        except OSError:
            pass
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(rec, fh)
    return True


def _mine(token: str) -> bool:
    try:
        return json.loads(path().read_text(encoding="utf-8")).get("token") == token
    except (OSError, ValueError):
        return False


class BuildLock:
    """async with BuildLock(project, what, wait_s) as ok: …  — ok False when the wait ran out."""

    def __init__(self, project: str, what: str = "pre-merge checks", wait_s: float = 1800, poll_s: float = 2.0):
        self.project, self.what, self.wait_s, self.poll_s = str(project), what, float(wait_s), poll_s
        self.token = f"{os.getpid()}-{id(self)}-{time.time()}"
        self.ok = False
        self.waited_s = 0.0
        self._beat: asyncio.Task | None = None

    async def __aenter__(self) -> bool:
        t0 = time.time()
        while True:
            if await asyncio.to_thread(_try, self.project, self.what, self.token):
                self.ok = True
                break
            if time.time() - t0 >= self.wait_s:
                break
            await asyncio.sleep(self.poll_s)
        self.waited_s = round(time.time() - t0, 1)
        if self.ok:
            self._beat = asyncio.create_task(self._heartbeat())
        return self.ok

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            try:
                if not _mine(self.token):
                    return
                d = json.loads(path().read_text(encoding="utf-8"))
                d["beat"] = time.time()
                tmp = path().with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps(d), encoding="utf-8")
                os.replace(tmp, path())
            except Exception:
                pass

    async def __aexit__(self, *exc) -> None:
        if self._beat is not None:
            self._beat.cancel()
        if self.ok and _mine(self.token):
            try:
                path().unlink()
            except OSError:
                pass


def busy_message(h: dict) -> str:
    mins = max(1, int((time.time() - float(h.get("since") or time.time())) / 60))
    return (f"BUILD LOCK BUSY: {h.get('what') or 'a build'} for {h.get('project') or 'another project'} has held this PC's "
            f"build lock for {mins} min — two builds at once break each other's toolchain. Wait about a minute and run it "
            "again; don't work around it.")
