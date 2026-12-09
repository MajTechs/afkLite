"""v0.24 fail-safe: fall back to your own endpoint when Claude can't serve, and switch back on its own.

Triggers (each can be turned off in `fallback.triggers`):
  limit        a run stopped on a usage limit (5 h / 7 d) — instead of pausing until the reset
  near_limit   a plan window crossed `near_limit_pct` (default 90 %) — before runs hit the wall
  errors       `errors` consecutive runs died on API / network errors (overloaded, 5xx, resets)

While active, NEW runs (and stage runs) get the fallback endpoint's env instead of the primary's: all
roles move (the alias map points sonnet / opus / haiku at your models). A run already in flight is not
touched. Switching back:
  limit / near_limit  when the plan window that triggered it resets or drops 10 points below the threshold
  errors              after `back_after_min` (default 30); a new error on the primary re-activates it

State lives in `.agentickit/failsafe.json`; every switch is a `failsafe.switched` event (and a toast).
The fallback endpoint is configured like the primary one (base URL, token in secrets.env, alias map,
custom model prices); `test endpoint` works on it too.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

STATE = ".agentickit/failsafe.json"
DEFAULTS = {"enabled": False, "provider": "litellm", "base_url": "", "auth_token_env": "AGENTICKIT_FALLBACK_TOKEN",
            "map": {"opus": "", "sonnet": "", "haiku": "", "fable": ""},
            "triggers": {"limit": True, "near_limit": True, "errors": True},
            "near_limit_pct": 90, "errors": 2, "back_after_min": 30}
_lock = threading.RLock()


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(workdir).get("fallback") or {}
    except Exception:
        c = {}
    out = {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}
    out["map"] = {**DEFAULTS["map"], **(c.get("map") if isinstance(c.get("map"), dict) else {})}
    out["triggers"] = {**DEFAULTS["triggers"], **(c.get("triggers") if isinstance(c.get("triggers"), dict) else {})}
    return out


def usable(cfg: dict) -> bool:
    return bool(cfg.get("enabled") and cfg.get("base_url"))


def takes_over(workdir: Path, pause_pct: float) -> bool:
    """v0.80.21 one owner for the plan limit: does the fail-safe move runs to the fallback before the plan pause would
    stop the queue? Only then may the pause stand aside. (A fallback with its near-limit trigger off, or a threshold above
    the pause's, used to leave a gap where neither acted and runs ran into the wall.)"""
    cfg = settings(workdir)
    if not usable(cfg):
        return False
    if state(workdir).get("active"):
        return True
    return bool(cfg["triggers"].get("near_limit")) and float(cfg["near_limit_pct"]) <= float(pause_pct)


def state(workdir: Path) -> dict:
    try:
        return json.loads((Path(workdir) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"active": False, "reason": "", "since": 0, "until": 0, "errors": 0}


def _save(workdir: Path, st: dict) -> None:
    p = Path(workdir) / STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=1), encoding="utf-8")


def _emit(log, data: dict, workdir: Path | None = None) -> None:
    if workdir is not None:
        try:
            from . import ext as _ext
            _ext.call("audit.record", workdir, "failsafe", data)
        except Exception:
            pass
    if log is None:
        return
    try:
        from .models import Event, EventType
        log.append(Event(task_id="failsafe", type=EventType.failsafe_switched, data=data))
    except Exception:
        pass


def activate(workdir: Path, reason: str, detail: str = "", until: float = 0.0, log=None) -> bool:
    """Switch new runs to the fallback endpoint. Returns True when this call changed the state."""
    cfg = settings(workdir)
    if not usable(cfg) or not cfg["triggers"].get(reason.split(":")[0], True):
        return False
    with _lock:
        st = state(workdir)
        if st.get("active"):
            if until and until > float(st.get("until") or 0):
                st["until"] = until; _save(workdir, st)
            return False
        st.update({"active": True, "reason": reason, "detail": detail[:300], "since": time.time(), "until": until})
        _save(workdir, st)
    _emit(log, {"to": "fallback", "reason": reason, "detail": detail[:300], "base_url": cfg["base_url"],
                "until": datetime.fromtimestamp(until, timezone.utc).isoformat() if until else ""}, workdir)
    return True


