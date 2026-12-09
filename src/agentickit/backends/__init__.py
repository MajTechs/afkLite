"""Backend registry and auto-detection."""
from __future__ import annotations

from ..models import AgentConfig
from .base import Backend
from .claude import ClaudeBackend
from .ollama import OllamaBackend


ALL_BACKENDS: dict[str, Backend] = {
    "claude": ClaudeBackend(),
    "ollama": OllamaBackend(),
}


import asyncio as _asyncio
import time as _time

_DETECT_TTL = 600.0            # v0.15: probing spawns `claude --version` / hits Ollama — ~2 s on Windows
_detect_cache: dict = {"at": 0.0, "value": None}
_detect_lock = _asyncio.Lock()


async def _detect_now() -> dict[str, dict]:
    out = {}
    for name, b in ALL_BACKENDS.items():
        ok, reason = await b.is_available()
        out[name] = {"available": ok, "reason": reason}
    return out


async def detect(force: bool = False) -> dict[str, dict]:
    """Return {name: {available, reason}} for each known backend.

    Cached for ``_DETECT_TTL`` seconds: the dashboard polls /api/status every 15 s and used
    to pay the full probe each time (2.2 s on the event loop, blocking first paint). After
    the TTL the stale answer is returned immediately and a refresh runs in the background."""
    now = _time.time()
    cached = _detect_cache["value"]
    if cached is not None and not force:
        if now - _detect_cache["at"] > _DETECT_TTL and not _detect_lock.locked():
            async def _refresh():
                async with _detect_lock:
                    try:
                        _detect_cache["value"] = await _detect_now()
                        _detect_cache["at"] = _time.time()
                    except Exception:
                        pass
            _asyncio.ensure_future(_refresh())
        return cached
    async with _detect_lock:
        if _detect_cache["value"] is not None and not force:
            return _detect_cache["value"]
        _detect_cache["value"] = await _detect_now()
        _detect_cache["at"] = _time.time()
        return _detect_cache["value"]


async def resolve_backend(agent: AgentConfig) -> Backend:
    """Pick a backend instance for this agent, honouring `backend: auto`."""
    if agent.backend in ("claude", "ollama"):
        b = ALL_BACKENDS[agent.backend]
        ok, reason = await b.is_available()
        if not ok:
            raise RuntimeError(f"agent {agent.name} wants backend '{agent.backend}' but: {reason}")
        return b

    # auto: prefer claude if available, else ollama
    status = await detect()
    if status["claude"]["available"]:
        return ALL_BACKENDS["claude"]
    if status["ollama"]["available"]:
        return ALL_BACKENDS["ollama"]
    raise RuntimeError(
        "No backend available. Install Claude Code (`claude` CLI) or start Ollama (localhost:11434)."
    )
