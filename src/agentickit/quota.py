"""v0.52 quota scheduler: auto-continue spends the plan in the order that keeps you working.

Reads the plan windows the daemon already polls (plan.py, no extra calls, no model). Before auto-continue starts a
ticket:
  - reserve:   the weekly window is at or past (100 − plan.reserve_pct) % → nothing new starts; that share is yours
  - big last:  any window this project's models use is at or past plan.full_tier_pct % → `tier: full` tickets wait
               for the reset; light and standard tickets still go first
`plan.schedule`: warn (default — auto-continue starts the ticket anyway and says once what it would have held) |
on (holds) | off. The existing pause at plan.pause_pct is unchanged.
"""
from __future__ import annotations

from pathlib import Path

MODES = ("warn", "on", "off")
DEFAULTS = {"schedule": "warn", "reserve_pct": 20, "full_tier_pct": 80}


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = (load_config(workdir) or {}).get("plan") or {}
    except Exception:
        c = {}
    out = dict(DEFAULTS)
    for k in DEFAULTS:
        if c.get(k) is not None:
            out[k] = c[k]
    if isinstance(out["schedule"], bool):   # YAML reads a bare on/off as a bool
        out["schedule"] = "on" if out["schedule"] else "off"
    if out["schedule"] not in MODES:
        out["schedule"] = "warn"
    for k in ("reserve_pct", "full_tier_pct"):
        try:
            out[k] = max(0.0, min(100.0, float(out[k])))
        except (TypeError, ValueError):
            out[k] = float(DEFAULTS[k])
    return out


def _when(w: dict) -> str:
    r = str(w.get("resets_at") or "")
    return f" (resets {r[:16].replace('T', ' ')})" if r else ""


def decide(windows: list[dict], tier: str, cfg: dict, used: set | None = None) -> str:
    """Why this ticket should wait ('' = start it)."""
    if cfg.get("schedule") == "off" or not windows:
        return ""
    from .plan import binds
    rel = [w for w in windows if binds(w, used)]
    res = float(cfg.get("reserve_pct") or 0)
    if res > 0:
        wk = [w for w in rel if str(w.get("key", "")).startswith("7d")]
        top = max(wk, key=lambda w: float(w.get("pct") or 0)) if wk else None
        if top and float(top.get("pct") or 0) >= 100 - res:
            return f"{top.get('label')} plan window at {top.get('pct')}% — keeping the last {res:g}% for you{_when(top)}"
    big = float(cfg.get("full_tier_pct") or 0)
    if big > 0 and (tier or "").lower() == "full" and rel:
        top = max(rel, key=lambda w: float(w.get("pct") or 0))
        if float(top.get("pct") or 0) >= big:
            return f"{top.get('label')} plan window at {top.get('pct')}% — a full-tier ticket waits for the reset{_when(top)}; lighter tickets go first"
    return ""


# ---------------- v0.80.73 does a ticket still fit in the 5-hour window? ----------------
NEED_FILE = ".agentickit/plan_need.json"


def _need_load(workdir: Path) -> list:
    import json
    try:
        d = json.loads((Path(workdir) / NEED_FILE).read_text(encoding="utf-8"))
        return [float(x) for x in d][-60:] if isinstance(d, list) else []
    except Exception:
        return []


def window_mark() -> dict:
    """The 5-hour window as a run starts: {pct, resets_at} ({} when not known)."""
    try:
        from . import plan as _plan
        w = next((x for x in (_plan.snapshot().get("windows") or []) if x.get("key") == "5h"), None)
        return {"pct": float(w.get("pct") or 0), "resets_at": w.get("resets_at")} if w else {}
    except Exception:
        return {}


def note_run(workdir: Path, start: dict) -> float | None:
    """A ticket's run ended: how much of the 5-hour window it used (same window only). Remembered for `need`."""
    import json
    end = window_mark()
    if not start or not end or not start.get("resets_at") or start.get("resets_at") != end.get("resets_at"):
        return None
    used = round(float(end["pct"]) - float(start["pct"]), 1)
    if used <= 0:
        return None
    d = (_need_load(workdir) + [used])[-60:]
    try:
        p = Path(workdir) / NEED_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass
    return used


def need(workdir: Path, fallback: float = 8.0) -> tuple[float, int]:
    """(% of the 5-hour window a ticket of this project needs, how many runs that is from): the 75th percentile of the
    last runs, between 3 and 25; the fallback until there are 5."""
    d = sorted(_need_load(workdir))
    if len(d) < 5:
        return float(fallback), len(d)
    return max(3.0, min(25.0, d[min(len(d) - 1, int(len(d) * 0.75))])), len(d)


def fits(windows: list[dict], small: bool, pause_pct: float, margin: float, used: set | None = None) -> str:
    """Why this ticket should not start now ('' = start). The 5-hour window: a ticket that isn't small waits once the
    window is within `margin` of the pause — started at 94 % it was cut off by the limit mid-run. Small and docs
    tickets still start (they use little), and so does everything when the margin is 0."""
    if small or margin <= 0:
        return ""
    from .plan import binds
    w = next((x for x in windows or [] if x.get("key") == "5h" and binds(x, used)), None)
    if not w or float(w.get("pct") or 0) < float(pause_pct) - margin:
        return ""
    return (f"5-hour plan window at {w.get('pct')}% — a ticket here needs about {margin:g}% and may not finish before the "
            f"limit{_when(w)}; small and docs tickets still start")


def session_hold(workdir: Path, small: bool) -> str:
    """v0.80.73 the reason auto-continue holds this ticket for the 5-hour window ('' = start it)."""
    try:
        from .config_file import load_config, plan_applies
        if not plan_applies(workdir)[0]:
            return ""
        c = (load_config(workdir) or {}).get("plan") or {}
        try:
            base = max(0.0, float(c.get("session_margin_pct", 8) or 0))
        except (TypeError, ValueError):
            base = 8.0
        if base <= 0:
            return ""
        from . import plan as _plan
        snap = _plan.snapshot()
        if not snap.get("available"):
            return ""
        try:
            from .model_routing import load_table
            used = _plan.routed_families(load_table(workdir))
        except Exception:
            used = None
        margin, _n = need(workdir, base)
        return fits(snap.get("windows") or [], small, float(c.get("pause_pct") or 95), margin, used)
    except Exception:
        return ""


def hold(workdir: Path, tier: str) -> tuple[str, str]:
    """(mode, reason) for auto-continue. reason '' = nothing to hold."""
    cfg = settings(workdir)
    if cfg["schedule"] == "off":
        return "off", ""
    try:   # v0.80.43 a gateway / every-role-on-a-tool project isn't limited by the Claude plan
        from .config_file import plan_applies
        if not plan_applies(workdir)[0]:
            return "off", ""
    except Exception:
        pass
    try:
        from . import plan as _plan
        snap = _plan.snapshot()
        if not snap.get("available"):
            return cfg["schedule"], ""
        try:
            from .model_routing import load_table
            used = _plan.routed_families(load_table(workdir))
        except Exception:
            used = None
        return cfg["schedule"], decide(snap.get("windows") or [], tier, cfg, used)
    except Exception:
        return cfg["schedule"], ""
