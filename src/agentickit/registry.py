"""Multi-daemon registry: lets one dashboard show every running AgenticKit daemon.

Each daemon writes a heartbeat entry into a shared JSON file. The dashboard's
/api/daemons endpoint reads it and probes each entry's /api/ping. The registry
file lives in the user's home dir by default (daemons from different repos all
see the same list); set AGENTICKIT_REGISTRY to override.

Cross-platform: pure stdlib, Path.home(), atomic-ish tmp+replace writes.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

HEARTBEAT_S = 10      # how often a daemon rewrites its entry
STALE_S = 30          # entries older than this are considered dead


def registry_path() -> Path:
    env = os.environ.get("AGENTICKIT_REGISTRY")
    if env:
        return Path(env)
    return Path.home() / ".agentickit" / "daemons.json"


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _save(path: Path, data: dict) -> None:
    # v0.80.52 every dashboard used the same `daemons.tmp`; on Windows a replace while another one held the file failed
    # the whole startup ("WinError 32 … being used by another process"). Own temp file + retried replace.
    from .fsutil import write_text_atomic
    write_text_atomic(path, json.dumps(data, indent=1))


def register(path: Path, port: int, workdir: str, pid: int) -> None:
    """Write/refresh this daemon's entry."""
    data = _load(path)
    data[str(port)] = {"port": port, "workdir": workdir, "pid": pid,
                       "started": time.time(), "seen": time.time()}
    _save(path, data)


def deregister(path: Path, port: int) -> None:
    data = _load(path)
    if data.pop(str(port), None) is not None:
        _save(path, data)


def list_live(path: Path) -> list[dict]:
    """All entries with a fresh heartbeat, pruned of stale ones."""
    data = _load(path)
    now = time.time()
    live, changed = [], False
    for key, entry in list(data.items()):
        if now - entry.get("seen", 0) > STALE_S:
            del data[key]
            changed = True
        else:
            live.append(entry)
    if changed:
        _save(path, data)
    return sorted(live, key=lambda e: e["port"])
