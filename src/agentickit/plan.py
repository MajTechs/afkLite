"""v0.17 plan limits — the Claude plan's own usage windows (what `claude /usage` shows).

Claude Code logs in with OAuth and keeps the token in `~/.claude/.credentials.json`
(macOS: the login keychain, item "Claude Code-credentials"). The same token reads the
usage endpoint Claude Code's `/usage` screen uses: utilisation % and reset time for the
5-hour window, the 7-day window and any model-scoped 7-day window (Opus / Sonnet / …).

Best-effort by design: the endpoint is undocumented. If the credentials are missing (API
key login), the token is expired, or the call fails, `/api/plan` says `available: false`
and the dashboard hides the panel — nothing else depends on it. The token never leaves the
machine except to api.anthropic.com, which is where it is for.

v0.74.3: every 2 min, ONE check per PC (the daemons share `~/.agentickit/plan_cache.json`, so a restart shows the last
numbers at once), and a 429 backs off (Retry-After, else 5 → 10 → 20 min) instead of retrying every poll. Free: a plain
HTTPS read of the usage numbers, no model call, no tokens. The panel shows old numbers with their age rather than hiding.
The daemon polls off the event loop, keeps a short history for the forecast,
and (when `plan.auto_pause` is on) pauses the queue at `plan.pause_pct` so a run is not
killed mid-stage by the wall; it resumes when the window resets.
"""
from __future__ import annotations
from .fsutil import replace as _fsreplace

import json
import os
import platform
import subprocess
import threading
import time
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
POLL_S = 600   # v0.76.6: 10 min (2 min, plus Claude Code's own checks, kept the usage endpoint rate-limiting this login)
MANUAL_GAP_S = 60   # check now: at most one manual try a minute
BACKOFF_S = (300, 600, 1200)
_HIST: deque[tuple[float, float]] = deque(maxlen=120)    # (t, worst-window pct) — 4 h at 2 min
_cache: dict[str, Any] = {"at": 0.0, "data": None, "error": "", "raw": None}
_lock = threading.Lock()


# ---------- the copy every daemon on this PC shares ----------
def _shared_path() -> Path:
    d = os.environ.get("AGENTICKIT_HOME")
    p = Path(d) if d else Path.home() / ".agentickit"
    p.mkdir(parents=True, exist_ok=True)
    return p / "plan_cache.json"


def _shared() -> dict:
    try:
        return json.loads(_shared_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_shared(st: dict) -> None:
    try:
        p = _shared_path()
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(st), encoding="utf-8")
        _fsreplace(tmp, p)
    except OSError:
        pass


def _retry_after(ex) -> float:
    try:
        v = (getattr(ex, "headers", None) or {}).get("Retry-After")
        return max(60.0, min(3600.0, float(v))) if v else 0.0
    except (TypeError, ValueError):
        return 0.0


# ---------- credentials ----------
def _config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))


def _read_credentials() -> dict | None:
    """The `claudeAiOauth` block, or None when Claude Code is not logged in with a plan."""
    p = _config_dir() / ".credentials.json"
    raw = None
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            raw = None
    if raw is None and platform.system() == "Darwin":
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                               capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                raw = json.loads(r.stdout.strip())
        except Exception:
            raw = None
    if not isinstance(raw, dict):
        return None
    o = raw.get("claudeAiOauth")
    return o if isinstance(o, dict) and o.get("accessToken") else None


# ---------- fetch + normalise ----------
def _fetch(token: str) -> dict:
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
        "Accept": "application/json", "User-Agent": "AgenticKit-plan/1"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def _sev(pct: float) -> str:
    return "red" if pct >= 85 else "amber" if pct >= 60 else "ok"


