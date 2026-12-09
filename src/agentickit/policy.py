"""v0.46 policies — the project's rules in one place, enforced by the kit, listed for you and the audit export.

Configured (config `policy:`):
  never_touch   globs agents may not edit (Edit / Write / MultiEdit / NotebookEdit are refused by the guard hook)
  human_merge   globs whose changes always wait for your merge, even with auto-merge on
  day_usd       no new ticket starts once today's spend has reached this ($, 0 = off)
  ticket_usd    a ticket isn't started again once its runs have cost this much ($, 0 = off)

`rules()` also lists what is always on or set elsewhere (guard rails, merge gates, security reviews, residency,
budgets, trust tiers), so one page shows every rule in force — the Policies panel, `afk policy`, and the audit
export all read it.
"""
from __future__ import annotations

import fnmatch
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from datetime import datetime, timezone
from pathlib import Path

DEFAULTS = {"never_touch": [], "human_merge": [], "day_usd": 0.0, "ticket_usd": 0.0}


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        p = load_config(workdir).get("policy") or {}
    except Exception:
        p = {}
    out = {k: p.get(k, v) for k, v in DEFAULTS.items()}
    for k in ("never_touch", "human_merge"):
        v = out[k]
        out[k] = [str(x).strip().replace("\\", "/") for x in (v if isinstance(v, (list, tuple)) else str(v or "").split(",")) if str(x).strip()]
    for k in ("day_usd", "ticket_usd"):
        try:
            out[k] = max(0.0, float(out[k] or 0))
        except (TypeError, ValueError):
            out[k] = 0.0
    return out


def match(globs: list[str], rel: str) -> str:
    """The first glob `rel` (repo-relative, forward slashes) matches, else ''. `dir/` and `dir/**` cover a folder."""
    r = (rel or "").replace("\\", "/").removeprefix("./")
    for g in globs:
        gg = g.removeprefix("./")
        if gg.endswith("/"):
            gg += "**"
        if fnmatch.fnmatch(r, gg) or (gg.endswith("/**") and (r == gg[:-3] or r.startswith(gg[:-2]))) \
                or ("/" not in gg and fnmatch.fnmatch(r.rsplit("/", 1)[-1], gg)):
            return g
    return ""


def edit_denied(workdir: Path, rel: str) -> str:
    g = match(settings(workdir)["never_touch"], rel)
    return (f"AgenticKit policy: {rel} matches never_touch `{g}` — agents may not edit it. If the ticket needs a change "
            "there, say so in your result block and the user will make it.") if g else ""


def merge_holds(workdir: Path, target: str, from_ref: str) -> list[str]:
    """Changed files in HEAD...from_ref that need your merge (human_merge)."""
    globs = settings(workdir)["human_merge"]
    if not globs:
        return []
    try:
        r = _bounded(["git", "-C", str(target), "diff", "--name-only", f"HEAD...{from_ref}"], capture_output=True,
                           text=True, timeout=60, encoding="utf-8", errors="replace")
        files = [l.strip() for l in (r.stdout or "").splitlines() if l.strip()]
    except Exception:
        return []
    out = []
    for f in files:
        g = match(globs, f)
        if g:
            out.append(f"{f} ({g})")
    return out


def _spend_since(log, since_iso: str, task_ids: set | None = None) -> float:
    from .model_routing import turn_cost
    n = lambda d, k: int(d.get(k) or 0)
    tot = 0.0
    for e in log.events_of_type_since(["agent.turn"], since_iso, limit=200000):
        if task_ids is not None and e.task_id not in task_ids:
            continue
        d = e.data or {}
        try:
            tot += turn_cost(str(d.get("model") or ""), n(d, "in"), n(d, "out"), n(d, "cr"), n(d, "cw"), n(d, "c1h"), n(d, "c5m"))
        except Exception:
            pass
    return tot


