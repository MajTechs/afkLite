"""v0.73.13 your own automations after a build (free, zero tokens): commands YOU set that run on a trigger, and what
happens when one fails.

  automations.after:
    - name: e2e
      on: merge            # merge (a ticket landed) · epic (the last ticket of an epic landed) · schedule · manual
      cmd: npm run test:e2e
      cwd: frontend        # optional, inside the project
      cron: "0 3 * * *"    # on: schedule only (local time)
      on_fail: warn        # warn (an alert) · bug (a bug ticket draft in NEEDS YOU) · pause (pause the queue + alert)
      timeout_minutes: 15
      enabled: true

They run in the main checkout, one at a time, never while a merge is running in it. A failing automation drafts at
most one bug ticket a day (a flaky suite can't flood the board); the draft waits in NEEDS YOU until you add it. Each
run's output is kept in `.agentickit/automations/<name>-<time>.log`.
"""
from __future__ import annotations
from .fsutil import replace as _fsreplace

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

TRIGGERS = ("merge", "epic", "schedule", "manual")
ON_FAIL = ("warn", "bug", "pause")
_LOCK = threading.Lock()


def _dir(w) -> Path:
    return Path(w) / ".agentickit" / "automations"


def settings(w) -> list[dict]:
    from .config_file import load_config
    a = (load_config(Path(w)) or {}).get("automations") or {}
    raw = a.get("after") if isinstance(a, dict) else None
    out, seen = [], set()
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict) or not str(e.get("cmd") or "").strip():
            continue
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", str(e.get("name") or "")).strip("-")[:40] or f"automation-{len(out) + 1}"
        if name in seen:
            continue
        seen.add(name)
        on = e.get("on", e.get(True))   # YAML 1.1 reads an unquoted `on:` key as the boolean true
        out.append({"name": name, "on": on if on in TRIGGERS else "merge", "cmd": str(e["cmd"]).strip(),
                    "cwd": str(e.get("cwd") or "").strip().strip("/\\"), "cron": str(e.get("cron") or "").strip(),
                    "on_fail": e.get("on_fail") if e.get("on_fail") in ON_FAIL else "warn",
                    "timeout_minutes": max(1.0, min(180.0, float(e.get("timeout_minutes") or 15))),
                    "enabled": e.get("enabled", True) is not False})
    return out


def save(w, items: list[dict]) -> list[dict]:
    """The Settings editor's whole list (validated the same way settings() reads it)."""
    from .config_file import set_section_option
    clean = []
    for e in items or []:
        if isinstance(e, dict) and str(e.get("cmd") or "").strip():
            c = {k: e[k] for k in ("name", "on", "cmd", "cwd", "cron", "on_fail", "timeout_minutes", "enabled") if k in e}
            if "on" not in c and True in e:
                c["on"] = e[True]
            clean.append(c)
    set_section_option(Path(w), "automations", "after", clean)
    return settings(w)