def normalise(raw: dict) -> dict:
    """One shape for the dashboard: windows (5h, 7d, per-model 7d), breakdown, extra usage."""
    windows: list[dict] = []
    seen = set()
    for lim in raw.get("limits") or []:
        kind = lim.get("kind") or ""
        pct = float(lim.get("percent") or 0)
        scope = lim.get("scope") or {}
        model = ((scope.get("model") or {}).get("display_name") or "").strip() if isinstance(scope, dict) else ""
        if kind == "session":
            key, label = "5h", "5 h"
        elif kind == "weekly_all":
            key, label = "7d", "7 d"
        elif kind == "weekly_scoped":
            key, label = f"7d:{model.lower() or 'model'}", f"{model or 'model'} 7 d"
        else:
            key, label = kind, kind.replace("_", " ")
        if key in seen:
            continue
        seen.add(key)
        windows.append({"key": key, "label": label, "pct": round(pct, 1), "resets_at": lim.get("resets_at"),
                        "sev": _sev(pct), "active": bool(lim.get("is_active")), "model": model or None})
    if not windows:    # older shape: five_hour / seven_day / seven_day_opus
        for key, label, src in (("5h", "5 h", "five_hour"), ("7d", "7 d", "seven_day"),
                                ("7d:opus", "Opus 7 d", "seven_day_opus"), ("7d:sonnet", "Sonnet 7 d", "seven_day_sonnet")):
            w = raw.get(src)
            if isinstance(w, dict) and w.get("utilization") is not None:
                pct = float(w["utilization"])
                windows.append({"key": key, "label": label, "pct": round(pct, 1), "resets_at": w.get("resets_at"),
                                "sev": _sev(pct), "active": False, "model": None})
    order = {"5h": 0, "7d": 1}
    windows.sort(key=lambda w: (order.get(w["key"], 2), w["label"]))
    worst = max(windows, key=lambda w: w["pct"]) if windows else None
    bd = raw.get("seven_day_breakdown") or {}
    breakdown = [{"key": r.get("key"), "label": r.get("display_name"), "pct": r.get("percent")}
                 for r in (bd.get("rows") or []) if r.get("percent")]
    eu = raw.get("extra_usage") or {}
    return {"windows": windows, "worst": worst, "breakdown": breakdown,
            "extra_usage": {"enabled": bool(eu.get("is_enabled")), "pct": eu.get("utilization")}}


# ---------- forecast ----------
def _forecast(windows: list[dict]) -> dict | None:
    """Linear fit over the last 15–120 min of the 5 h window: when it hits 100 % at the current
    pace, and whether that is before the reset. None until there are ≥ 3 samples 10 min apart."""
    w5 = next((w for w in windows if w["key"] == "5h"), None)
    if not w5 or len(_HIST) < 3:
        return None
    now = time.time()
    pts = [(t, p) for t, p in _HIST if now - t <= 7200]
    if len(pts) < 3 or pts[-1][0] - pts[0][0] < 600:
        return None
    n = len(pts); mx = sum(t for t, _ in pts) / n; my = sum(p for _, p in pts) / n
    den = sum((t - mx) ** 2 for t, _ in pts)
    slope = sum((t - mx) * (p - my) for t, p in pts) / den if den else 0.0   # pct per second
    per_hour = slope * 3600
    try:
        reset = datetime.fromisoformat(str(w5["resets_at"]).replace("Z", "+00:00")).timestamp()
    except Exception:
        reset = None
    eta = None
    if slope > 1e-6 and w5["pct"] < 100:
        eta = now + (100 - w5["pct"]) / slope
    return {"pct_per_hour": round(per_hour, 1),
            "eta_full": datetime.fromtimestamp(eta, timezone.utc).isoformat() if eta else None,
            "hits_before_reset": bool(eta and reset and eta < reset),
            "resets_at": w5.get("resets_at")}


