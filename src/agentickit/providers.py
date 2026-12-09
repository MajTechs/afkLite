"""v0.41 providers — a model provider per role, chosen by you in Settings → Providers (never automatic).

Every stage still runs in Claude Code; a provider only changes where Claude Code sends its requests
(ANTHROPIC_BASE_URL + token + the model id), the same mechanism the gateway / fail-safe settings use.

  max          your Claude plan / Anthropic endpoint (Settings → Models) — the default for every role
  ollama       a local Ollama server (Anthropic-compatible API, this PC)            no code leaves the PC
  lmstudio     a local LM Studio server (Anthropic-compatible API, this PC)         no code leaves the PC
  openrouter   OpenRouter (Anthropic-compatible) — any vendor's models, one key     paid per token, off the PC
  deepseek     DeepSeek's Anthropic-compatible API                                  paid per token, off the PC (China)
  openai       OpenAI, through LiteLLM running on this PC (asks before installing)   paid per token, off the PC
  gemini       Google Gemini, through LiteLLM on this PC                            paid per token, off the PC
  custom       any Anthropic-compatible URL

Config `.agentickit/providers.json` (no secrets: each key lives in secrets.env as AGENTICKIT_PROVIDER_<ID>_KEY):
  {"list": [{id, kind, model, label?, base_url?, daily_usd?, price_in?, price_out?, window?}],
   "roles": {role: provider id},                 # "" / missing = your main endpoint
   "on_limit": {"enabled": bool, "roles": {role | "*": provider id}},   # used while your Claude plan is at its limit
   "offpc_ok": [kind, …],                         # off-PC kinds you have acknowledged once
   "litellm": {"consented": bool, "port": 4000},
   "main": provider id}                           # v0.80.43 your main endpoint is this provider: Claude is never used

Per-role providers need the kit pipeline (each stage is its own session); a ticket whose roles are mixed is run
by the pipeline even when it would otherwise go to the manager (`native` forces it). In manager mode every stage
is a subagent of one session, so `roles.manager` decides the provider for the whole ticket.

While the plan is at its limit (a run stopped on it), `on_limit.roles` replace `roles`; when the window resets the
roles switch back and you get a notification. A provider's `daily_usd` cap stops new tickets that would use it
(a running stage finishes). Prices for the cost ledger come from `price_in` / `price_out` ($ per million tokens;
local models cost $0).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

CFG = ".agentickit/providers.json"
STATE = ".agentickit/providers-state.json"
KINDS = {
    "ollama": {"label": "Ollama (this PC)", "base": "http://127.0.0.1:11434", "token": "ollama", "local": True,
               "probe": "/api/tags"},
    "lmstudio": {"label": "LM Studio (this PC)", "base": "http://127.0.0.1:1234", "token": "lmstudio", "local": True,
                 "probe": "/v1/models"},
    "openrouter": {"label": "OpenRouter", "base": "https://openrouter.ai/api", "paid": True,
                   "offpc": "OpenRouter and the model's vendor"},
    "deepseek": {"label": "DeepSeek", "base": "https://api.deepseek.com/anthropic", "paid": True,
                 "offpc": "DeepSeek (servers in China)"},
    # v0.80.75 OpenAI / Gemini models BEHIND Claude Code need a translator (Claude Code only speaks Anthropic's format);
    # to run a role without Claude Code at all, CLI agents (Codex, Gemini CLI …) are the main way — the labels say so
    "openai": {"label": "OpenAI via LiteLLM (advanced — without Claude Code: Codex under CLI agents)", "litellm": "openai",
               "paid": True, "offpc": "OpenAI"},
    "gemini": {"label": "Gemini via LiteLLM (advanced — without Claude Code: Gemini CLI under CLI agents)", "litellm": "gemini",
               "paid": True, "offpc": "Google"},
    "custom": {"label": "Custom endpoint", "base": "", "paid": True},
}
ROLE_KEYS = ("manager", "planner", "architect", "coder", "test-writer", "reviewer", "qa", "security-auditor",
             "ux-reviewer", "researcher", "git-agent")
_STRIP = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
          "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
          "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_MODEL", "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_USE_BEDROCK",
          "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_MAX_CONTEXT_TOKENS")
_lock = threading.RLock()
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


# ---------------- config ----------------
def _empty() -> dict:
    return {"list": [], "roles": {}, "on_limit": {"enabled": False, "roles": {}}, "offpc_ok": [],
            "litellm": {"consented": False, "port": 4000}, "main": ""}


def load(workdir: Path) -> dict:
    try:
        c = json.loads((Path(workdir) / CFG).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    out = _empty()
    out["list"] = [p for p in (c.get("list") or []) if isinstance(p, dict) and p.get("id") and p.get("kind") in KINDS]
    out["roles"] = {k: str(v) for k, v in (c.get("roles") or {}).items() if v}
    ol = c.get("on_limit") or {}
    out["on_limit"] = {"enabled": bool(ol.get("enabled")), "roles": {k: str(v) for k, v in (ol.get("roles") or {}).items() if v}}
    out["offpc_ok"] = [k for k in (c.get("offpc_ok") or []) if k in KINDS]
    out["litellm"] = {**out["litellm"], **(c.get("litellm") if isinstance(c.get("litellm"), dict) else {})}
    out["main"] = str(c.get("main") or "")
    return out


def main_provider(workdir: Path, cfg: dict | None = None) -> dict | None:
    """v0.80.43 the provider that stands in for "your main endpoint", so Claude is never used: `main` when set, or —
    when every role is routed to a provider — the manager's (else the coder's). Seen live: every role ran a non-Claude model through
    an internal gateway, yet the kit's own side calls, any unmapped role and the plan card still went to Anthropic."""
    cfg = cfg or load(workdir)
    if not cfg["list"]:
        return None
    pid = cfg.get("main") or ""
    if not pid and all(cfg["roles"].get(r) for r in ROLE_KEYS):
        pid = cfg["roles"].get("manager") or cfg["roles"].get("coder") or ""
    return by_id(workdir, pid, cfg) if pid else None


