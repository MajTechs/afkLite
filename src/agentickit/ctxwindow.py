"""v0.74.1 the context window, per model: what each model really has, a limit you can set, and what Claude Code is told.

  context:
    models:              # Settings → Agents & models → Context window (a dropdown per model; nothing to type)
      opus: 400000       # a Claude family (fable / opus / sonnet / haiku): compact at 400k instead of the full window
      my-qwen: auto      # a provider (its id): the window its server reports (auto is the default)
      my-qwen: 32768     # … or the number you give

What Claude Code is told:
  - a Claude model: CLAUDE_CODE_AUTO_COMPACT_WINDOW (Claude Code accepts 100k–1M; it compacts there). No limit set =
    nothing is set, Claude Code uses the model's full window.
  - any other model (a provider, a gateway id that isn't claude-…): CLAUDE_CODE_MAX_CONTEXT_TOKENS = the window, so
    Claude Code compacts before the server would quietly drop the oldest part of the conversation.

The window a server reports is read from its own API — no model call, no tokens: Ollama (/api/show), LM Studio
(/api/v0/models), llama.cpp (/props), vLLM / OpenRouter / other OpenAI-style servers (/v1/models). Whatever answers
first wins; none = the provider's `window`, else 128k. Kept 10 minutes.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

FAMILIES = ("fable", "opus", "sonnet", "haiku")
CLAUDE_MIN, CLAUDE_MAX = 100_000, 1_000_000
DEFAULT_OTHER = 128_000
_CACHE: dict[tuple, tuple[float, int, str]] = {}
TTL_S = 600
COMPACT_AT = 100_000   # v0.80.63 default for context.compact_at (was 150k, v0.80.57)


def family(model: str) -> str:
    m = (model or "").lower()
    if m.startswith("@heavy"):
        return "opus"
    return next((f for f in FAMILIES if f in m), "")


def is_claude_id(model: str) -> bool:
    """An id Claude Code recognizes as a Claude model (an alias, or claude-… / a provider spelling of one)."""
    m = (model or "").lower().strip()
    return m in FAMILIES or "claude" in m or (bool(family(m)) and "/" not in m and not re.search(r"[:@]", m))


def limits(w) -> dict:
    from .config_file import load_config
    c = ((load_config(Path(w)) or {}).get("context") or {}).get("models") or {}
    out = {}
    for k, v in (c.items() if isinstance(c, dict) else []):
        k = str(k).strip()
        if not k:
            continue
        if str(v).strip().lower() in ("auto", "", "0", "none", "full"):
            out[k] = 0
            continue
        try:
            n = int(float(str(v).lower().replace("k", "e3").replace("m", "e6")))
        except ValueError:
            continue
        if n > 0:
            out[k] = max(1024, min(n, 10_000_000))
    return out


def save_limits(w, items: dict) -> dict:
    from .config_file import set_section_option
    clean = {}
    for k, v in (items or {}).items():
        k = re.sub(r"[^A-Za-z0-9._/:@\[\]-]", "", str(k))[:80]
        if not k:
            continue
        try:
            n = int(v or 0)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            clean[k] = max(1024, min(n, 10_000_000))
    set_section_option(Path(w), "context", "models", clean)
    return limits(w)


# ---------- what a server reports ----------
def _get(url: str, data: dict | None = None, token: str = "", timeout: float = 2.5):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers=h,
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def _root(base: str) -> str:
    u = urllib.parse.urlsplit(base)
    return f"{u.scheme}://{u.netloc}"


def _num(*vals) -> int:
    for v in vals:
        try:
            n = int(v)
            if n > 0:
                return n
        except (TypeError, ValueError):
            continue
    return 0


def _probe_ollama(root, model, tok):
    j = _get(f"{root}/api/show", {"model": model}, tok)
    params = str(j.get("parameters") or "")
    m = re.search(r"(?m)^\s*num_ctx\s+(\d+)", params)
    if m:
        return int(m.group(1))   # what the model runs with (a Modelfile's num_ctx)
    mi = j.get("model_info") or {}
    return _num(*[v for k, v in mi.items() if str(k).endswith(".context_length")])


def _probe_lmstudio(root, model, tok):
    j = _get(f"{root}/api/v0/models", None, tok)
    for d in j.get("data") or []:
        if str(d.get("id") or "") == model or not model:
            return _num(d.get("loaded_context_length"), d.get("max_context_length"))
    return 0


def _probe_llamacpp(root, model, tok):
    j = _get(f"{root}/props", None, tok)
    return _num((j.get("default_generation_settings") or {}).get("n_ctx"), j.get("n_ctx"))


def _probe_openai(root, model, tok, base=""):
    for url in dict.fromkeys([f"{root}/v1/models", f"{base.rstrip('/')}/models" if base else ""]):
        if not url:
            continue
        try:
            j = _get(url, None, tok)
        except Exception:
            continue
        for d in j.get("data") or []:
            if str(d.get("id") or "") == model:
                return _num(d.get("max_model_len"), d.get("context_length"), d.get("max_context_length"),
                            (d.get("top_provider") or {}).get("context_length"), d.get("context_window"))
    return 0


PROBES = (("ollama", _probe_ollama), ("lm studio", _probe_lmstudio), ("llama.cpp", _probe_llamacpp))


def detect(base_url: str, model: str, token: str = "", kind: str = "") -> tuple[int, str]:
    """(window, which server answered) — (0, '') when none did."""
    if not base_url or not model:
        return 0, ""
    key = (base_url, model)
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL_S:
        return hit[1], hit[2]
    root = _root(base_url)
    order = list(PROBES)
    order.sort(key=lambda p: 0 if kind and kind.replace(" ", "") in p[0].replace(" ", "") else 1)   # the kind's own API first
    got, who = 0, ""
    for name, fn in order:
        try:
            got = fn(root, model, token)
        except Exception:
            got = 0
        if got:
            who = name
            break
    if not got:
        try:
            got = _probe_openai(root, model, token, base_url)
            who = "the server's model list" if got else ""
        except Exception:
            got = 0
    _CACHE[key] = (time.time(), got, who)
    return got, who


# ---------- what applies ----------
def claude_window(model: str) -> int:
    from .model_routing import price_row
    return int(price_row(model or "sonnet").get("window") or 200000)


def resolve(w, model: str = "", provider: dict | None = None) -> dict:
    """{window (effective), full (the model's own), source, limit, key, claude}"""
    lim = limits(w)
    if provider:
        from .providers import cc_model, KINDS, _secret
        pm = cc_model(provider)
        key = provider["id"]
        k = KINDS.get(provider.get("kind"), {})
        base = str(provider.get("base_url") or k.get("base") or "")
        det, who = (0, "")
        if base and not k.get("litellm"):
            det, who = detect(base, pm, _secret(w, provider["id"]) or k.get("token") or "", provider.get("kind", ""))
        full = det or _num(provider.get("window")) or DEFAULT_OTHER
        src = f"reported by {who}" if det else ("set on the provider" if _num(provider.get("window")) else "assumed (128k)")
        mine = lim.get(key, 0)
        win = min(mine, full) if mine else full
        return {"key": key, "model": pm, "claude": False, "full": full, "limit": mine, "window": win,
                "source": "your limit" if mine else src, "detected": det}
    fam = family(model) or "sonnet"
    from .config_file import models_endpoint, is_gateway, custom_window
    ep = models_endpoint(Path(w))
    mapped = str((ep.get("map") or {}).get(fam) or "") if is_gateway(ep) else ""
    if mapped and not is_claude_id(mapped):     # a gateway id Claude Code doesn't know: tell it the window
        full = custom_window(ep, mapped) or DEFAULT_OTHER
        mine = lim.get(fam, 0)
        return {"key": fam, "model": mapped, "claude": False, "full": full, "limit": mine,
                "window": min(mine, full) if mine else full, "source": "your limit" if mine else "the endpoint's model table", "detected": 0}
    full = claude_window(model if family(model) and not str(model).startswith("@") else fam)
    mine = lim.get(fam, 0)
    src = "your limit"
    if not mine:   # v0.80.57 a session compacts at context.compact_at (150k) unless you set a limit for the model: seen
        # live, coder sessions grew to 360k over 200 turns, and every turn re-reads the whole context
        ca = compact_at(w)
        if ca and full > ca:
            mine, src = ca, f"kit default (context.compact_at {ca // 1000}k)"
    eff = max(CLAUDE_MIN, min(mine, full, CLAUDE_MAX)) if mine else full
    return {"key": fam, "model": model or fam, "claude": True, "full": full, "limit": mine, "window": eff,
            "source": src if mine else "the model's full window", "detected": 0}


def compact_at(w) -> int:
    """`context.compact_at`: the context size a Claude session compacts at when no limit is set for its model (0 = off)."""
    try:
        from .config_file import load_config
        v = (load_config(Path(w)).get("context") or {}).get("compact_at", COMPACT_AT)
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return COMPACT_AT


def env(w, model: str = "", provider: dict | None = None) -> tuple[dict, dict]:
    """(env vars for this session, the resolve() row)."""
    r = resolve(w, model, provider)
    e: dict[str, str] = {}
    if r["claude"]:
        if r["limit"]:
            e["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(r["window"])
    else:
        e["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(r["window"])
    return e, r


def rows(w) -> list[dict]:
    """Settings: one row per model this project can use — the Claude families, then each provider."""
    out = []
    for f in FAMILIES:
        r = resolve(w, f)
        r["label"] = f"Claude {f.capitalize()}"
        r["where"] = "your Claude endpoint"
        out.append(r)
    try:
        from .providers import load, KINDS
        for p in load(Path(w))["list"]:
            r = resolve(w, provider=p)
            r["label"] = p.get("label") or p["id"]
            r["where"] = KINDS.get(p["kind"], {}).get("label", p["kind"])
            out.append(r)
    except Exception:
        pass
    return out
