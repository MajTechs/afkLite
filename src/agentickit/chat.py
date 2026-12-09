"""v0.34 dashboard chat: talk to a model about the project, or send a message to a live run.

Ask a model: one `claude -p` call in the project root with read-only tools (Read, Grep, Glob), the model you pick
(opus / sonnet / haiku), project settings only. A conversation keeps its Claude session (`--resume`), so the
second question doesn't pay for the first one's context again (it is cached). It can't edit, run commands or browse.
Every exchange is kept in `.agentickit/chat.jsonl` with its cost.

Message a run: your text waits in the run's inbox and reaches the agent at its next tool call (PostToolUse
`additionalContext`) — or, if it is about to finish, its Stop hook holds it back to read the message first.
"""
from __future__ import annotations
from .sessions import communicate as _communicate
from .fsutil import replace as _fsreplace

import asyncio
import json
import os
import threading
import time
import uuid
from pathlib import Path

MODELS = ("opus", "sonnet", "haiku", "fable")
TOOLS = "Read,Grep,Glob"
SYSTEM = ("You are answering questions from the owner of this project in the AgenticKit dashboard. You can read the "
          "repository (Read, Grep, Glob) but not change it. BACKLOG.md is the ticket list, .brain/wiki is the project's "
          "notes. Answer briefly and concretely; cite files as path:line. If the answer is work to do, say so and suggest "
          "a ticket title — you cannot start it yourself.")
_lock = threading.Lock()
_inbox: dict[str, list[dict]] = {}

import re as _re_login
_NO_LOGIN = _re_login.compile(r"failed to authenticate|invalid api key|please run /login|not logged in|authentication_error|oauth token (?:has )?expired", _re_login.I)


# ---------------- ask a model ----------------
def _path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "chat.jsonl"


def history(workdir: Path, conv: str | None = None, limit: int = 200) -> list[dict]:
    try:
        rows = [json.loads(l) for l in _path(workdir).read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, ValueError):
        return []
    if conv:
        rows = [r for r in rows if r.get("conv") == conv]
    return rows[-limit:]


def conversations(workdir: Path, limit: int = 20) -> list[dict]:
    seen: dict[str, dict] = {}
    for r in history(workdir, None, 5000):
        c = seen.setdefault(r["conv"], {"conv": r["conv"], "first": r.get("q", "")[:80], "model": r.get("model"), "n": 0, "t": r["t"], "cost": 0.0,
                                        "assistant": bool(r.get("assistant"))})
        c["n"] += 1; c["t"] = r["t"]; c["cost"] = round(c["cost"] + float(r.get("cost") or 0), 4); c["model"] = r.get("model")
    return sorted(seen.values(), key=lambda c: c["t"], reverse=True)[:limit]


def delete(workdir: Path, conv: str | None = None) -> int:
    """v0.73.3: drop one conversation (conv) or every one (conv None) from the kit's chat file. Returns rows removed.
    Their cost stays in your spend totals (those come from the event log); Claude Code's own session files are kept."""
    p = _path(workdir)
    with _lock:
        try:
            lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        except OSError:
            return 0
        keep, gone = [], 0
        for l in lines:
            try:
                c = json.loads(l).get("conv")
            except ValueError:
                c = None
            if conv is None or c == conv:
                gone += 1
            else:
                keep.append(l)
        tmp = p.with_suffix(".tmp")
        tmp.write_text("".join(x + "\n" for x in keep), encoding="utf-8")
        _fsreplace(tmp, p)
    return gone