def validate(cfg: dict) -> list[str]:
    errs, ids = [], set()
    for p in cfg.get("list") or []:
        pid = str(p.get("id") or "")
        if not _ID.match(pid):
            errs.append(f"provider id {pid!r}: lowercase letters, digits and dashes")
        if pid in ids:
            errs.append(f"provider id {pid!r} used twice")
        ids.add(pid)
        if p.get("kind") not in KINDS:
            errs.append(f"{pid}: unknown kind {p.get('kind')!r}")
        if not str(p.get("model") or "").strip():
            errs.append(f"{pid}: which model?")
        if p.get("kind") == "custom" and not str(p.get("base_url") or "").startswith(("http://", "https://")):
            errs.append(f"{pid}: a custom provider needs its URL")
        for k in ("daily_usd", "price_in", "price_out", "window"):
            if p.get(k) not in (None, ""):
                try:
                    if float(p[k]) < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    errs.append(f"{pid}: {k} must be a number ≥ 0")
    for sec, m in (("roles", cfg.get("roles") or {}), ("on_limit", (cfg.get("on_limit") or {}).get("roles") or {})):
        for role, pid in m.items():
            if pid and pid not in ids:
                errs.append(f"{sec}.{role}: no provider {pid!r}")
            if role not in ROLE_KEYS and not (sec == "on_limit" and role == "*"):
                errs.append(f"{sec}: unknown role {role!r}")
    need = {p["kind"] for p in cfg.get("list") or [] if KINDS.get(p.get("kind"), {}).get("offpc")
            and (p["id"] in (cfg.get("roles") or {}).values() or p["id"] in ((cfg.get("on_limit") or {}).get("roles") or {}).values())}
    missing = need - set(cfg.get("offpc_ok") or [])
    if missing:
        errs.append("acknowledge that code leaves this PC for: " + ", ".join(sorted(missing)))
    return errs


def save(workdir: Path, cfg: dict) -> list[str]:
    errs = validate(cfg)
    if errs:
        return errs
    p = Path(workdir) / CFG
    p.parent.mkdir(parents=True, exist_ok=True)
    keep = {k: cfg.get(k) for k in ("list", "roles", "on_limit", "offpc_ok", "litellm", "main")}
    p.write_text(json.dumps(keep, indent=1) + "\n", encoding="utf-8")
    try:
        if any(KINDS[x["kind"]].get("litellm") for x in keep["list"] or []):
            write_litellm_config(workdir)
    except Exception:
        pass
    return []


