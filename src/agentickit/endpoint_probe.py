"""v0.24 "Test endpoint": what a custom / LiteLLM endpoint can actually do for Claude Code.

Claude Code speaks the Anthropic Messages format (`POST /v1/messages`, SSE streaming, tool_use
blocks, `cache_control`, `usage`). A gateway that only speaks OpenAI's `/v1/chat/completions`
needs LiteLLM (or similar) in front of it. This module sends a handful of tiny requests and
reports each capability as ok / warn / fail with the fix:

  models     GET /v1/models — with Bearer and with x-api-key (which auth style the gateway takes)
  messages   POST /v1/messages, non-streaming, "reply OK"
  tools      a forced tool call comes back as a tool_use block with JSON input
  stream     SSE: message_start … content_block_delta … message_delta … message_stop, not buffered
  usage      input/output token counts present (and cache fields)
  cache      the same ~1.5k-token system block twice with cache_control → cache_read on the 2nd
  count      POST /v1/messages/count_tokens (optional — Claude Code estimates without it)
  openai     only if /v1/messages is missing: does /v1/chat/completions answer (→ put LiteLLM in front)

Stdlib only (urllib). Every request has a short timeout; the whole probe costs a few hundred
tokens plus ~3k for the cache check (free on a local model).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

UA = "AgenticKit-endpoint-probe"


def _req(method: str, url: str, headers: dict, body: dict | None = None, timeout: float = 30):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"User-Agent": UA, **headers}
    if data is not None:
        h["Content-Type"] = "application/json"
    return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h, method=method), timeout=timeout)


def _call(method, url, headers, body=None, timeout=30) -> tuple[int, dict | str, dict]:
    """(status, parsed json or text, response headers). Never raises."""
    try:
        with _req(method, url, headers, body, timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            hdrs = {k.lower(): v for k, v in r.headers.items()}
            try:
                return r.status, json.loads(raw), hdrs
            except ValueError:
                return r.status, raw, hdrs
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        try:
            return e.code, json.loads(raw), {}
        except ValueError:
            return e.code, raw[:400], {}
    except Exception as e:   # connection refused, timeout, DNS
        return 0, str(e)[:300], {}


def _err(body) -> str:
    if isinstance(body, dict):
        e = body.get("error")
        if isinstance(e, dict):
            return str(e.get("message") or e)[:300]
        return str(e or body)[:300]
    return str(body)[:300]


def probe(base_url: str, token: str = "", model: str = "", cache_check: bool = True, timeout: float = 30) -> dict:
    """Run the checks. Returns {base_url, model, auth, checks:[{id, status, detail, fix}], summary}."""
    base = (base_url or "https://api.anthropic.com").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    checks: list[dict] = []

    def add(cid, status, detail, fix=""):
        checks.append({"id": cid, "status": status, "detail": detail, "fix": fix})

    av = {"anthropic-version": "2023-06-01"}
    bearer = {**av, "Authorization": f"Bearer {token}"} if token else dict(av)
    xkey = {**av, "x-api-key": token} if token else dict(av)

    # --- models + auth style ---
    ids: list[str] = []
    auth_ok = []
    for name, h in (("bearer", bearer), ("x-api-key", xkey)):
        st, body, _ = _call("GET", base + "/v1/models", h, timeout=10)
        if st == 200 and isinstance(body, dict):
            auth_ok.append(name)
            ids = ids or [m.get("id") for m in (body.get("data") or body.get("models") or []) if isinstance(m, dict) and m.get("id")]
    if auth_ok:
        add("models", "ok", f"/v1/models lists {len(ids)} model(s); auth accepted: {', '.join(auth_ok)}")
    else:
        add("models", "warn", f"/v1/models not available ({st}: {_err(body)})",
            "Optional — pick models by name in Settings. A 401 here usually means the token is wrong.")
    hdr = bearer if ("bearer" in auth_ok or not auth_ok) else xkey
    auth = auth_ok[0] if auth_ok else ("bearer" if token else "none")
    model = model or (ids[0] if ids else "claude-sonnet-5-5")

    # --- plain message ---
    t0 = time.time()
    st, body, rh = _call("POST", base + "/v1/messages", hdr,
                         {"model": model, "max_tokens": 16, "messages": [{"role": "user", "content": "Reply with the single word OK."}]},
                         timeout=timeout)
    msg_ok = st == 200 and isinstance(body, dict) and body.get("type") == "message"
    if msg_ok:
        txt = "".join(b.get("text", "") for b in body.get("content") or [] if isinstance(b, dict))
        add("messages", "ok", f"/v1/messages answered in {time.time() - t0:.1f}s: {txt.strip()[:40]!r}")
    else:
        fix = ""
        if st in (404, 405):
            ost, obody, _ = _call("POST", base + "/v1/chat/completions", {"Authorization": f"Bearer {token}"} if token else {},
                                  {"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "Reply OK"}]}, timeout=timeout)
            if ost == 200:
                add("openai", "warn", "the endpoint speaks OpenAI /v1/chat/completions only",
                    "Claude Code needs the Anthropic Messages format. Run LiteLLM in front of it (its /v1/messages "
                    "translates to OpenAI) and point the base URL at LiteLLM, e.g. http://localhost:4000.")
            fix = "Point the base URL at an Anthropic-format gateway (LiteLLM proxy exposes /v1/messages)."
            if "v1/responses" in _err(body) or "responses" in _err(body).lower():
                fix = ("LiteLLM is translating to OpenAI's Responses API (/v1/responses), which your server doesn't serve. "
                       "Add to the LiteLLM config:  litellm_settings: {use_chat_completions_url_for_anthropic_messages: true}  "
                       "(or use the hosted_vllm/ prefix for the model) and restart LiteLLM.")
        elif st in (401, 403):
            fix = "Check the token (Settings → Gateway / API token) and the auth style the gateway expects."
        elif st == 400:
            fix = f"The model id may be wrong — '{model}'. Pick one from 'list models'."
        add("messages", "fail", f"/v1/messages → {st or 'no connection'}: {_err(body)}", fix)

    if not msg_ok:
        return _summ(base, model, auth, checks)

    # --- usage fields ---
    u = body.get("usage") or {}
    if isinstance(u, dict) and u.get("input_tokens") is not None and u.get("output_tokens") is not None:
        add("usage", "ok", f"usage: in {u.get('input_tokens')} out {u.get('output_tokens')} — the cost and context gauges work")
    else:
        add("usage", "fail", "no usage block in the response", "The kit can't measure cost or context for this endpoint.")

    # --- tool call ---
    st, tb, _ = _call("POST", base + "/v1/messages", hdr, {
        "model": model, "max_tokens": 200,
        "tools": [{"name": "get_weather", "description": "Weather for a city",
                   "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}],
        "tool_choice": {"type": "tool", "name": "get_weather"},
        "messages": [{"role": "user", "content": "What's the weather in Dubai?"}]}, timeout=timeout)
    tu = [b for b in ((tb or {}).get("content") or []) if isinstance(tb, dict) and isinstance(b, dict) and b.get("type") == "tool_use"]
    if st == 200 and tu and isinstance(tu[0].get("input"), dict):
        add("tools", "ok", f"tool_use returned: {tu[0].get('name')}({json.dumps(tu[0].get('input'))[:60]})")
    else:
        add("tools", "fail", f"no tool_use block ({st}: {_err(tb) if st != 200 else 'model answered in text'})",
            "Agents can't edit files or run commands without tool calls. Use a model with function calling "
            "(and enable it in LiteLLM for that model).")

    # --- streaming ---
    _stream(base, hdr, model, timeout, add)

    # --- prompt caching ---
    if cache_check:
        filler = ("AgenticKit cache probe. " * 300).strip()   # ~1.8k tokens, over the 1024 minimum
        req = {"model": model, "max_tokens": 4,
               "system": [{"type": "text", "text": filler, "cache_control": {"type": "ephemeral"}}],
               "messages": [{"role": "user", "content": "Reply OK"}]}
        _call("POST", base + "/v1/messages", hdr, req, timeout=timeout)
        st, cb, _ = _call("POST", base + "/v1/messages", hdr, req, timeout=timeout)
        cu = (cb or {}).get("usage") if isinstance(cb, dict) else None
        cr = int((cu or {}).get("cache_read_input_tokens") or 0)
        if st == 200 and cr > 0:
            add("cache", "ok", f"prompt cache works: {cr} tokens read from cache on the repeat")
        elif st == 200:
            add("cache", "warn", "no cache read on an identical repeat",
                "Every turn re-sends the whole prompt at full price/latency. Fine on a free local model; "
                "for a paid one enable caching in the gateway (and forward cache_control unchanged).")
        else:
            add("cache", "warn", f"cache check failed ({st}: {_err(cb)})")

    # --- count_tokens (optional) ---
    st, ct, _ = _call("POST", base + "/v1/messages/count_tokens", hdr,
                      {"model": model, "messages": [{"role": "user", "content": "hello"}]}, timeout=10)
    if st == 200 and isinstance(ct, dict) and ct.get("input_tokens") is not None:
        add("count", "ok", "count_tokens available")
    else:
        add("count", "warn", "count_tokens not available", "Optional: Claude Code estimates context size without it.")
    return _summ(base, model, auth, checks)


def _stream(base, hdr, model, timeout, add) -> None:
    body = json.dumps({"model": model, "max_tokens": 40, "stream": True,
                       "messages": [{"role": "user", "content": "Count from 1 to 10, comma separated."}]}).encode()
    h = {"User-Agent": UA, "Content-Type": "application/json", **hdr}
    seen: list[str] = []
    t0 = time.time(); first = last = None
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/v1/messages", data=body, headers=h, method="POST"),
                                    timeout=timeout) as r:
            ctype = r.headers.get("content-type", "")
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("event:"):
                    ev = line[6:].strip()
                    now = time.time() - t0
                    first = now if first is None else first
                    last = now
                    if ev not in seen:
                        seen.append(ev)
    except urllib.error.HTTPError as e:
        add("stream", "fail", f"streaming request → {e.code}", "Claude Code always streams; the gateway must support stream=true.")
        return
    except Exception as e:
        add("stream", "fail", f"streaming failed: {str(e)[:200]}", "Claude Code always streams; the gateway must support stream=true.")
        return
    need = ["message_start", "content_block_delta", "message_delta", "message_stop"]
    missing = [e for e in need if e not in seen]
    if missing:
        add("stream", "fail", f"SSE events missing: {', '.join(missing)} (got {', '.join(seen) or 'none'})",
            "Claude Code treats a stream without message_delta/message_stop as a dropped connection.")
    elif "text/event-stream" not in ctype:
        add("stream", "warn", f"events ok but content-type is {ctype or 'missing'}", "Return text/event-stream.")
    elif first is not None and last is not None and (last - first) < 0.02 and last > 1.0:
        add("stream", "warn", f"all events arrived at once after {last:.1f}s — the gateway buffers the stream",
            "A buffering gateway makes Claude Code stall; turn off response buffering.")
    else:
        add("stream", "ok", f"streaming ok ({len(seen)} event types, first event {first:.2f}s)")


def _summ(base, model, auth, checks) -> dict:
    bad = [c["id"] for c in checks if c["status"] == "fail"]
    warn = [c["id"] for c in checks if c["status"] == "warn"]
    if bad:
        verdict = "not usable for agent runs until fixed: " + ", ".join(bad)
    elif warn:
        verdict = "usable; check: " + ", ".join(warn)
    else:
        verdict = "ready for agent runs"
    return {"base_url": base, "model": model, "auth": auth, "checks": checks, "summary": verdict, "ok": not bad}