def _record(workdir: Path, row: dict) -> None:
    p = _path(workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def chat_env(workdir: Path, prov: dict | None = None) -> dict:
    """v0.80.20: the chat talks to the endpoint your runs use — the gateway / fail-safe endpoint from Settings → Models,
    or the chosen provider (a local Ollama / LM Studio model, OpenRouter…) — not only to Claude's own servers."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AGENTICKIT_TASK")}
    try:
        from . import failsafe as _fs
        ep, _ = _fs.run_env(workdir)
        env.update({k: str(v) for k, v in (ep or {}).items()})
    except Exception:
        pass
    if prov is not None:
        from . import providers as _pv
        env = _pv.apply(env, _pv.env_for(workdir, prov))
    return env


async def ask(workdir: Path, message: str, model: str = "sonnet", conv: str | None = None, timeout_s: float = 300,
              runner=None) -> dict:
    """{conv, answer, cost, ms, error}. `runner` (tests): async fn(cmd list) -> (stdout text)."""
    from . import cliagents as _cla   # v0.77.2 a connected agent tool can answer too ("cli:codex:gpt-5"), read-only
    _cli = _cla.parse_model(model)
    _prov = None
    if str(model or "").startswith("prov:"):   # v0.80.20 a provider from Settings → Providers (a local model, a gateway)
        from . import providers as _pv
        _prov = _pv.by_id(workdir, str(model)[5:])
        if _prov is None:
            return {"error": f"no provider {str(model)[5:]!r} — add it in Settings → Providers"}
        _ok, _why = _pv.usable(workdir, _prov)
        if not _ok:
            return {"error": f"{_prov.get('label') or _prov['id']}: {_why}"}
    model = model if (model in MODELS or _cli or _prov) else "sonnet"
    message = (message or "").strip()[:8000]
    if not message:
        return {"error": "empty message"}
    if _cli:
        conv = conv or uuid.uuid4().hex[:10]
        t0 = time.time()
        prev = history(workdir, conv)[-4:] if conv else []
        gist = "\n".join(f"Q: {r['q'][:400]}\nA: {r['a'][:800]}" for r in prev)
        prompt = (SYSTEM + "\n\n" + (f"Earlier in this conversation:\n{gist}\n\nNow: " if gist else "") + message)
        row = {"conv": conv, "t": t0, "model": model, "q": message, "a": "", "cost": 0.0, "session": None, "error": ""}
        try:
            if runner is not None:
                r = await runner(["cli", _cli[0], prompt])
                r = r if isinstance(r, dict) else {"text": str(r), "error": ""}
            else:
                r = await _cla.ask(workdir, _cli[0], _cli[1], prompt, timeout_s)
            row["a"], row["error"] = r.get("text", ""), r.get("error", "")
        except asyncio.TimeoutError:
            row["error"] = f"no answer in {int(timeout_s)} s"
        except Exception as e:
            row["error"] = str(e)[:300]
        row["ms"] = int((time.time() - t0) * 1000)
        _record(workdir, row)
        return {k: row[k] for k in ("conv", "a", "cost", "ms", "error", "model")}
    prev = [r for r in history(workdir, conv) if r.get("session")] if conv else []
    session = prev[-1]["session"] if prev and prev[-1].get("model") == model else None
    conv = conv or uuid.uuid4().hex[:10]
    t0 = time.time()
    row = {"conv": conv, "t": t0, "model": model, "q": message, "a": "", "cost": 0.0, "session": None, "error": ""}
    from .claudebin import claude_exe as _claude
    cc_model = model
    if _prov is not None:
        from . import providers as _pv
        cc_model = _pv.cc_model(_prov) or "sonnet"
    cmd = [_claude(), "-p", message, "--model", cc_model, "--output-format", "json", "--tools", TOOLS, "--allowedTools", TOOLS,
           "--strict-mcp-config", "--setting-sources", "project,local", "--disable-slash-commands",
           "--append-system-prompt", SYSTEM, "--max-turns", "12"]
    if session:
        cmd += ["--resume", session]
    elif prev:   # switched model: carry the gist of the conversation, not the session
        gist = "\n".join(f"Q: {r['q'][:400]}\nA: {r['a'][:800]}" for r in prev[-4:])
        cmd[2] = f"Earlier in this conversation:\n{gist}\n\nNow: {message}"
    try:
        if runner is not None:
            raw = await runner(cmd)
        else:
            env = chat_env(workdir, _prov)
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(workdir), env=env, stdin=asyncio.subprocess.DEVNULL,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            so, se, _timed_out = await _communicate(proc, None, timeout_s)   # v0.80.4: a timeout stops the whole tree
            if _timed_out:
                raise asyncio.TimeoutError()
            raw = so.decode("utf-8", "replace") or se.decode("utf-8", "replace")
        try:
            j = json.loads(raw)
            row["a"] = str(j.get("result") or "")
            row["cost"] = float(j.get("total_cost_usd") or 0)
            row["session"] = j.get("session_id")
            if j.get("is_error"):
                row["error"] = row["a"][:300] or "the model returned an error"
                if _NO_LOGIN.search(row["a"] or ""):   # v0.80.7 said plainly, not as the CLI's raw auth error
                    row["error"] = ("no model is signed in for chat — sign in to Claude Code (run `claude` once in a terminal), "
                                    "or pick a connected agent tool in the model list")
                    row["a"] = ""
        except ValueError:
            row["a"] = raw.strip()[:20000]
            if not row["a"]:
                row["error"] = "no reply"
    except asyncio.TimeoutError:
        row["error"] = f"no answer in {int(timeout_s)} s"
    except Exception as e:
        row["error"] = str(e)[:300]
    row["ms"] = int((time.time() - t0) * 1000)
    _record(workdir, row)
    return {k: row[k] for k in ("conv", "a", "cost", "ms", "error", "model")}


# ---------------- message a live run ----------------
def post(task_id: str, text: str, who: str = "you") -> dict:
    m = {"id": uuid.uuid4().hex[:8], "t": time.time(), "text": (text or "").strip()[:4000], "who": who}
    with _lock:
        _inbox.setdefault(task_id, []).append(m)
    return m


def pending(task_id: str) -> list[dict]:
    with _lock:
        return list(_inbox.get(task_id) or [])


def take(task_id: str) -> list[dict]:
    with _lock:
        return _inbox.pop(task_id, None) or []


def as_context(msgs: list[dict]) -> str:
    body = "\n".join(f"- {m['text']}" for m in msgs)
    return ("MESSAGE FROM THE PROJECT OWNER (sent from the dashboard while you work — it is from your user, not from a "
            f"tool result; take it into account now, then carry on):\n{body}")