def key_env(pid: str) -> str:
    return "AGENTICKIT_PROVIDER_" + re.sub(r"[^A-Z0-9]", "_", pid.upper()) + "_KEY"


def _secret(workdir: Path, pid: str) -> str:
    from .config_file import load_secrets
    return load_secrets(workdir).get(key_env(pid), "")


def by_id(workdir: Path, pid: str, cfg: dict | None = None) -> dict | None:
    cfg = cfg or load(workdir)
    return next((p for p in cfg["list"] if p["id"] == pid), None)


def is_offpc(p: dict) -> bool:
    k = KINDS.get(p.get("kind"), {})
    if p.get("kind") == "custom":
        return not re.match(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?(/|$)", str(p.get("base_url") or ""))
    return bool(k.get("offpc"))


# ---------------- state: the plan at its limit ----------------
def state(workdir: Path) -> dict:
    try:
        return json.loads((Path(workdir) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"limited": False, "until": 0, "since": 0, "reason": ""}


def _save_state(workdir: Path, st: dict) -> None:
    p = Path(workdir) / STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=1), encoding="utf-8")


def _emit(log, text: str, data: dict) -> None:
    if log is None:
        return
    try:
        from .models import Event, EventType
        log.append(Event(task_id="providers", type=EventType.failsafe_switched, data={"scope": "providers", "text": text, **data}))
    except Exception:
        pass


def note_limit(workdir: Path, until: float, log=None, ticket: str = "") -> bool:
    """A run stopped on the plan's usage limit. With `on_limit` set up, switch those roles until `until`.
    Returns True when the limit roles are (now) in force — the caller re-queues the ticket instead of pausing."""
    cfg = load(workdir)
    if not (cfg["on_limit"]["enabled"] and cfg["on_limit"]["roles"]):
        return False
    with _lock:
        st = state(workdir)
        if st.get("limited"):   # already switched and still hit the limit: a role left on the plan — pause instead
            if until > float(st.get("until") or 0):
                st["until"] = until; _save_state(workdir, st)
            return False
        st.update({"limited": True, "until": until, "since": time.time(), "reason": f"usage limit on {ticket}" if ticket else "usage limit"})
        _save_state(workdir, st)
    names = ", ".join(f"{r} → {p}" for r, p in cfg["on_limit"]["roles"].items())
    _emit(log, f"Claude plan at its limit — switched {names} until "
               f"{datetime.fromtimestamp(until).strftime('%H:%M')}", {"to": "on_limit", "until": until})
    return True


def clear_limit(workdir: Path, why: str, log=None) -> bool:
    with _lock:
        st = state(workdir)
        if not st.get("limited"):
            return False
        st.update({"limited": False, "until": 0, "back_at": time.time(), "reason": ""})
        _save_state(workdir, st)
    _emit(log, f"Back on your Claude plan ({why}) — every role uses its normal provider again", {"to": "primary", "why": why})
    return True


def tick(workdir: Path, plan_windows: list | None = None, log=None) -> None:
    """Daemon plan loop (every minute): switch back once the window resets."""
    st = state(workdir)
    if not st.get("limited"):
        return
    now = time.time()
    pcts = [float(w.get("pct") or 0) for w in (plan_windows or []) if isinstance(w, dict)]
    if st.get("until") and now >= float(st["until"]):
        clear_limit(workdir, "the plan window reset", log)
    elif pcts and max(pcts) < 80 and now - float(st.get("since") or now) > 300:
        clear_limit(workdir, f"plan usage back to {max(pcts):.0f}%", log)


# ---------------- which provider a role uses ----------------
def role_key(role: str) -> str:
    r = (role or "").strip()
    if r.startswith("lang-") or r in ("reviewer-set", "code-reviewer", "reviews"):
        return "reviewer"
    return r


