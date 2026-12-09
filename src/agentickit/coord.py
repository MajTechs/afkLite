"""v0.71 PC-wide coordinator (pro tier): several projects' daemons on one PC share one Claude plan and one machine.

No new process. Every daemon writes a heartbeat into one shared folder (`~/.agentickit/coord/`, or
AGENTICKIT_COORD_DIR) every few seconds: its project, port, version, live runs and how many runs its auto-continue
could start right now ("wants"). Before auto-continue starts a ticket it asks `may_start`:

  * cap      at most `cap` runs at once across every project on this PC (default 2). Your manual starts always go
             ahead, but they count. A project alone on the PC is limited only by its own lanes.
  * priority projects are ranked 1, 2, 3 … (you set the order on the PROJECTS page). A project starts a run only
             when the projects above it want none of the free capacity — they have nothing queued, are paused, outside
             their hours, or at their own lane limit.

The decision and a short reservation are written under a file lock, so two daemons can't both take the last slot.
A heartbeat older than STALE_S counts as gone (its runs and wants are ignored). Zero tokens; nothing leaves the PC.
"""
from __future__ import annotations
from .fsutil import replace as _fsreplace

import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

STALE_S = 45            # a project that hasn't beaten for this long is treated as stopped
RESERVE_S = 90          # a slot taken by may_start counts until the run shows up in a heartbeat (or this passes)
DEFAULT_CAP = 2
LOCK_STALE_S = 10


def root() -> Path:
    d = os.environ.get("AGENTICKIT_COORD_DIR")
    p = Path(d) if d else Path.home() / ".agentickit" / "coord"
    p.mkdir(parents=True, exist_ok=True)
    return p


def pid_of(workdir: Path) -> str:
    return hashlib.sha1(str(Path(workdir).resolve()).lower().encode("utf-8")).hexdigest()[:12]


@contextmanager
def _lock():
    lp = root() / ".lock"
    t0 = time.time()
    fd = None
    while fd is None:
        try:
            fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lp.stat().st_mtime > LOCK_STALE_S:   # a holder that died
                    lp.unlink()
                    continue
            except OSError:
                pass
            if time.time() - t0 > 15:
                raise TimeoutError("coordinator lock busy")
            time.sleep(0.05)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lp.unlink()
        except OSError:
            pass


