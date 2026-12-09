"""v0.20 (#7) daemon watchdog — keeps `afk up` alive, cross-platform, without a service manager.

`afk watch add` remembers this repo (+ port) in `~/.agentickit/watch.json`; `afk watch`
loops: ping every daemon on the list, and when one misses two checks in a row it starts
`afk up --port N` detached in that repo (stdout → `.agentickit/daemon.log`). It never
restarts a daemon that answers, never touches a repo that is not on the list, and logs every
restart to `~/.agentickit/watch.log`.

`afk watch install` registers the watcher itself with the platform's own scheduler so it
survives logout / reboot: Windows Task Scheduler (`schtasks /SC ONLOGON`), macOS launchd
(`~/Library/LaunchAgents/com.agentickit.watch.plist`), Linux systemd --user. `remove` undoes it.

On the daemon side, startup settles runs that a crash left `running`: they are cancelled with
reason "daemon restarted", the ticket goes back to the queue, and the ticket's brief gets a
resume note (session id when the hooks recorded one) so the next run can `--resume`.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

WATCH = Path.home() / ".agentickit" / "watch.json"
LOG = Path.home() / ".agentickit" / "watch.log"


def _load() -> list[dict]:
    try:
        return json.loads(WATCH.read_text(encoding="utf-8")).get("daemons") or []
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    WATCH.parent.mkdir(parents=True, exist_ok=True)
    WATCH.write_text(json.dumps({"daemons": items}, indent=1), encoding="utf-8")


def add(workdir: Path, port: int) -> list[dict]:
    items = [d for d in _load() if int(d.get("port", 0)) != port]
    items.append({"workdir": str(Path(workdir).resolve()), "port": int(port)})
    _save(items)
    return items


def remove(port: int) -> list[dict]:
    items = [d for d in _load() if int(d.get("port", 0)) != port]
    _save(items)
    return items


def listing() -> list[dict]:
    return _load()


def ping(port: int, timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {msg}\n")
    except Exception:
        pass


def afk_exe() -> list[str]:
    """How to invoke AgenticKit from this interpreter (the venv's console script, else python -m)."""
    exe = Path(sys.executable)
    cand = exe.parent / ("afk.exe" if platform.system() == "Windows" else "afk")
    if cand.exists():
        return [str(cand)]
    return [str(exe), "-m", "agentickit.cli"]


def start_daemon(workdir: str, port: int) -> int | None:
    """Spawn `afk up --port N` detached in workdir; returns the pid."""
    logf = Path(workdir) / ".agentickit" / "daemon.log"
    logf.parent.mkdir(parents=True, exist_ok=True)
    out = open(logf, "a", encoding="utf-8")
    cmd = afk_exe() + ["up", "--port", str(port)]
    kw: dict = {"cwd": workdir, "stdout": out, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if platform.system() == "Windows":
        kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        p = subprocess.Popen(cmd, **kw)
        _log(f"started {cmd} in {workdir} pid={p.pid}")
        return p.pid
    except Exception as ex:
        _log(f"start failed for {workdir}:{port}: {ex}")
        return None


def loop(interval: int = 30, once: bool = False) -> None:
    misses: dict[int, int] = {}
    while True:
        for d in _load():
            port = int(d["port"]); wd = d["workdir"]
            if ping(port):
                misses[port] = 0
                continue
            misses[port] = misses.get(port, 0) + 1
            if misses[port] >= 2 and Path(wd).is_dir():
                _log(f"daemon :{port} down ({misses[port]} checks) — restarting")
                start_daemon(wd, port)
                misses[port] = 0
                time.sleep(8)
        if once:
            return
        time.sleep(max(5, interval))


# ---------- platform scheduler ----------
def install() -> str:
    sysname = platform.system()
    cmd = afk_exe() + ["watch"]
    if sysname == "Windows":
        tr = " ".join(f'"{c}"' if " " in c else c for c in cmd)
        r = subprocess.run(["schtasks", "/Create", "/F", "/SC", "ONLOGON", "/TN", "AgenticKit-watch", "/TR", tr, "/RL", "LIMITED"], capture_output=True, text=True)
        if r.returncode != 0:
            return f"schtasks failed: {r.stderr.strip() or r.stdout.strip()}"
        subprocess.run(["schtasks", "/Run", "/TN", "AgenticKit-watch"], capture_output=True, text=True)
        return "installed Task Scheduler task 'AgenticKit-watch' (runs at logon; started now)"
    if sysname == "Darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / "com.agentickit.watch.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        args = "".join(f"<string>{c}</string>" for c in cmd)
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.agentickit.watch</string>
<key>ProgramArguments</key><array>{args}</array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>{LOG}</string><key>StandardErrorPath</key><string>{LOG}</string>
</dict></plist>
""", encoding="utf-8")
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        r = subprocess.run(["launchctl", "load", str(plist)], capture_output=True, text=True)
        return f"installed launchd agent {plist}" + (f" (launchctl: {r.stderr.strip()})" if r.returncode else "")
    unit = Path.home() / ".config" / "systemd" / "user" / "agentickit-watch.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(f"""[Unit]
Description=AgenticKit daemon watchdog
[Service]
ExecStart={' '.join(cmd)}
Restart=always
RestartSec=10
[Install]
WantedBy=default.target
""", encoding="utf-8")
    r = subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True)
    r2 = subprocess.run(["systemctl", "--user", "enable", "--now", "agentickit-watch.service"], capture_output=True, text=True)
    return f"installed systemd user unit {unit}" + (f" ({r2.stderr.strip()})" if r2.returncode else "")


def uninstall() -> str:
    sysname = platform.system()
    if sysname == "Windows":
        r = subprocess.run(["schtasks", "/Delete", "/F", "/TN", "AgenticKit-watch"], capture_output=True, text=True)
        return "removed Task Scheduler task" if r.returncode == 0 else f"schtasks: {r.stderr.strip() or r.stdout.strip()}"
    if sysname == "Darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / "com.agentickit.watch.plist"
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        try:
            plist.unlink()
        except Exception:
            pass
        return "removed launchd agent"
    subprocess.run(["systemctl", "--user", "disable", "--now", "agentickit-watch.service"], capture_output=True)
    try:
        (Path.home() / ".config" / "systemd" / "user" / "agentickit-watch.service").unlink()
    except Exception:
        pass
    return "removed systemd user unit"