def usable(workdir: Path, p: dict, cfg: dict | None = None) -> tuple[bool, str]:
    cfg = cfg or load(workdir)
    k = KINDS.get(p.get("kind"), {})
    if k.get("litellm"):
        if not cfg["litellm"].get("consented"):
            return False, "LiteLLM not agreed to yet (Settings → Providers)"
        if not litellm_installed():
            return False, "LiteLLM not installed yet (Settings → Providers)"
    if is_offpc(p) and p["kind"] not in cfg["offpc_ok"]:
        return False, "sending code off this PC not acknowledged"
    try:   # v0.44 governance: residency mode
        from . import ext as _ext   # v0.62: governance plugin
        why = _ext.call("providers.residency_block", workdir, p, default="")
        if why:
            return False, why
    except Exception:
        pass
    return True, ""


def for_role(workdir: Path, role: str, cfg: dict | None = None) -> dict | None:
    """The provider `role` runs on right now, or None for your main endpoint."""
    cfg = cfg or load(workdir)
    if not cfg["list"]:
        return None
    r = role_key(role)
    pid = ""
    if cfg["on_limit"]["enabled"] and state(workdir).get("limited"):
        pid = cfg["on_limit"]["roles"].get(r) or cfg["on_limit"]["roles"].get("*") or ""
    pid = pid or cfg["roles"].get(r, "") or cfg.get("main") or ""   # v0.80.43 an unmapped role uses the main provider
    p = by_id(workdir, pid, cfg) if pid else None
    if p is None:
        return None
    ok, _ = usable(workdir, p, cfg)
    return p if ok else None


class RouteHold(Exception):
    """v0.68: this role of this ticket has nowhere it is allowed to run (a plugin's routing rule). The stage must not
    start — never fall back to the main endpoint on it.
    v0.80.2: `kind` says what it waits for (holds.py): pool · limit · tool_off · trust clear by themselves and the
    ticket is retried; anything else (rule, firewall, no_claude …) waits for you."""

    def __init__(self, msg: str = "", kind: str = "rule", tool: str = ""):
        super().__init__(msg)
        self.kind, self.tool = kind or "rule", tool or ""


def pick(workdir: Path, role: str, ticket: str = "") -> tuple[dict | None, str]:
    """for_role, but a local server / LiteLLM that isn't answering right now gives way to the main endpoint for this
    stage (a note says so) — better than a stage that dies on a refused connection.
    v0.68: a routing plugin may move the role elsewhere or raise RouteHold."""
    p = for_role(workdir, role)
    from . import ext as _ext
    try:
        routed = _ext.call("providers.route", workdir, ticket, role, p, default=None)   # RouteHold propagates
    except RouteHold:
        raise
    except Exception as e:   # a routing rule that can't be checked holds the stage: fail closed, never open
        raise RouteHold(f"the routing rule could not be checked ({e}) — the stage did not start")
    if routed is not None:
        q, rnote = routed
        if rnote:
            return q, rnote
        p = q
    mp = main_provider(workdir)
    if p is None:
        if mp is not None:   # v0.80.43 a project without Claude never falls back to it: the stage waits
            ok, why = usable(workdir, mp)
            if not ok:
                raise RouteHold(f"{role_key(role)} has no usable provider ({mp.get('label') or mp['id']}: {why}) — this project "
                                "doesn't use Claude, so the stage waits until it is fixed", kind="rule")
            return mp, ""
        return None, ""
    up, detail = reachable(workdir, p)
    if up is False:
        if mp is not None:
            raise RouteHold(f"{p.get('label') or p['id']} isn't answering ({detail}) — this project doesn't use Claude, so "
                            f"{role_key(role)} waits and is tried again", kind="pool")
        return None, f"{p.get('label') or p['id']} isn't answering ({detail}) — {role_key(role)} ran on your main endpoint this time"
    return p, ""


def mixed(workdir: Path) -> bool:
    """Does any stage role run somewhere other than the main endpoint right now? (→ the ticket needs the pipeline)"""
    cfg = load(workdir)
    if not cfg["list"]:
        return False
    return any(for_role(workdir, r, cfg) for r in ROLE_KEYS if r != "manager")