def _read(name: str, default):
    try:
        return json.loads((root() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(name: str, data) -> None:
    p = root() / name
    tmp = p.with_suffix(p.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    _fsreplace(tmp, p)


def settings() -> dict:
    s = _read("settings.json", {})
    cap = s.get("cap", DEFAULT_CAP)
    try:
        cap = max(1, min(8, int(cap)))
    except (TypeError, ValueError):
        cap = DEFAULT_CAP
    order = [x for x in (s.get("order") or []) if isinstance(x, str)]
    return {"cap": cap, "order": order}


def set_cap(cap: int) -> dict:
    with _lock():
        s = _read("settings.json", {})
        s["cap"] = max(1, min(8, int(cap)))
        _write("settings.json", s)
    return settings()


def set_order(order: list[str]) -> dict:
    with _lock():
        s = _read("settings.json", {})
        known = set(_read("projects.json", {}))
        s["order"] = [x for x in order if x in known] + [x for x in s.get("order") or [] if x not in order]
        _write("settings.json", s)
    return settings()


def beat(workdir: Path, port: int, live: int, wants: int, version: str = "", state: str = "", name: str = "") -> dict:
    """This project's heartbeat. live = runs going now; wants = runs its auto-continue could start right now."""
    k = pid_of(workdir)
    with _lock():
        ps = _read("projects.json", {})
        e = ps.get(k) or {"first": time.time()}
        res = [r for r in (e.get("reserved") or []) if time.time() - float(r) < RESERVE_S]
        # a reservation is used up once the live count has caught up with it
        prev_live = int(e.get("live") or 0)
        if live > prev_live and res:
            res = res[max(0, live - prev_live):]
        e.update(workdir=str(Path(workdir).resolve()), port=int(port), live=int(live), wants=max(0, int(wants)),
                 version=version, state=state, name=name or Path(workdir).name, at=time.time(), pid=os.getpid(), reserved=res)
        ps[k] = e
        _write("projects.json", ps)
        s = _read("settings.json", {})
        if k not in (s.get("order") or []):
            s["order"] = list(s.get("order") or []) + [k]
            _write("settings.json", s)
    return e


def leave(workdir: Path) -> None:
    k = pid_of(workdir)
    with _lock():
        ps = _read("projects.json", {})
        if k in ps:
            ps[k]["at"] = 0
            ps[k]["live"] = 0
            ps[k]["wants"] = 0
            ps[k]["reserved"] = []
            _write("projects.json", ps)


def _alive(pid) -> bool:
    """Is that process still running? Unknown → True."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return True
    if pid == os.getpid():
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


def _fresh(e: dict) -> bool:
    # v0.80.21 a daemon that was stopped no longer holds the PC's run cap for its last heartbeat's 45 s (+ 90 s of
    # reservations): its process is checked too
    return time.time() - float(e.get("at") or 0) < STALE_S and _alive(e.get("pid"))


def _active(e: dict) -> int:
    if not _fresh(e):
        return 0
    return int(e.get("live") or 0) + sum(1 for r in (e.get("reserved") or []) if time.time() - float(r) < RESERVE_S)


def overview() -> dict:
    ps = _read("projects.json", {})
    s = settings()
    order = [k for k in s["order"] if k in ps] + [k for k in ps if k not in s["order"]]
    rows = []
    for i, k in enumerate(order):
        e = ps[k]
        rows.append({"id": k, "rank": i + 1, "name": e.get("name") or k, "workdir": e.get("workdir", ""), "port": e.get("port"),
                     "version": e.get("version", ""), "state": e.get("state", ""), "live": int(e.get("live") or 0) if _fresh(e) else 0,
                     "wants": int(e.get("wants") or 0) if _fresh(e) else 0, "reserved": _active(e) - (int(e.get("live") or 0) if _fresh(e) else 0),
                     "up": _fresh(e), "seen": e.get("at") or 0})
    used = sum(_active(ps[k]) for k in ps)
    return {"cap": s["cap"], "used": used, "free": max(0, s["cap"] - used), "projects": rows}


def may_start(workdir: Path, reserve: bool = True) -> tuple[bool, str]:
    """Ask before auto-continue starts a ticket. (True, "") reserves a slot; (False, why) waits."""
    k = pid_of(workdir)
    with _lock():
        ps = _read("projects.json", {})
        if not any(_fresh(e) for x, e in ps.items() if x != k):
            return True, ""                  # alone on this PC: the project's own lanes are the only limit
        s = settings()
        cap = s["cap"]
        used = sum(_active(e) for e in ps.values())
        if used >= cap:
            busy = ", ".join(f"{e.get('name')} {_active(e)}" for e in ps.values() if _active(e))
            return False, f"the PC is at its cap of {cap} run{'s' if cap != 1 else ''} across projects ({busy})"
        order = [x for x in s["order"] if x in ps] + [x for x in ps if x not in s["order"]]
        ahead = order[:order.index(k)] if k in order else order
        need = sum(int(ps[x].get("wants") or 0) for x in ahead if x != k and _fresh(ps[x]))
        if need and used + need >= cap:
            who = ", ".join(f"{ps[x].get('name')} ({ps[x].get('wants')})" for x in ahead if _fresh(ps[x]) and int(ps[x].get("wants") or 0))
            return False, f"higher-priority project{'s' if len(who.split(',')) > 1 else ''} first: {who} — {cap - used} free slot{'s' if cap - used != 1 else ''}"
        if reserve:
            e = ps.get(k) or {"workdir": str(Path(workdir).resolve()), "name": Path(workdir).name, "first": time.time()}
            e["reserved"] = list(e.get("reserved") or []) + [time.time()]
            e.setdefault("at", time.time())
            ps[k] = e
            _write("projects.json", ps)
        return True, ""


def wants_of(status: dict) -> int:
    """From auto-continue's status: lanes that are free and have a next ticket, while it is active."""
    if (status or {}).get("state") != "active":
        return 0
    nxt, run = status.get("next") or {}, status.get("running") or {}
    return sum(1 for lane in ("main", "small") if nxt.get(lane) and not run.get(lane))


# ---------- v0.80.49 stop / start a project from the Projects page ----------
def entry(pid: str) -> dict | None:
    e = _read("projects.json", {}).get(pid)
    return dict(e) if e else None


def _ping(port) -> dict | None:
    import json as _j
    import urllib.request as _ur
    try:
        with _ur.urlopen(f"http://127.0.0.1:{int(port)}/api/ping", timeout=3) as r:
            d = _j.loads(r.read().decode("utf-8"))
            return d if isinstance(d, dict) else None
    except Exception:
        return None


def _same_dir(a, b) -> bool:
    try:
        return Path(str(a)).resolve() == Path(str(b)).resolve()
    except OSError:
        return False


def stop(pid: str, mode: str) -> dict:
    """Ask that project's dashboard to stop (drain | now). Checks the port really serves that project first."""
    import json as _j
    import urllib.request as _ur
    e = entry(pid)
    if not e:
        raise KeyError(pid)
    p = _ping(e.get("port")) if e.get("port") else None
    if not p or not _same_dir(p.get("workdir") or "", e.get("workdir") or ""):
        raise RuntimeError(f"{e.get('name') or pid} isn't answering on :{e.get('port')} — it may already be stopped")
    req = _ur.Request(f"http://127.0.0.1:{int(e['port'])}/api/daemon/stop", data=_j.dumps({"mode": mode}).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    try:
        with _ur.urlopen(req, timeout=10) as r:
            return _j.loads(r.read().decode("utf-8"))
    except _ur.HTTPError as he:
        if he.code in (404, 405):   # v0.80.54 a dashboard on a kit before v0.80.49 has no /api/daemon/stop ("not found")
            return _stop_old(e, p)
        raise


def _stop_old(e: dict, p: dict) -> dict:
    """v0.80.54 stop a dashboard that runs a kit from before v0.80.49 the way `afk down` does: end its process — only
    when no run is live (its runs couldn't be paused and resumed)."""
    import os
    import signal
    name = e.get("name") or e.get("workdir")
    live = int(p.get("live_runs") or 0)
    if live:
        raise RuntimeError(f"{name} runs an older kit{' (' + str(p['version']) + ')' if p.get('version') else ''} that can't be "
                           f"stopped from here while {live} run(s) are live — wait for them, or stop it in its window "
                           f"(Ctrl+C) / `afk down` in its folder")
    pid = int(p.get("pid") or 0)
    if not pid:
        raise RuntimeError(f"{name} runs an older kit that doesn't say its pid — stop it in its window (Ctrl+C)")
    os.kill(pid, getattr(signal, "SIGTERM", 15))
    return {"ok": True, "mode": "now", "old_kit": True, "pid": pid}


def start(pid: str) -> dict:
    """Start a stopped project's dashboard in the background (no window): `afk up --port <its port>` in its folder,
    output to .agentickit/daemon.log."""
    import os
    import subprocess
    import sys
    e = entry(pid)
    if not e:
        raise KeyError(pid)
    wd = Path(e.get("workdir") or "")
    if not (wd / ".agentickit").is_dir():
        raise RuntimeError(f"{wd} is not an AgenticKit project folder any more")
    if _fresh(e) or (e.get("port") and _ping(e["port"])):
        raise RuntimeError(f"{e.get('name') or pid} is already running")
    logp = wd / ".agentickit" / "daemon.log"
    args = [sys.executable, "-m", "agentickit", "up"] + (["--port", str(int(e["port"]))] if e.get("port") else [])
    kw: dict = {"cwd": str(wd), "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000   # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
    else:
        kw["start_new_session"] = True
    env = dict(os.environ)
    env.pop("AGENTICKIT_TASK_ID", None)
    with open(logp, "ab") as fh:
        fh.write(f"\n--- started from the Projects page {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
        fh.flush()
        proc = subprocess.Popen(args, stdout=fh, stderr=subprocess.STDOUT, env=env, **kw)
    return {"ok": True, "pid": proc.pid, "port": e.get("port"), "log": ".agentickit/daemon.log"}
