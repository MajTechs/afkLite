"""v0.80.2 holds: what a ticket is waiting for, and when the wait is over.

A hold used to end the run as *failed* and park the ticket as blocked — three of them stopped auto-continue, and a
ticket that only needed a free folder or a plan reset sat there until someone unblocked it by hand.

kinds that clear by themselves (AUTO) — the ticket goes back to todo with the reason and is retried when clear:
  pool      no reused worktree is free           → one is free
  limit     the agent tool is at its plan limit  → the limit's reset time has passed
  tool_off  the tool / "other agent tools" is off → it is on again
  trust     the tool asked to trust the folder   → you allowed it
kinds that wait for you — the row goes to blocked with a NEEDS YOU note:
  rule (sovereign, tagged data, allow-list hold, provider without a model) · firewall · no_claude ·
  environment (v0.80.43: the pre-merge checks failed because of the machine, not the code) · anything else

State: .agentickit/holds.json  {ticket: {kind, reason, tool, auto, at, next}}
"""
from __future__ import annotations

import json
import time
from pathlib import Path

AUTO = ("pool", "limit", "tool_off", "trust")
RETRY_GAP_S = 60          # a cleared hold is retried at most this often per ticket
ROLES = ("planner", "architect", "coder", "test-writer", "reviewer", "qa", "security-auditor")


def _path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "holds.json"


def load(workdir: Path) -> dict:
    try:
        d = json.loads(_path(workdir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(workdir: Path, d: dict) -> None:
    p = _path(workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    from .fsutil import replace
    replace(tmp, p)


def note(workdir: Path, ticket: str, wait: dict) -> None:
    """Remember why `ticket` waits (shown on its board row; auto-continue reads it)."""
    if not ticket:
        return
    d = load(workdir)
    d[ticket] = {"kind": wait.get("kind") or "rule", "reason": str(wait.get("reason") or "")[:600], "tool": wait.get("tool") or "",
                 "auto": bool(wait.get("auto", (wait.get("kind") or "") in AUTO)), "at": time.time(),
                 "tries": int((d.get(ticket) or {}).get("tries") or 0) + 1}
    _save(workdir, d)


def clear(workdir: Path, ticket: str) -> None:
    d = load(workdir)
    if d.pop(ticket, None) is not None:
        _save(workdir, d)


def get(workdir: Path, ticket: str) -> dict | None:
    return load(workdir).get(ticket)


def cleared(workdir: Path, ticket: str, h: dict) -> bool:
    """Is what `ticket` waited for gone? Only AUTO kinds can clear by themselves."""
    kind, tool = h.get("kind"), h.get("tool") or ""
    w = Path(workdir)
    try:
        if kind == "pool":
            from . import pool
            return pool.settings(w)["mode"] != "reused" or pool.can_take(w, ticket)[0]
        from . import cliagents as ca
        if tool and kind == "tool_off" and "is routed to" in str(h.get("reason") or "") and not _routed(w, tool):
            return True          # v0.80.17: a role was routed to a tool while CLI agents are off, and you took the role off
                                 # it — the other way out its message offers (a ticket started on a tool is not this case)
        if kind == "limit":
            return not tool or not ca.limited(w, tool)
        if kind == "tool_off":
            s = ca.settings(w)
            return bool(s["enabled"]) and (not tool or tool not in s["off"])
        if kind == "trust":
            return not tool or ca.trusted(w, tool)
    except Exception as e:
        print(f"[holds] check for {ticket} skipped: {e}")
    return False


def _routed(workdir: Path, tool: str) -> bool:
    """Does any stage role still run on `tool` (whether or not CLI agents are on)? Unknown → True (keep waiting)."""
    try:
        from . import cliagents as ca
        return any((ca.for_role(workdir, r) or {}).get("tool") == tool or (ca.for_role(workdir, r) or {}).get("instead_of") == tool
                   for r in ROLES)
    except Exception:
        return True


def due(workdir: Path, ticket: str, now: float | None = None) -> tuple[bool, str]:
    """(may auto-continue start it now?, the reason it still waits). A ticket with no hold is due."""
    h = get(workdir, ticket)
    if not h:
        return True, ""
    if not h.get("auto"):
        return True, ""          # the board row (blocked) decides; once you unblock it, it may start
    now = time.time() if now is None else now
    # each failed try doubles the gap (1 min … 30 min): a hold that keeps coming back can't spin up a run every pass
    gap = min(RETRY_GAP_S * 2 ** max(0, int(h.get("tries") or 1) - 1), 1800)
    if now - float(h.get("at") or 0) < gap:
        return False, "waits: " + h.get("reason", "")
    if cleared(workdir, ticket, h):
        return True, ""
    return False, "waits: " + h.get("reason", "")


def preflight(workdir: Path, ticket: str, model: str = "") -> dict | None:
    """Checked before a run exists (no task, no board flip, no planner, nothing sealed, no "started" sent to Jira /
    Notion): is there a folder for it, and is every agent tool its roles are routed to available? None, or
    {kind, reason, tool, auto}."""
    w = Path(workdir)
    if not ticket:
        return None
    try:
        from . import pool
        if pool.settings(w)["mode"] == "reused":
            fresh = False
            try:
                from .backlog import load_backlog
                t = load_backlog(w / "BACKLOG.md").get(ticket)
                fresh = bool(t is not None and pool.wants_fresh(getattr(t, "detail", "") or ""))
            except Exception:
                pass
            if not fresh and not pool.own_fresh(w, ticket):   # v0.80.69 its own earlier worktree: no pool slot needed
                ok, why = pool.can_take(w, ticket)
                if not ok:
                    return {"kind": "pool", "reason": why, "tool": "", "auto": True}
    except Exception as e:
        print(f"[holds] pool preflight skipped: {e}")
    try:
        from . import cliagents as ca
        s = ca.settings(w)
        pm = ca.parse_model(model) if str(model or "").startswith("cli:") else None
        seen = set()
        for role in ROLES:
            if pm:
                tool, lim = pm[0], bool(ca.limited(w, pm[0]))
                if tool in s["off"]:
                    return {"kind": "tool_off", "tool": tool, "auto": True,
                            "reason": f"this ticket is set to run on {ca.PROFILES[tool]['label']}, which is turned off — it waits until you turn it on"}
            else:
                if not s["enabled"]:
                    break
                c = ca.for_role(w, role)
                if not c:
                    continue
                tool, lim = c["tool"], bool(c.get("limited"))
            if (role, tool) in seen:
                continue
            seen.add((role, tool))
            if lim:
                why = (ca.limited(w, tool) or {}).get("why", "")
                return {"kind": "limit", "tool": tool, "auto": True,
                        "reason": f"{role} runs on {ca.PROFILES[tool]['label']}, which is at its plan limit"
                                  f"{' (' + why[:100] + ')' if why else ''} — the ticket waits and starts after the reset"}
            rule = ca.stage_refusal(w, ticket, role, tool)
            if rule:
                return {"kind": "rule", "tool": tool, "auto": False, "reason": rule}
    except Exception as e:
        print(f"[holds] tool preflight skipped: {e}")
    return None