def start_refusal(workdir: Path, log, ticket: str = "") -> str:
    """'' or why a new run may not start (day_usd / ticket_usd)."""
    s = settings(workdir)
    if log is None or not (s["day_usd"] or (s["ticket_usd"] and ticket)):
        return ""
    if s["day_usd"]:
        mid = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
        spent = _spend_since(log, mid)
        if spent >= s["day_usd"]:
            return f"policy day_usd: ${spent:.2f} spent today of ${s['day_usd']:.2f} — new tickets wait until tomorrow (or raise it)"
    if s["ticket_usd"] and ticket:
        from .outcomes import TICKET
        ids = set()
        try:
            for t in log.list_tasks(limit=3000):
                m = TICKET.search(getattr(t, "title", "") or "")
                if m and m.group(1) == ticket:
                    ids.add(t.id)
        except Exception:
            pass
        if ids:
            spent = _spend_since(log, "1970-01-01T00:00:00+00:00", ids)
            if spent >= s["ticket_usd"]:
                return f"policy ticket_usd: {ticket} has cost ${spent:.2f} of ${s['ticket_usd']:.2f} — look at it before it runs again"
    return ""


def rules(workdir: Path) -> list[dict]:
    """Every rule in force: [{area, rule, how, source}] — configured here, set elsewhere, or always on."""
    w = Path(workdir)
    s = settings(w)
    out = []
    add = lambda area, rule, how, source: out.append({"area": area, "rule": rule, "how": how, "source": source})
    for g in s["never_touch"]:
        add("files", f"agents never edit `{g}`", "guard hook refuses the edit", "policy.never_touch")
    for g in s["human_merge"]:
        add("merges", f"changes to `{g}` always wait for your merge", "merge gate check, even with auto-merge on", "policy.human_merge")
    if s["day_usd"]:
        add("cost", f"no new ticket after ${s['day_usd']:.2f} spent in a day", "start refused", "policy.day_usd")
    if s["ticket_usd"]:
        add("cost", f"a ticket stops being restarted after ${s['ticket_usd']:.2f}", "start refused", "policy.ticket_usd")
    try:
        from .config_file import load_config, merge_settings
        cfg = load_config(w)
        ms = merge_settings(w)
        add("merges", "auto-merge " + ("on: a merge lands when every check passes" if ms.get("auto_merge") else "off: every merge waits for you"),
            "merge gate", "git.auto_merge")
        sg = cfg.get("security_globs") or []
        if sg:
            add("review", f"security review required for {', '.join(map(str, sg[:6]))}", "merge gate needs a security PASS", "security_globs")
        b = cfg.get("budget") or {}
        if b.get("enabled"):
            add("cost", f"at most {b.get('max_agent_runs_per_5h', 60)} agent runs per 5 h", "start refused", "budget")
    except Exception:
        pass
    try:
        from . import ext as _ext
        if _ext.call("providers.residency", w, default="off") != "off":
            add("data", "code goes only to your Claude endpoint and models on this PC", "outside providers unusable", "governance.residency")
    except Exception:
        pass
    try:
        from .providers import load as _pl
        caps = [p for p in _pl(w)["list"] if float(p.get("daily_usd") or 0) > 0]
        for p in caps:
            add("cost", f"provider {p['id']} capped at ${float(p['daily_usd']):.2f} a day", "start refused", "providers")
    except Exception:
        pass
    for area, rule, how in (
            ("files", "agents edit only inside their own worktree (and .brain/)", "guard hook"),
            ("files", "no secrets written into files; credentials files are never read", "guard hook + secret scan"),
            ("shell", "no force-push, no pipe-to-shell downloads, no known exfiltration hosts, no killing processes by name", "guard hook"),
            ("web", "web research only through the researcher; web text that addresses the agent is quarantined", "guard + quarantine"),
            ("brain", "notes that address the agent are quarantined; agent-written notes rank below yours; other projects' notes rank lower still", "trust tiers + linter"),
            ("brain", "lessons become trusted only when separate tickets reach them or you verify them; at most 3 a week", "promotion gate"),
            ("records", "every merge decision, switch and export is in a tamper-evident journal", "hash chain"),
            ("commits", "every agent commit says which run, ticket, role and model made it", "commit trailers")):
        add(area, rule, how, "built in")
    return out
