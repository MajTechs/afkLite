"""v0.74 shift reports: a short report of what happened since the last one — done, not done, issues, errors, what
needs you, alerts. You choose when (after the queue empties, at the end of auto-continue's hours, every N hours, daily
at a time, or by hand), how (plain, no model — or a Haiku summary on top) and where (the dashboard, a desktop
notification, a page in the brain, your phone). It stays quiet when nothing changed and during quiet hours.

  reports:
    when: [queue_empty, hours_end]   # queue_empty · hours_end · every · daily · (manual is always there)
    every_hours: 0                   # with `every`
    daily_at: "08:30"                # with `daily`
    summary: plain                   # plain | haiku (never for a project on sovereign routing: it stays plain)
    to: [dashboard, desktop, brain]  # + phone (remote devices, paid)
    quiet: {start: "23:00", end: "07:00"}
    skip_unchanged: true
    push_url: ""                     # phone: an ntfy-style URL the headline is POSTed to (optional; the phone page has them all)

Reports live in `.agentickit/reports/` (the last 60); `GET /api/reports`, `POST /api/reports/now`.
"""
from __future__ import annotations
from .fsutil import replace as _fsreplace

import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

TRIGGERS = ("queue_empty", "hours_end", "every", "daily")
CHANNELS = ("dashboard", "desktop", "brain", "phone")
DEFAULTS = {"when": ["queue_empty", "hours_end"], "every_hours": 0, "daily_at": "", "summary": "plain",
            "to": ["dashboard", "desktop"], "quiet": {"start": "", "end": ""}, "skip_unchanged": True,
            "push_url": ""}
KEEP = 60


def settings(w) -> dict:
    from .config_file import load_config
    c = (load_config(Path(w)) or {}).get("reports") or {}
    out = json.loads(json.dumps(DEFAULTS))
    if isinstance(c, dict):
        for k in DEFAULTS:
            v = c.get(k)
            if k == "when" and v is None:
                v = c.get("on", c.get(True))   # also `on:` (YAML 1.1 reads an unquoted `on:` key as the boolean true)
            if v is not None:
                out[k] = v
    out["when"] = [x for x in (out["when"] if isinstance(out["when"], list) else [out["when"]]) if x in TRIGGERS]
    out["to"] = [x for x in (out["to"] if isinstance(out["to"], list) else [out["to"]]) if x in CHANNELS]
    out["summary"] = out["summary"] if out["summary"] in ("plain", "haiku") else "plain"
    try:
        out["every_hours"] = max(0.0, min(168.0, float(out["every_hours"] or 0)))
    except (TypeError, ValueError):
        out["every_hours"] = 0.0
    out["daily_at"] = str(out["daily_at"] or "").strip()
    q = out["quiet"] if isinstance(out["quiet"], dict) else {}
    out["quiet"] = {"start": str(q.get("start") or "").strip(), "end": str(q.get("end") or "").strip()}
    out["skip_unchanged"] = bool(out["skip_unchanged"])
    u = str(out["push_url"] or "").strip()
    out["push_url"] = u if u.startswith(("https://", "http://")) else ""
    return out


def _dir(w) -> Path:
    return Path(w) / ".agentickit" / "reports"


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


def _hm(s: str):
    try:
        h, m = [int(x) for x in s.split(":")[:2]]
        return h * 60 + m
    except (ValueError, AttributeError):
        return None


def in_quiet(q: dict, now: datetime | None = None) -> bool:
    a, b = _hm(q.get("start") or ""), _hm(q.get("end") or "")
    if a is None or b is None or a == b:
        return False
    now = now or datetime.now()
    m = now.hour * 60 + now.minute
    return (a <= m < b) if a < b else (m >= a or m < b)


def _t(e) -> str:
    return e.type.value if hasattr(e.type, "value") else str(e.type)