# ---------- public ----------
def refresh(force: bool = False) -> dict:
    """Fetch once (blocking; call via to_thread). Always returns the current snapshot. `force` (v0.76.6 check now) tries
    even inside a rate-limit wait or right after another daemon's check, at most once a minute; a 429 keeps the wait."""
    fake = os.environ.get("AGENTICKIT_FAKE_PLAN")      # demo daemons only: "5h=72,7d=28,fable=43"
    if fake:
        vals = dict(kv.split("=") for kv in fake.split(",") if "=" in kv)
        t = time.time(); iso = lambda secs: datetime.fromtimestamp(t + secs, timezone.utc).isoformat()
        raw = {"limits": [{"kind": "session", "percent": float(vals.get("5h", 40)), "resets_at": iso(3600 * 2.2)},
                          {"kind": "weekly_all", "percent": float(vals.get("7d", 28)), "resets_at": iso(86400 * 4)},
                          {"kind": "weekly_scoped", "percent": float(vals.get("fable", 43)), "resets_at": iso(86400 * 4), "is_active": True,
                           "scope": {"model": {"display_name": "Fable"}}}],
               "seven_day_breakdown": {"rows": [{"key": "claude_code", "display_name": "Claude Code", "percent": 22},
                                                {"key": "cowork", "display_name": "Cowork", "percent": 78}]},
               "extra_usage": {"is_enabled": False}}
        data = normalise(raw); data["subscription"] = "max"; data["forecast"] = None
        with _lock:
            _HIST.append((time.time(), float(vals.get("5h", 40)))); data["forecast"] = _forecast(data["windows"])
            _cache.update(at=time.time(), data=data, error="", raw=raw)
        return snapshot()
    cred = _read_credentials()
    with _lock:
        if not cred:
            _cache.update(at=time.time(), data=None, error="no plan login (API key, or Claude Code not logged in)")
            return snapshot()
    sh = _shared()
    now = time.time()
    if sh.get("data") and _cache["data"] is None:   # a fresh daemon starts from the last numbers on this PC
        with _lock:
            _cache.update(at=float(sh.get("at") or 0), data=sh["data"], error=sh.get("error", ""))
    if force and now - float(sh.get("manual_at") or 0) < MANUAL_GAP_S:
        force = False
    if force:
        _save_shared({**sh, "manual_at": now}); sh = {**sh, "manual_at": now}
    if not force and now < float(sh.get("backoff_until") or 0):    # rate-limited: wait it out, keep showing the last numbers
        with _lock:
            _cache["error"] = sh.get("error") or "rate-limited"
        return snapshot()
    if not force and sh.get("data") and now - float(sh.get("at") or 0) < POLL_S - 5:   # another daemon just checked
        with _lock:
            if float(sh["at"]) > _cache["at"]:
                _cache.update(at=float(sh["at"]), data=sh["data"], error="")
                _hist_add(sh["data"])
        return snapshot()
    try:
        raw = _fetch(cred["accessToken"])
        data = normalise(raw)
        data["subscription"] = cred.get("subscriptionType")
        data["tier"] = cred.get("rateLimitTier")
        with _lock:
            _hist_add(data)
            data["forecast"] = _forecast(data["windows"])
            _cache.update(at=time.time(), data=data, error="", raw=raw)
        _save_shared({"at": time.time(), "data": data, "error": "", "fails": 0, "backoff_until": 0, "manual_at": sh.get("manual_at", 0)})
    except Exception as ex:   # 401 after token expiry, offline, shape change — stay quiet, keep the last good data
        err = f"{type(ex).__name__}: {ex}"[:160]
        st = {**sh, "error": err}
        if getattr(ex, "code", None) == 429:
            fails = int(sh.get("fails") or 0)
            wait = _retry_after(ex) or BACKOFF_S[min(fails, len(BACKOFF_S) - 1)]
            st.update(fails=fails + 1, backoff_until=time.time() + wait, error=f"rate-limited — next check in {round(wait / 60)} min")
        _save_shared(st)
        with _lock:
            _cache["error"] = st["error"]
            if _cache["data"] is None:
                _cache["at"] = time.time()
    return snapshot()


# ---------- v0.78.2 numbers from Claude Code's own stream ----------
# Every `claude -p --output-format stream-json` run prints `rate_limit_event` lines: the plan windows' utilization (0–1)
# and reset times, straight from the API responses. They keep the card current while the usage endpoint rate-limits
# this login (it did for two days on one PC). Field shapes vary across versions, so both are read.
_RL_KEYS = {"five_hour": ("5h", "5 h"), "seven_day": ("7d", "7 d"), "seven_day_opus": ("7d:opus", "Opus 7 d"),
            "seven_day_sonnet": ("7d:sonnet", "Sonnet 7 d")}


def _iso(v) -> str | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v) if v else None
    if f > 1e12:   # milliseconds
        f /= 1000
    return datetime.fromtimestamp(f, timezone.utc).isoformat()