def deactivate(workdir: Path, why: str, log=None) -> bool:
    with _lock:
        st = state(workdir)
        if not st.get("active"):
            return False
        prev = st.get("reason", "")
        st.update({"active": False, "reason": "", "detail": "", "until": 0, "errors": 0, "back_at": time.time()})
        _save(workdir, st)
    _emit(log, {"to": "primary", "reason": why, "was": prev}, workdir)
    return True


def note_error(workdir: Path, detail: str, log=None) -> bool:
    """An API / network error on a run. Activates after `errors` consecutive ones."""
    cfg = settings(workdir)
    with _lock:
        st = state(workdir)
        if st.get("active"):
            return False
        st["errors"] = int(st.get("errors") or 0) + 1
        _save(workdir, st)
        n = st["errors"]
    if n >= int(cfg["errors"]):
        return activate(workdir, "errors", f"{n} consecutive API/network errors: {detail}",
                        time.time() + 60 * float(cfg["back_after_min"]), log)
    return False


def note_ok(workdir: Path) -> None:
    with _lock:
        st = state(workdir)
        if not st.get("active") and st.get("errors"):
            st["errors"] = 0
            _save(workdir, st)


def tick(workdir: Path, plan_windows: list[dict] | None, log=None) -> None:
    """Called by the daemon's plan loop (every minute): near-limit activation and every switch-back."""
    cfg = settings(workdir)
    st = state(workdir)
    now = time.time()
    pcts = [float(w.get("pct") or 0) for w in (plan_windows or []) if isinstance(w, dict)]
    top = max(pcts) if pcts else None
    if st.get("active"):
        r = str(st.get("reason") or "")
        if r == "errors" and now >= float(st.get("until") or 0):
            deactivate(workdir, f"{cfg['back_after_min']} min since the errors — trying Claude again", log)
        elif r in ("limit", "near_limit"):
            reset_passed = bool(st.get("until")) and now >= float(st["until"])
            if reset_passed or (top is not None and top < float(cfg["near_limit_pct"]) - 10):
                deactivate(workdir, "plan window reset" if reset_passed else f"plan usage back to {top:.0f}%", log)
        return
    if top is not None and top >= float(cfg["near_limit_pct"]) and cfg["triggers"].get("near_limit"):
        activate(workdir, "near_limit", f"plan window at {top:.0f}% (threshold {cfg['near_limit_pct']}%)", 0.0, log)


def fallback_env(workdir: Path) -> dict:
    """The env that points Claude Code at the fallback endpoint (same shape as config_file.endpoint_env)."""
    from .config_file import load_secrets, custom_window, models_endpoint, context_settings
    cfg = settings(workdir)
    env = {"ANTHROPIC_BASE_URL": cfg["base_url"]}
    tok = load_secrets(workdir).get(cfg["auth_token_env"])
    if tok:
        env["ANTHROPIC_AUTH_TOKEN"] = tok
    for alias, model in cfg["map"].items():
        if model:
            env[f"ANTHROPIC_DEFAULT_{alias.upper()}_MODEL"] = str(model)
    env["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"] = "1"
    env["CLAUDE_CODE_ATTRIBUTION_HEADER"] = "0"
    w = custom_window(models_endpoint(workdir), cfg["map"].get("sonnet") or "")
    if w > 0 and not (context_settings(workdir)["window_tokens"] > 0):
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(w)
    return env


def run_env(workdir: Path) -> tuple[dict, str]:
    """(env, which) for a new run: the fallback endpoint while the fail-safe is active, else the primary."""
    from .config_file import endpoint_env
    if state(workdir).get("active") and usable(settings(workdir)):
        return fallback_env(workdir), "fallback"
    return endpoint_env(workdir), "primary"


def strip_primary(env: dict, endpoint: dict) -> None:
    """When the fallback env replaces the primary, drop primary-only variables the parent process may carry."""
    for k in ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
              "ANTHROPIC_DEFAULT_FABLE_MODEL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"):
        if k not in endpoint:
            env.pop(k, None)