def build(w, log=None, needs=None, gates=None, since: float | None = None) -> dict:
    """The facts since `since` (default: the last report, or 24 h). No model."""
    w = Path(w)
    now = time.time()
    since = since or float(_state(w).get("last_at") or (now - 86400))
    iso = datetime.fromtimestamp(since, timezone.utc).isoformat()
    r: dict = {"since": since, "at": now, "done": [], "not_done": [], "issues": [], "errors": [], "needs": [], "alerts": []}
    if log is not None:
        try:
            for e in log.events_of_type_since(["merge.completed", "task.failed", "agent.failed", "run.stuck", "budget.exceeded",
                                               "failsafe.switched", "killswitch.fired"], iso, limit=20000):
                x = e.data or {}
                t = _t(e)
                if t == "merge.completed":
                    from .mergeinfo import merge_landed as _landed
                    if _landed(x) and x.get("ticket"):
                        r["done"].append(str(x["ticket"]))
                    elif x.get("ticket"):
                        r["errors"].append(f"{x['ticket']}: merge did not land")
                elif t in ("task.failed", "agent.failed"):
                    r["errors"].append(f"{x.get('ticket') or e.task_id[:8]}: {str(x.get('error') or x.get('reason') or 'failed')[:140]}")
                elif t == "run.stuck":
                    r["issues"].append(f"{x.get('ticket') or e.task_id[:8]}: stuck — {str(x.get('reason') or '')[:120]}")
                else:
                    r["issues"].append(f"{t}: {str(x.get('reason') or x.get('text') or '')[:120]}")
        except Exception:
            pass
    r["done"] = list(dict.fromkeys(r["done"]))
    r["errors"] = list(dict.fromkeys(r["errors"]))[:20]
    r["issues"] = list(dict.fromkeys(r["issues"]))[:20]
    try:
        from .backlog import load_backlog
        bl = load_backlog(w / "BACKLOG.md")
        for t in bl.tickets:
            if t.status in ("todo", "in_progress", "handoff", "blocked") and not getattr(t, "derived", False):
                r["not_done"].append({"id": t.id, "status": t.status, "title": t.title[:80]})
        titles = {t.id: t.title[:80] for t in bl.tickets}
        # v0.75.2: also what turned done on the board since the last report (a ticket can land without a kit merge event)
        done_now = sorted(t.id for t in bl.tickets if t.status == "done" and not getattr(t, "derived", False))
        r["done_ids"] = done_now
        prev = _state(w).get("done_ids")
        if prev is not None:
            r["done"] += [d for d in done_now if d not in set(prev) and d not in r["done"]]
        r["done"] = [f"{d}: {titles.get(d, '')}".rstrip(": ") for d in r["done"]]
    except Exception:
        pass
    if needs is not None:
        try:
            r["needs"] = [f"{c.get('ticket') or ''}: {str(c.get('question') or c.get('text') or '')[:140]}".strip(": ")
                          for c in needs.scan()][:20]
        except Exception:
            pass
    if gates is not None:
        try:
            r["needs"] += [f"merge gate {g.get('ticket') or g.get('id')}: {g.get('from') or ''} → {g.get('into') or ''}" for g in gates.pending()][:10]
        except Exception:
            pass
    try:
        from .alerts import open_alerts
        r["alerts"] = [f"{a['kind']}: {a['title']}" + (f" — {str(a.get('body') or '')[:100]}" if a.get("body") else "")
                       for a in open_alerts(w) if a.get("kind") not in ("question", "merged", "report")
                       and float(a.get("last") or a.get("at") or 0) >= since][:15]
    except Exception:
        pass
    r["signature"] = json.dumps([r["done"], r["errors"], r["issues"], r["needs"], r["alerts"],
                                 sorted((x["id"], x["status"]) for x in r["not_done"])], sort_keys=True)
    r["headline"] = headline(r)
    r["markdown"] = markdown(r)
    return r


def headline(r: dict) -> str:
    bits = [f"{len(r['done'])} done"]
    blocked = sum(1 for x in r["not_done"] if x["status"] == "blocked")
    bits.append(f"{len(r['not_done'])} not done" + (f" ({blocked} blocked)" if blocked else ""))
    if r["errors"]:
        bits.append(f"{len(r['errors'])} error{'s' if len(r['errors']) != 1 else ''}")
    if r["issues"]:
        bits.append(f"{len(r['issues'])} issue{'s' if len(r['issues']) != 1 else ''}")
    bits.append(f"{len(r['needs'])} need{'s' if len(r['needs']) == 1 else ''} you" if r["needs"] else "nothing needs you")
    return " · ".join(bits)


def markdown(r: dict) -> str:
    since = datetime.fromtimestamp(r["since"]).strftime("%d %b %H:%M")
    L = [f"# Report — {datetime.fromtimestamp(r['at']).strftime('%d %b %H:%M')}", "", f"Since {since}. {r['headline']}."]
    if r.get("summary_text"):
        L += ["", r["summary_text"]]

    def sec(title, items):
        if items:
            L.extend(["", f"## {title} ({len(items)})"] + [f"- {i}" for i in items])
    sec("Needs you", r["needs"])
    sec("Errors", r["errors"])
    sec("Issues", r["issues"])
    sec("Alerts", r["alerts"])
    sec("Done", r["done"])
    sec("Not done", [f"{x['id']} [{x['status']}] {x['title']}" for x in r["not_done"]][:25])
    return "\n".join(L) + "\n"


