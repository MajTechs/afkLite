"""v0.18 one-line run summaries from a local model (claude-office's idea, at $0).

Every live run gets a present-tense line — "renaming the legacy namespaces, tests next" — written
by the Ollama model the kit already detects, so it costs nothing and never leaves the machine.
A line is refreshed when the run's stage (current agent) changes, or after `interval_s` while the
run is live; one request is in flight at a time, 20 s timeout, and a missing Ollama simply means
no lines (the fleet card falls back to the tool detail it shows today).

Model choice: `summaries.model` in config, else the smallest installed model whose name looks like
a general chat model (llama / qwen / gemma / phi / mistral), else the first model. `/api/generate`
with a tiny prompt and `num_predict: 48`. Set `AGENTICKIT_FAKE_OLLAMA=1` on a demo daemon to get
canned lines without Ollama.

v0.23: without Ollama, `summaries.fallback: haiku` (default) writes the lines — and the librarian's
digests — with one `claude -p --model haiku --effort low` call (no tools, no MCP, run outside the
project so no hooks fire), at most every `haiku_interval_s` (300 s) per run. `off` = no lines.
"""
from __future__ import annotations

import json
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from typing import Any

OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
if not OLLAMA_URL.startswith("http"):
    OLLAMA_URL = "http://" + OLLAMA_URL
PREFERRED = ("llama3.2", "qwen2.5:3b", "qwen2.5", "qwen3", "gemma", "phi", "mistral", "llama")
_models: dict[str, Any] = {"at": 0.0, "list": []}
_busy = False


def models(ttl: float = 300) -> list[dict]:
    if time.time() - _models["at"] < ttl:
        return _models["list"]
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as r:
            _models["list"] = (json.load(r).get("models") or [])
    except Exception:
        _models["list"] = []
    _models["at"] = time.time()
    return _models["list"]


HAIKU = "claude:haiku"
EXTRA_ENV: dict = {}   # v0.24: the project's endpoint env (gateway + alias map), refreshed by the daemon
_cost = {"usd": 0.0, "calls": 0}


SIDE = "side"
WORKDIR = None   # v0.80.21: the project whose side route decides where the Haiku-class helper calls go


def side_kind(workdir) -> str:
    """'tool' (the project's side agent tool) · 'claude' · 'off' (runs without Claude and has no side tool)."""
    if workdir is None:
        return "claude"
    try:
        from .cliagents import side_route
        return side_route(Path(workdir))[0]
    except Exception:
        return "claude"


def pick_model(configured: str = "", fallback: str = "", workdir=None) -> str:
    """Ollama model to use, else `claude:haiku` when `fallback` is "haiku" and claude is on PATH, else "".
    v0.80.21: with `workdir`, a project that runs without Claude never gets Haiku — its side tool ("side"), or nothing."""
    m = _pick_ollama(configured)
    if m or (fallback or "").lower() not in ("haiku", "claude:haiku"):
        return m
    if workdir is not None:
        global WORKDIR
        WORKDIR = Path(workdir)
        k = side_kind(workdir)
        if k == "tool":
            return SIDE
        if k == "off":
            return ""
    return HAIKU if shutil.which("claude") else ""


def once(workdir, prompt: str, model: str = "haiku", effort: str = "low", timeout: float = 60) -> str:
    """claude_once, but it follows the project's side route: the side tool, Claude, or nothing (v0.80.21)."""
    k = side_kind(workdir)
    if k == "off":
        return ""
    if k == "tool":
        from .cliagents import side_text_blocking
        return (side_text_blocking(Path(workdir), prompt, timeout) or "").strip()
    return claude_once(prompt, model, effort, timeout)


def _pick_ollama(configured: str = "") -> str:
    if os.environ.get("AGENTICKIT_FAKE_OLLAMA"):
        return "fake"
    ms = models()
    names = [m.get("name") or "" for m in ms]
    if configured and configured in names:
        return configured
    if configured and any(n.startswith(configured) for n in names):
        return next(n for n in names if n.startswith(configured))
    chat = [m for m in ms if any(k in (m.get("name") or "").lower() for k in PREFERRED) and "embed" not in (m.get("name") or "").lower()]
    pool = chat or [m for m in ms if "embed" not in (m.get("name") or "").lower()]
    if not pool:
        return ""
    return min(pool, key=lambda m: m.get("size") or 0).get("name") or ""


