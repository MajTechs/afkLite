"""v0.53 morning digest: what happened while you were away, and what is waiting for you — one page, no model.

At `digest.time` (local, daily; empty = off) the daemon writes `.brain/wiki/system/digest-<date>.md` covering the
last 24 hours: tickets merged, runs that failed or were parked, questions and merge gates waiting for you, security
and firewall warnings, the kit's own calls (quota holds, routes, loop breaker), branches that will conflict, and the
outcome numbers (cost, rework, first-time-green). `digest.notify` also raises one desktop notification.
`GET /api/digest` builds it on demand; `afk digest` prints it.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULTS = {"time": "08:30", "notify": False}


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = (load_config(workdir) or {}).get("digest") or {}
    except Exception:
        c = {}
    out = dict(DEFAULTS)
    out.update({k: c[k] for k in DEFAULTS if c.get(k) is not None})
    out["time"] = str(out["time"] or "").strip()
    out["notify"] = bool(out["notify"])
    return out


def _t(e) -> str:
    return e.type.value if hasattr(e.type, "value") else str(e.type)


def build(workdir: Path, log=None, needs=None, gates=None, hours: int = 24) -> dict:
    w = Path(workdir)
    since_ts = time.time() - hours * 3600
    since = datetime.fromtimestamp(since_ts, timezone.utc).isoformat()
    d: dict = {"hours": hours, "merged": [], "failed": [], "security": [], "waiting": [], "gates": [], "kit": [], "overlaps": []}
    if log is not None:
        try:
            for e in log.events_of_type_since(["merge.completed", "task.failed", "agent.failed", "security.triggered",
                                               "guard.blocked"], since, limit=20000):
                x = e.data or {}
                t = _t(e)
                if t == "merge.completed":
                    from .mergeinfo import merge_landed as _landed, merge_error as _merr
                    if _landed(x):
                        d["merged"].append(str(x.get("ticket") or x.get("message") or e.task_id)[:80])
                    else:   # v0.80.1: a merge that did not land is a failure, not a merge
                        d["failed"].append(f"{x.get('ticket') or e.task_id[:8]}: merge did not land ({_merr(x)[:80] or 'no commit'})")
                elif t in ("task.failed", "agent.failed"):
                    d["failed"].append(f"{x.get('ticket') or e.task_id[:8]}: {str(x.get('error') or x.get('reason') or '')[:100]}")
                elif t == "security.triggered" and x.get("kind") in ("firewall", "deps", "launch", "quarantine"):
                    d["security"].append(f"{x.get('kind')}: {str(x.get('text') or '; '.join(x.get('rules') or []) or x.get('excerpt') or '')[:140]}")
                elif t == "guard.blocked":
                    d["security"].append(f"guard blocked: {str(x.get('reason') or '')[:140]}")
        except Exception:
            pass
    d["merged"] = list(dict.fromkeys(d["merged"]))
    if needs is not None:
        try:
            d["waiting"] = [f"{c.get('ticket') or ''}: {str(c.get('question') or c.get('text') or '')[:120]}".strip(": ")
                            for c in needs.scan()][:20]
        except Exception:
            pass
    if gates is not None:
        try:
            d["gates"] = [f"{g.get('ticket') or g.get('id')}: {g.get('from') or ''} → {g.get('into') or ''}" for g in gates.pending()][:20]
        except Exception:
            pass
    try:
        from .kitlog import read
        d["kit"] = [f"{k.get('ticket') or '-'} {k['kind']}: {k['what']} — {k.get('why', '')}"[:200] for k in read(w, since=since_ts)][-15:]
    except Exception:
        pass
    try:
        from .conflicts import predict
        from .config_file import merge_settings
        for p in predict(w, __import__("agentickit.branches", fromlist=["x"]).integration_branch(w, "main")):
            d["overlaps"].append(f"{p['a']} × {p['b']}: " + (f"CONFLICT in {', '.join(p['conflicts'][:3])}" if p["conflicts"]
                                                              else f"both change {', '.join(p['files'][:3])}"))
    except Exception:
        pass
    try:
        from . import ext as _ext
        d["tos"] = (_ext.call("pace.report", w, default={}) or {}).get("findings") or []
    except Exception:
        d["tos"] = []
    try:
        from .outcomes import summary
        s = summary(w, days=1)
        d["numbers"] = {k: s.get(k) for k in ("tickets", "cost_median", "rework_per_ticket", "checks_first_pass_pct", "asked_pct")}
    except Exception:
        d["numbers"] = {}
    d["markdown"] = markdown(d)
    return d


def markdown(d: dict) -> str:
    day = datetime.now().strftime("%A %d %B %Y")
    L = [f"# Digest — {day}", "", f"Last {d['hours']} hours."]

    def sec(title, items, empty=""):
        if items:
            L.extend(["", f"## {title} ({len(items)})"] + [f"- {i}" for i in items])
        elif empty:
            L.extend(["", f"## {title}", f"- {empty}"])
    sec("Waiting for you", d["waiting"] + [f"merge gate {g}" for g in d["gates"]], "nothing")
    sec("Merged", d["merged"], "nothing merged")
    sec("Failed or parked", d["failed"])
    sec("Will conflict", d["overlaps"])
    sec("Security", d["security"][:15])
    sec("The kit's calls", d["kit"])
    sec("ToS-safe preset", d.get("tos") or [])
    n = {k: v for k, v in (d.get("numbers") or {}).items() if v is not None}
    if n:
        L += ["", "## Numbers"] + [f"- {k.replace('_', ' ')}: {v}" for k, v in n.items()]
    return "\n".join(L) + "\n"


def write(workdir: Path, d: dict) -> Path:
    p = Path(workdir) / ".brain" / "wiki" / "system" / f"digest-{datetime.now().strftime('%Y-%m-%d')}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(d["markdown"], encoding="utf-8")
    return p


def due(cfg: dict, last_day: str, now: datetime | None = None) -> bool:
    """True once per day, at or after cfg['time']."""
    if not cfg.get("time"):
        return False
    now = now or datetime.now()
    try:
        hh, mm = [int(x) for x in cfg["time"].split(":")[:2]]
    except ValueError:
        return False
    return now.strftime("%Y-%m-%d") != last_day and (now.hour, now.minute) >= (hh, mm)


def headline(d: dict) -> str:
    w = len(d["waiting"]) + len(d["gates"])
    return (f"{len(d['merged'])} merged, {len(d['failed'])} failed, {w} waiting for you"
            + (f", {len(d['overlaps'])} branch overlap(s)" if d["overlaps"] else "")
            + (f", {len(d['security'])} security note(s)" if d["security"] else ""))