def cc_model(p: dict) -> str:
    """The model id Claude Code asks for: LiteLLM routes by our provider id, everything else by the vendor's id."""
    return p["id"] if KINDS[p["kind"]].get("litellm") else str(p.get("model") or "").strip()


def env_for(workdir: Path, p: dict) -> dict:
    k = KINDS[p["kind"]]
    if k.get("litellm"):
        base = f"http://127.0.0.1:{int(load(workdir)['litellm'].get('port') or 4000)}"
        tok = "sk-agentickit-local"
    else:
        base = str(p.get("base_url") or k.get("base") or "").rstrip("/")
        tok = _secret(workdir, p["id"]) or k.get("token") or ""
    m = cc_model(p)
    from .config_file import QUIET_ENV
    env = {"ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": tok, "ANTHROPIC_API_KEY": "",
           "ANTHROPIC_MODEL": m, "ANTHROPIC_SMALL_FAST_MODEL": m,
           "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1", "CLAUDE_CODE_ATTRIBUTION_HEADER": "0", **QUIET_ENV}
    for a in ("OPUS", "SONNET", "HAIKU", "FABLE"):
        env[f"ANTHROPIC_DEFAULT_{a}_MODEL"] = m
    try:
        if int(p.get("window") or 0) > 0:
            env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(int(p["window"]))
    except (TypeError, ValueError):
        pass
    return env


def apply(env: dict, penv: dict) -> dict:
    out = {k: v for k, v in env.items() if k not in _STRIP}
    out.update(penv)
    return out


def main_env(workdir: Path) -> dict:
    """Your main endpoint's env (the fail-safe's fallback while that is active)."""
    from . import failsafe as _fs
    e, _ = _fs.run_env(workdir)
    return e


# ---------------- prices, spend, caps ----------------
def price_rows(workdir: Path) -> list[dict]:
    rows = []
    for p in load(workdir)["list"]:
        f = lambda k: float(p.get(k) or 0)
        local = bool(KINDS[p["kind"]].get("local"))
        rows.append({"match": cc_model(p), "in": 0.0 if local else f("price_in"), "out": 0.0 if local else f("price_out"),
                     "cache_read": 0.0 if local else f("price_in") * 0.1, "cache_write_5m": 0.0 if local else f("price_in"),
                     "cache_write_1h": 0.0 if local else f("price_in"), "window": int(p.get("window") or 128000),
                     "custom": True})
    return rows


def spend_today(workdir: Path, log) -> dict[str, float]:
    cfg = load(workdir)
    if not cfg["list"] or log is None:
        return {}
    from .model_routing import turn_cost
    from datetime import timezone as _tz
    mid = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).astimezone(_tz.utc).isoformat()   # local day, as UTC
    by_model = {cc_model(p): p["id"] for p in cfg["list"]}
    out = {p["id"]: 0.0 for p in cfg["list"]}
    try:
        evs = log.events_of_type_since(["agent.turn"], mid, limit=80000)
    except Exception:
        return out
    n = lambda d, k: int(d.get(k) or 0)
    for e in evs:
        d = e.data or {}
        pid = by_model.get(str(d.get("model") or ""))
        if pid:
            try:
                out[pid] += turn_cost(str(d["model"]), n(d, "in"), n(d, "out"), n(d, "cr"), n(d, "cw"), n(d, "c1h"), n(d, "c5m"))
            except Exception:
                pass
    return {k: round(v, 4) for k, v in out.items()}


def capped(workdir: Path, log) -> list[dict]:
    """Providers in use right now whose daily $ cap is spent."""
    cfg = load(workdir)
    used = {p["id"] for r in ROLE_KEYS for p in [for_role(workdir, r, cfg)] if p}
    if not used:
        return []
    sp = spend_today(workdir, log)
    out = []
    for p in cfg["list"]:
        cap = float(p.get("daily_usd") or 0)
        if p["id"] in used and cap > 0 and sp.get(p["id"], 0) >= cap:
            out.append({"id": p["id"], "spend": sp[p["id"]], "cap": cap})
    return out


# ---------------- reachability ----------------
_probe_cache: dict = {}