def _prompt(run: dict, ticket_title: str, recent: list[str]) -> str:
    agent = run.get("current_agent") or "manager"
    tool = run.get("current_tool") or ""
    mins = int((time.time() - float(run.get("started") or time.time())) / 60)
    lines = "\n".join(f"- {x}" for x in recent[-12:]) or "- (no tool calls yet)"
    return (f"You narrate an autonomous coding run for a status card. Ticket: {run.get('current_ticket') or '-'} — {ticket_title or ''}\n"
            f"Active agent: {agent}. Current tool: {tool or '-'}. Elapsed: {mins} min.\nRecent actions (oldest first):\n{lines}\n\n"
            "Write ONE line, at most 14 words, present tense, concrete (name the file, test or step), no preamble, no quotes, no emoji. Line:")


def claude_once(prompt: str, model: str = "haiku", effort: str = "low", timeout: float = 60) -> str:
    """One tool-less turn through the Claude CLI, outside the project (no hooks, no MCP). Blocking; '' on failure.
    Uses the project's endpoint env (EXTRA_ENV), so aliases land on your own models when a gateway is set."""
    exe = shutil.which("claude")
    if not exe:
        return ""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_EFFORT_LEVEL"}
    env.update(EXTRA_ENV)
    if EXTRA_ENV.get("ANTHROPIC_AUTH_TOKEN"):
        env.pop("CLAUDE_CODE_OAUTH_TOKEN", None); env.pop("ANTHROPIC_API_KEY", None)
    argv = [exe, "-p", "--model", model, "--effort", effort, "--output-format", "json",
            "--strict-mcp-config", "--max-turns", "1", "--tools", "",
            "--setting-sources", "project,local", "--disable-slash-commands"]   # v0.28: no user plugins / skill listing
    try:
        cp = subprocess.run(argv, input=prompt, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout, cwd=tempfile.gettempdir(), env=env)
        out = json.loads(cp.stdout or "{}")
    except Exception:
        return ""
    if out.get("is_error"):
        return ""
    try:
        _cost["usd"] += float(out.get("total_cost_usd") or 0); _cost["calls"] += 1
    except (TypeError, ValueError):
        pass
    return str(out.get("result") or "").strip()


def _haiku(prompt: str, timeout: float = 60) -> str:
    return claude_once(prompt, "haiku", "low", timeout)


def generate(model: str, prompt: str, num_predict: int = 48, timeout: float = 20) -> str:
    """Raw completion from Ollama `model` or Haiku (`claude:haiku`). Blocking; '' on failure."""
    if model == HAIKU:
        return _haiku(prompt, timeout=max(timeout, 60))
    if model == SIDE:
        if WORKDIR is None:
            return ""
        from .cliagents import side_text_blocking
        return (side_text_blocking(WORKDIR, prompt, max(timeout, 90)) or "").strip()
    body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "options": {"num_predict": num_predict, "temperature": 0.2}}).encode("utf-8")
    req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return (json.load(r).get("response") or "").strip()
    except Exception:
        return ""


def summarize(run: dict, ticket_title: str, recent: list[str], model: str) -> str:
    """Blocking; call via to_thread. Returns '' on any failure."""
    global _busy
    if _busy:
        return ""
    _busy = True
    try:
        if model == "fake":
            tool = run.get("current_tool") or "thinking"
            return f"{run.get('current_agent') or 'manager'} is on {tool.lower()} for {run.get('current_ticket') or 'the ticket'}"[:90]
        text = generate(model, _prompt(run, ticket_title, recent), 48, 20)
        text = re.sub(r"\s+", " ", text.split("\n")[0]).strip().strip('"').strip("'")
        text = re.sub(r"^(line|summary)\s*:\s*", "", text, flags=re.I)
        return text[:110]
    except Exception:
        return ""
    finally:
        _busy = False