def _rl_windows(info: dict) -> list[tuple[str, float, str | None]]:
    """[(rateLimitType, pct 0–100, resets iso)] from one rate_limit_info."""
    out = []
    uw = info.get("unifiedWindows") or info.get("unified_windows")
    items = []
    if isinstance(uw, dict):
        items = [dict(v, rateLimitType=v.get("rateLimitType") or k) for k, v in uw.items() if isinstance(v, dict)]
    elif isinstance(uw, list):
        items = [v for v in uw if isinstance(v, dict)]
    items.append(info)
    for w in items:
        kind = str(w.get("rateLimitType") or w.get("rate_limit_type") or w.get("type") or w.get("window") or "")
        u = w.get("utilization")
        if kind not in _RL_KEYS or u is None:
            continue
        try:
            u = float(u)
        except (TypeError, ValueError):
            continue
        out.append((kind, round(u * 100 if u <= 1.0 else u, 1), _iso(w.get("resetsAt") or w.get("resets_at"))))
    return out


def observe(evt: dict) -> bool:
    """Merge one `rate_limit_event` into the shown numbers. True when something changed."""
    info = evt.get("rate_limit_info") if isinstance(evt, dict) else None
    if not isinstance(info, dict):
        return False
    _sample(evt)
    got = _rl_windows(info)
    if not got:
        return False
    with _lock:
        d = dict(_cache["data"] or {"windows": [], "breakdown": [], "extra_usage": {"enabled": False, "pct": None}})
        # v0.80.69 each window remembers when IT was read: a run's event updates one window, and the others must not
        # look freshly read (a weekly window read before its reset would keep its old number)
        ws = {w["key"]: {**w, "at": w.get("at") or _cache["at"]} for w in d.get("windows") or []}
        for kind, pct, reset in got:
            key, label = _RL_KEYS[kind]
            w = ws.get(key) or {"key": key, "label": label, "active": False, "model": None}
            w.update(pct=pct, sev=_sev(pct), resets_at=reset or w.get("resets_at"), at=time.time())
            ws[key] = w
        order = {"5h": 0, "7d": 1}
        d["windows"] = sorted(ws.values(), key=lambda w: (order.get(w["key"], 2), w["label"]))
        d["worst"] = max(d["windows"], key=lambda w: w["pct"])
        d["source"] = "claude-stream"
        _hist_add(d)
        d["forecast"] = _forecast(d["windows"])
        _cache.update(at=time.time(), data=d, error="")
    sh = _shared()
    _save_shared({**sh, "at": time.time(), "data": d, "error": "", "fails": sh.get("fails", 0)})
    return True


_SAMPLED = {"done": False}


def _sample(evt: dict) -> None:
    """Keep the first event seen (no tokens in it) so a shape change can be read later."""
    if _SAMPLED["done"]:
        return
    _SAMPLED["done"] = True
    try:
        (_shared_path().parent / "rate_limit_sample.json").write_text(json.dumps(evt, indent=1)[:20000], encoding="utf-8")
    except OSError:
        pass


def _hist_add(data: dict) -> None:
    if data and data.get("worst"):
        pct = float(next((w["pct"] for w in data["windows"] if w["key"] == "5h"), data["worst"]["pct"]))
        if not _HIST or time.time() - _HIST[-1][0] > 30:
            _HIST.append((time.time(), pct))


def snapshot() -> dict:
    d = _cache["data"]
    out = {"available": d is not None, "fetched_at": _cache["at"], "age_s": round(time.time() - _cache["at"]) if _cache["at"] else None,
           "error": _cache["error"], **(d or {})}
    out["stale"] = bool(d is not None and _cache["at"] and time.time() - _cache["at"] > POLL_S * 1.5)
    if d and d.get("windows"):   # v0.80.69 a reading taken before a window's reset says nothing about the new window
        out["windows"], changed = settle(d["windows"], _cache["at"])
        if changed:
            out["worst"] = max(out["windows"], key=lambda w: w["pct"])
    sh = _shared()   # v0.76.6: when the next automatic check is, and whether check now can run yet
    out["next_check_s"] = max(0, round(float(sh.get("backoff_until") or 0) - time.time()))
    out["manual_in_s"] = max(0, round(float(sh.get("manual_at") or 0) + MANUAL_GAP_S - time.time()))
    return out