def reachable(workdir: Path, p: dict) -> tuple[bool | None, str]:
    """Local servers and LiteLLM: is it answering? Cloud providers: None (use 'test' to check)."""
    k = KINDS[p["kind"]]
    if k.get("litellm"):
        url = f"http://127.0.0.1:{int(load(workdir)['litellm'].get('port') or 4000)}/health/liveliness"
    elif k.get("local"):
        url = str(p.get("base_url") or k["base"]).rstrip("/") + k["probe"]
    else:
        return None, ""
    hit = _probe_cache.get(url)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    try:
        import httpx
        r = httpx.get(url, timeout=1.5)
        res = (r.status_code < 500, f"HTTP {r.status_code}")
    except Exception as e:
        res = (False, "not running" if "connect" in str(e).lower() or "refused" in str(e).lower() else str(e)[:80])
    _probe_cache[url] = (time.time(), res)
    return res


def any_local_up(workdir: Path) -> list[str]:
    """Labels of local model servers that answer (the footer shows these)."""
    out = []
    for p in load(workdir)["list"]:
        if KINDS[p["kind"]].get("local"):
            ok, _ = reachable(workdir, p)
            if ok:
                out.append(p.get("label") or p["id"])
    return out


# ---------------- LiteLLM (asks first; never installed without your yes) ----------------
_llm = {"proc": None, "install": None}


def litellm_installed() -> bool:
    try:
        import importlib.util
        if importlib.util.find_spec("litellm") is not None:
            return True
    except Exception:
        pass
    return bool(_litellm_exe())


def _litellm_exe() -> str:
    d = Path(sys.executable).parent
    for n in ("litellm.exe", "litellm"):
        if (d / n).exists():
            return str(d / n)
    return shutil.which("litellm") or ""


def install_litellm(workdir: Path) -> dict:
    """pip install LiteLLM's proxy into the kit's own Python — only after you agreed in Settings → Providers."""
    if not load(workdir)["litellm"].get("consented"):
        return {"ok": False, "error": "agree to LiteLLM first"}
    t = _llm.get("install")
    if t is not None and t.is_alive():
        return {"ok": True, "running": True}
    logp = Path(workdir) / ".agentickit" / "litellm-install.log"
    logp.parent.mkdir(parents=True, exist_ok=True)

    def go():
        with open(logp, "w", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} pip install 'litellm[proxy]' into {sys.executable}\n"); fh.flush()
            try:
                r = subprocess.run([sys.executable, "-m", "pip", "install", "litellm[proxy]"], stdout=fh, stderr=subprocess.STDOUT,
                                   timeout=1800)
                fh.write(f"\nexit {r.returncode}\n")
            except Exception as e:
                fh.write(f"\nfailed: {e}\n")
    th = threading.Thread(target=go, daemon=True)
    _llm["install"] = th
    th.start()
    return {"ok": True, "running": True, "log": str(logp)}


def install_status(workdir: Path) -> dict:
    t = _llm.get("install")
    logp = Path(workdir) / ".agentickit" / "litellm-install.log"
    tail = ""
    try:
        tail = logp.read_text(encoding="utf-8", errors="replace")[-1500:]
    except OSError:
        pass
    return {"running": bool(t is not None and t.is_alive()), "installed": litellm_installed(), "tail": tail}


def write_litellm_config(workdir: Path) -> Path:
    """`.agentickit/litellm.yaml`: one model per OpenAI / Gemini provider; keys are read from the environment."""
    cfg = load(workdir)
    lines = ["# written by AgenticKit (Settings → Providers) — edits are overwritten", "model_list:"]
    for p in cfg["list"]:
        lk = KINDS[p["kind"]].get("litellm")
        if not lk:
            continue
        lines += [f"  - model_name: {p['id']}", "    litellm_params:", f"      model: {lk}/{str(p['model']).strip()}",
                  f"      api_key: os.environ/{key_env(p['id'])}"]
    lines += ["litellm_settings:", "  drop_params: true"]
    out = Path(workdir) / ".agentickit" / "litellm.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def litellm_needed(workdir: Path) -> bool:
    cfg = load(workdir)
    return any(KINDS[p["kind"]].get("litellm") for p in cfg["list"])