def haiku_summary(w, r: dict, model: str = "haiku") -> tuple[str, float]:
    """Two or three plain sentences over the facts (a hosted model: never for a sovereign project — the caller checks)."""
    from .claudebin import claude_exe
    facts = r["markdown"][:6000]
    prompt = ("Summarise this AgenticKit shift report for the project owner in at most 3 short sentences: what got done, "
              "what is stuck or failing and why, and exactly what they need to do. No greeting, no markdown, no invented "
              "facts.\n\n" + facts)
    try:   # v0.80.6 without Claude = no Claude: the project's agent tool writes the summary, or there is none
        from . import cliagents as _ca
        _kind, _st = _ca.side_route(Path(w))
        if _kind == "off":
            return "", 0.0
        if _kind == "tool":
            return (_ca.side_text_blocking(Path(w), prompt, 120) or "").strip()[:800], 0.0
    except Exception:
        pass
    from .config_file import side_env
    env = side_env(w)   # v0.80.43 the project's endpoint (a gateway project never calls Anthropic)
    env["AGENTICKIT_URL"] = "http://127.0.0.1:9"
    p = subprocess.run([claude_exe(), "-p", "--model", model, "--output-format", "json", "--strict-mcp-config",
                        "--disallowedTools", "Bash", "PowerShell", "Read", "Edit", "Write", "WebFetch", "WebSearch", "Task"],
                       input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env,
                       cwd=str(_dir(w)), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        j = json.loads(p.stdout)
        return str(j.get("result") or "").strip()[:800], float(j.get("total_cost_usd") or 0)
    except ValueError:
        return "", 0.0


def save(w, r: dict) -> dict:
    d = _dir(w)
    d.mkdir(parents=True, exist_ok=True)
    rid = time.strftime("%Y%m%d-%H%M%S")
    rec = {k: r[k] for k in ("since", "at", "done", "not_done", "issues", "errors", "needs", "alerts", "headline", "markdown")}
    rec.update(id=rid, why=r.get("why", ""), summary=r.get("summary_text", ""), cost=r.get("summary_cost", 0.0))
    (d / f"{rid}.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    for old in sorted(d.glob("2*.json"))[:-KEEP]:
        try:
            old.unlink()
        except OSError:
            pass
    st = _state(w)
    st.update(last_at=r["at"], last_signature=r["signature"], last_id=rid)
    if r.get("done_ids") is not None:
        st["done_ids"] = r["done_ids"]
    _save_state(w, st)
    return rec


def listing(w, n: int = 20) -> list[dict]:
    out = []
    for p in sorted(_dir(w).glob("2*.json"), reverse=True)[:n]:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def write_brain(w, rec: dict) -> Path:
    p = Path(w) / ".brain" / "wiki" / "system" / "reports" / f"report-{rec['id']}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(rec["markdown"], encoding="utf-8")
    return p


def due(w, s: dict, *, queue_empty: bool = False, hours_end: bool = False, now: datetime | None = None) -> str:
    """Which trigger fires now ('' = none). queue_empty / hours_end are edges the daemon saw this tick."""
    now = now or datetime.now()
    st = _state(w)
    last = float(st.get("last_at") or 0)
    if "queue_empty" in s["when"] and queue_empty:
        return "the queue emptied"
    if "hours_end" in s["when"] and hours_end:
        return "auto-continue's hours ended"
    if "every" in s["when"] and s["every_hours"] > 0 and time.time() - last >= s["every_hours"] * 3600:
        return f"every {s['every_hours']:g} h"
    if "daily" in s["when"] and s["daily_at"]:
        m = _hm(s["daily_at"])
        today = now.strftime("%Y-%m-%d")
        if m is not None and now.hour * 60 + now.minute >= m and st.get("daily_day") != today:
            st["daily_day"] = today
            _save_state(w, st)
            return f"daily at {s['daily_at']}"
    return ""


def unchanged(w, r: dict) -> bool:
    return r["signature"] == _state(w).get("last_signature")


def save_settings(w, body: dict) -> dict:
    from .config_file import set_section_option
    cur = settings(w)
    for k in DEFAULTS:
        if k in body:
            v = body[k]
            set_section_option(Path(w), "reports", k, v)
    del cur
    return settings(w)


def haiku_allowed(w) -> bool:
    """A hosted summary is never offered for a project on sovereign routing."""
    try:
        from .config_file import load_config
        sv = (load_config(Path(w)) or {}).get("sovereign") or {}
        if isinstance(sv, dict) and str(sv.get("mode") or "off") == "project":
            return False
        from . import ext as _ext
        return bool(_ext.call("providers.hosted_ok", Path(w), "", default=True))
    except Exception:
        return False
