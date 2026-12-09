"""v0.80.54 a model the endpoint turns down mid-run (a gateway that rejects an id it lists: "unrecognized_model").

Not the agent's failure and not a reason to hand the ticket off: the stage waits and tries again in the same session
(`models.limit_backoff_min`, 10 min on a gateway), up to `models.model_retry_tries` times. When you set a fallback for
that model (`models.fallback: {<alias or model id>: <model id>}`, off by default), the retry uses the fallback at once,
and so does every run for the next `models.fallback_minutes` (60) — recorded in `.agentickit/model_swaps.json`.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

_SWAPS = ".agentickit/model_swaps.json"
MODEL_KEYS = ("ANTHROPIC_MODEL", "ANTHROPIC_SMALL_FAST_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
              "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL")
CONTINUE = ("The model endpoint dropped your last request (it rejected the model for a moment). Nothing about the ticket "
            "changed. Continue from where you stopped — check `git status` and your last steps — and finish as before.")


def settings(workdir: Path) -> dict:
    from .config_file import load_config, models_endpoint, is_gateway
    m = load_config(Path(workdir)).get("models") or {}
    gw = is_gateway(models_endpoint(Path(workdir)))
    fb = m.get("fallback") if isinstance(m.get("fallback"), dict) else {}

    def _num(v, d, lo, hi):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return d
    wait = _num(m.get("limit_backoff_min") or (10 if gw else 30), 10.0, 0.0, 600.0)
    return {"fallback": {str(k).strip(): str(v).strip() for k, v in fb.items() if str(k).strip() and str(v or "").strip()},
            "tries": int(_num(m.get("model_retry_tries", 3), 3, 0, 10)),
            "wait_min": wait, "fallback_minutes": _num(m.get("fallback_minutes", 60), 60.0, 1.0, 24 * 60)}


def fallback_for(workdir: Path, failed: str, cfg: dict | None = None) -> str:
    """The fallback you set for this model id (by id, or by the alias that maps to it); '' when none."""
    cfg = cfg or settings(workdir)
    fb = cfg["fallback"]
    if not failed or not fb:
        return ""
    if failed in fb:
        return fb[failed] if fb[failed] != failed else ""
    try:
        from .config_file import models_endpoint
        for alias, mid in models_endpoint(Path(workdir))["map"].items():
            if mid and mid == failed and alias in fb:
                return fb[alias] if fb[alias] != failed else ""
    except Exception:
        pass
    return fb.get(failed.lower(), "")


def _load(workdir: Path) -> dict:
    try:
        d = json.loads((Path(workdir) / _SWAPS).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def active(workdir: Path, now: float | None = None) -> dict:
    """{failed id: fallback id} for the swaps still in force."""
    now = time.time() if now is None else now
    return {k: str(v.get("to")) for k, v in _load(workdir).items()
            if isinstance(v, dict) and v.get("to") and float(v.get("until") or 0) > now}


def swap(workdir: Path, failed: str, to: str, minutes: float, why: str = "") -> None:
    d = {k: v for k, v in _load(workdir).items() if isinstance(v, dict) and float(v.get("until") or 0) > time.time()}
    d[failed] = {"to": to, "until": time.time() + minutes * 60, "why": why[:200], "at": time.time()}
    try:
        from .fsutil import write_text_atomic
        write_text_atomic(Path(workdir) / _SWAPS, json.dumps(d, indent=1))
    except Exception:
        p = Path(workdir) / _SWAPS
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=1), encoding="utf-8")


def apply(env: dict, swaps: dict) -> dict:
    """The env with every model variable that names a swapped-out id pointed at its fallback."""
    if not swaps:
        return env
    out = dict(env)
    for k in MODEL_KEYS:
        if out.get(k) in swaps:
            out[k] = swaps[out[k]]
    return out


def model_arg(model: str, swaps: dict) -> str:
    return swaps.get(model, model) if model else model