def start_threshold(window: dict, cfg: dict) -> float:
    """The % at which a window pauses the queue: `plan.pause_pct` for every window. (v0.80.70 paused the whole queue
    `session_margin_pct` early in the 5-hour window; since v0.80.73 that margin is per ticket — quota.session_hold —
    so small tickets still start and the margin follows what this project's tickets use.)"""
    return float(cfg.get("pause_pct") or 95)


def settle(windows: list, read_at: float, now: float | None = None) -> tuple[list, bool]:
    """v0.80.69 seen live: the usage endpoint was rate-limited for 2.7 days, the weekly window reset, and the queue
    resumed and re-paused every 10 minutes on the old 97 %. A window whose reset time has passed since it was read
    counts as 0 % (marked `expired`) until a fresh reading arrives. Returns (copies, anything changed)."""
    now = now or time.time()
    out, changed = [], False
    for w in windows or []:
        w = dict(w)
        try:
            reset = datetime.fromisoformat(str(w.get("resets_at")).replace("Z", "+00:00")).timestamp()
        except Exception:
            reset = 0
        if reset and reset < now and float(w.get("at") or read_at or 0) < reset and float(w.get("pct") or 0) > 0:
            w.update(pct=0.0, sev="ok", expired=True, resets_at=None)
            changed = True
        out.append(w)
    return out, changed


def past(iso: str | None) -> bool:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() < time.time()
    except Exception:
        return False


def parse_reset_iso(text: str) -> str | None:
    """A reset time as the runner recorded it ("8:50pm", "2026-10-19T16:50:00+00:00", "16:50") → ISO today/tomorrow
    in local time, or None when it cannot be read. Used to expire a stale usage-limit hold."""
    import re
    t = (text or "").strip()
    if not t:
        return None
    try:
        return datetime.fromisoformat(t.replace("Z", "+00:00")).isoformat()
    except Exception:
        pass
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", t, re.I)
    if not m:
        return None
    h = int(m.group(1)); mi = int(m.group(2) or 0); ap = (m.group(3) or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    now = datetime.now().astimezone()
    cand = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
    if cand < now - __import__("datetime").timedelta(hours=12):
        cand += __import__("datetime").timedelta(days=1)
    return cand.isoformat()


def routed_families(table: dict) -> set[str]:
    """v0.27: model families the routing table actually sends work to (@heavy = heavy_pool).
    The heavy switch target is left out: it is only used when its own window has room."""
    from .brainlive import _family
    heavy = str(table.get("heavy_pool") or "opus")
    used: set[str] = set()
    for tiers in [*(table.get("roles") or {}).values(), table.get("manager") or {}]:
        for v in (tiers or {}).values() if isinstance(tiers, dict) else []:
            v = v.get("model") if isinstance(v, dict) else v
            if v:
                used.add(_family(heavy if v == "@heavy" else str(v)))
    return used


def binds(window: dict, used: set[str] | None) -> bool:
    """A shared window (no model) always binds; a model-scoped one only when that model is routed to."""
    if used is None or not window.get("model"):
        return True
    from .brainlive import _family
    return _family(str(window["model"])) in used


# ---------------- v0.80.13: which plan-window alerts were already raised (kept over a daemon restart) ----------------
ALERTED_PATH = ".agentickit/plan-alerted.json"


def load_alerted(workdir) -> dict:
    """{window key: level} for windows that have not reset since the alert. Before, this lived in memory only, so
    every restart raised the same window's alert again."""
    import json as _json
    from pathlib import Path as _P
    try:
        d = _json.loads((_P(workdir) / ALERTED_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        if isinstance(v, dict) and v.get("level") and not past(v.get("resets_at")):
            out[str(k)] = str(v["level"])
    return out


def save_alerted(workdir, alerted: dict, windows: list) -> None:
    import json as _json
    from pathlib import Path as _P
    rs = {w.get("key"): w.get("resets_at") for w in (windows or [])}
    try:
        p = _P(workdir) / ALERTED_PATH
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_json.dumps({k: {"level": v, "resets_at": rs.get(k)} for k, v in alerted.items()}), encoding="utf-8")
    except OSError:
        pass