def _state(w) -> dict:
    try:
        return json.loads((_dir(w) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(w, st: dict) -> None:
    d = _dir(w)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "state.json.tmp"
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    _fsreplace(tmp, d / "state.json")


def runs(w, limit: int = 30) -> list[dict]:
    return (_state(w).get("runs") or [])[-limit:][::-1]


def due_schedules(w, now: float | None = None) -> list[dict]:
    """Scheduled automations whose cron time passed since their last run (local time)."""
    try:
        from croniter import croniter
    except ImportError:
        return []
    now = now or time.time()
    st = _state(w).get("last") or {}
    out = []
    for e in settings(w):
        if not e["enabled"] or e["on"] != "schedule" or not e["cron"]:
            continue
        try:
            base = datetime.fromtimestamp(float(st.get(e["name"]) or (now - 60)))
            nxt = croniter(e["cron"], base).get_next(datetime).timestamp()
        except Exception:
            continue
        if nxt <= now:
            out.append(e)
    return out


def epic_done(w, ticket: str) -> str:
    """The epic of `ticket`, when every ticket in it is done now ('' otherwise)."""
    from .backlog import load_backlog
    try:
        bl = load_backlog(Path(w) / "BACKLOG.md")
        t = bl.get(ticket)
        if not t or not t.epic:
            return ""
        mates = [x for x in bl.tickets if x.epic == t.epic and not getattr(x, "derived", False)]
        return t.epic if mates and all(x.status == "done" or x.id == ticket for x in mates) else ""
    except Exception:
        return ""


def for_trigger(w, on: str) -> list[dict]:
    return [e for e in settings(w) if e["enabled"] and e["on"] == on]


def run_one(w, e: dict, why: str = "", ticket: str = "") -> dict:
    """Run one automation (blocking). Returns its record: {name, ok, rc, seconds, tail, log, why, ticket, at}."""
    w = Path(w)
    d = _dir(w)
    d.mkdir(parents=True, exist_ok=True)
    log = d / f"{e['name']}-{time.strftime('%Y%m%d-%H%M%S')}.log"
    cwd = (w / e["cwd"]).resolve() if e.get("cwd") else w.resolve()
    if not str(cwd).startswith(str(w.resolve())) or not cwd.is_dir():
        cwd = w.resolve()
    t0 = time.time()
    with _LOCK:
        try:
            with open(log, "wb") as fh:
                kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
                p = subprocess.Popen(e["cmd"], shell=True, cwd=str(cwd), stdout=fh, stderr=subprocess.STDOUT, **kw)
                try:
                    rc = p.wait(timeout=e["timeout_minutes"] * 60)
                except subprocess.TimeoutExpired:
                    _kill_tree(p)
                    rc = None
        except Exception as ex:
            log.write_text(f"could not run: {ex}\n", encoding="utf-8")
            rc = -1
    if isinstance(rc, int) and rc > 0x7FFFFFFF:   # Windows reports a negative exit code as unsigned (-4058 → 4294963238)
        rc -= 0x100000000
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    tail = "\n".join([x for x in text.splitlines() if x.strip()][-25:])
    rec = {"name": e["name"], "ok": rc == 0, "rc": rc, "seconds": round(time.time() - t0, 1), "tail": tail[-3000:],
           "log": log.as_posix(), "why": why, "ticket": ticket, "at": time.time(), "on_fail": e["on_fail"], "cmd": e["cmd"]}
    st = _state(w)
    st.setdefault("runs", []).append({k: v for k, v in rec.items() if k != "tail"} | {"tail": tail[-600:]})
    st["runs"] = st["runs"][-200:]
    st.setdefault("last", {})[e["name"]] = time.time()
    _save_state(w, st)
    return rec


def _kill_tree(p) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=20)
        else:
            import signal
            os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def bug_allowed(w, name: str, now: float | None = None) -> bool:
    """At most one bug draft per automation per day."""
    now = now or time.time()
    last = float((_state(w).get("bug_at") or {}).get(name) or 0)
    return now - last >= 86400


def note_bug(w, name: str) -> None:
    st = _state(w)
    st.setdefault("bug_at", {})[name] = time.time()
    _save_state(w, st)


def bug_draft(rec: dict) -> dict:
    """The bug ticket an automation failure drafts (ticket-writing format)."""
    where = f"{rec['cmd']}" + (f" (after {rec['ticket']})" if rec.get("ticket") else "")
    lines = [x for x in (rec.get("tail") or "").splitlines() if x.strip()][-8:]
    return {"title": f"Fix failing automation {rec['name']}"[:80],
            "detail": [f"why: the automation `{rec['name']}` failed (exit {rec['rc']}) — {rec.get('why') or 'its trigger'}",
                       f"where: {where}", f"log: {rec['log']} (Read it)", *[f"| {x[:180]}" for x in lines],
                       f"• `{rec['cmd']}` exits 0", "• the cause is fixed, not the check skipped", "kind: bug"]}