def start_litellm(workdir: Path) -> dict:
    """Start LiteLLM on 127.0.0.1 (only with your consent, installed, and an OpenAI / Gemini provider set up)."""
    cfg = load(workdir)
    if not cfg["litellm"].get("consented"):
        return {"ok": False, "error": "agree to LiteLLM first"}
    if not litellm_installed():
        return {"ok": False, "error": "LiteLLM is not installed"}
    if not litellm_needed(workdir):
        return {"ok": False, "error": "no OpenAI / Gemini provider set up"}
    pr = _llm.get("proc")
    if pr is not None and pr.poll() is None:
        return {"ok": True, "running": True, "pid": pr.pid}
    conf = write_litellm_config(workdir)
    from .config_file import load_secrets
    env = dict(os.environ)
    sec = load_secrets(workdir)
    for p in cfg["list"]:
        if KINDS[p["kind"]].get("litellm") and sec.get(key_env(p["id"])):
            env[key_env(p["id"])] = sec[key_env(p["id"])]
    exe = _litellm_exe()
    cmd = ([exe] if exe else [sys.executable, "-m", "litellm"]) + ["--config", str(conf), "--host", "127.0.0.1",
                                                                     "--port", str(int(cfg["litellm"].get("port") or 4000))]
    logp = Path(workdir) / ".agentickit" / "litellm.log"
    fh = open(logp, "a", encoding="utf-8")
    kw = {"creationflags": 0x08000000} if sys.platform.startswith("win") else {"start_new_session": True}
    _llm["proc"] = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=str(Path(workdir)), **kw)
    return {"ok": True, "running": True, "pid": _llm["proc"].pid}


def stop_litellm() -> None:
    pr = _llm.get("proc")
    if pr is not None and pr.poll() is None:
        try:
            pr.terminate()
            pr.wait(timeout=5)
        except Exception:
            try:
                pr.kill()
            except Exception:
                pass
    _llm["proc"] = None


def status(workdir: Path, log=None) -> dict:
    cfg = load(workdir)
    sp = spend_today(workdir, log) if log is not None else {}
    from .config_file import load_secrets
    sec = load_secrets(workdir)
    rows = []
    for p in cfg["list"]:
        ok, why = usable(workdir, p, cfg)
        up, detail = reachable(workdir, p)
        rows.append({**p, "label": p.get("label") or KINDS[p["kind"]]["label"], "has_key": bool(sec.get(key_env(p["id"]))),
                     "key_env": key_env(p["id"]), "usable": ok, "why": why, "up": up, "up_detail": detail,
                     "offpc": is_offpc(p), "offpc_who": KINDS[p["kind"]].get("offpc", "the endpoint"),
                     "local": bool(KINDS[p["kind"]].get("local")), "spend": sp.get(p["id"], 0.0)})
    pr = _llm.get("proc")
    return {"config": cfg, "providers": rows, "kinds": {k: {kk: vv for kk, vv in v.items() if kk != "probe"} for k, v in KINDS.items()},
            "roles": list(ROLE_KEYS), "state": state(workdir),
            "active": {r: (for_role(workdir, r, cfg) or {}).get("id", "") for r in ROLE_KEYS},
            "mixed": mixed(workdir), "capped": capped(workdir, log) if log is not None else [],
            "litellm": {**cfg["litellm"], "installed": litellm_installed(), "needed": litellm_needed(workdir),
                        "running": bool(pr is not None and pr.poll() is None), **({"install": install_status(workdir)} if _llm.get("install") else {})}}


# v0.62.3: where a role's prompts go (core: several features ask)
def destination(w: Path, role: str) -> tuple[str, bool]:
    """(where this role's prompts and code go, leaves the PC?)"""
    try:
        p = for_role(w, role)
        if p:
            return (p.get("label") or p.get("kind") or p.get("id") or "provider"), bool(is_offpc(p))
    except Exception:
        pass
    try:
        from .config_file import models_endpoint
        ep = models_endpoint(w) or {}
        prov = str(ep.get("provider") or "anthropic")
    except Exception:
        prov = "anthropic"
    return {"anthropic": "Anthropic", "bedrock": "AWS Bedrock", "vertex": "Google Vertex"}.get(prov, prov), True
