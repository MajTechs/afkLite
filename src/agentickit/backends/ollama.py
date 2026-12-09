"""Ollama backend - HTTP chat with a local tool-use loop.

Requires Ollama running on localhost:11434 and a model that supports tool
calling (llama3.1:8b+, qwen2.5:7b+, mistral-nemo, etc.).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from ..models import AgentConfig, AgentResult, Event, EventType
from .base import EventEmitter


OLLAMA_URL = "http://localhost:11434"


# --- built-in tool implementations (run locally, not by the model) ---

def _tool_read_file(path: str, cwd: str | None = None) -> str:
    base = Path(cwd) if cwd else Path.cwd()
    target = (base / path).resolve()
    if not str(target).startswith(str(base.resolve())):
        return "error: path escape detected"
    try:
        return target.read_text()[:20_000]
    except Exception as e:
        return f"error: {e}"


def _tool_grep(pattern: str, path: str = ".", cwd: str | None = None) -> str:
    import re
    base = Path(cwd) if cwd else Path.cwd()
    root = (base / path).resolve()
    if not str(root).startswith(str(base.resolve())):
        return "error: path escape detected"
    hits = []
    try:
        pat = re.compile(pattern)
    except re.error as e:
        return f"invalid regex: {e}"
    for p in root.rglob("*"):
        if p.is_file() and p.stat().st_size < 500_000:
            try:
                for i, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                    if pat.search(line):
                        hits.append(f"{p.relative_to(base)}:{i}: {line[:200]}")
                        if len(hits) >= 100:
                            return "\n".join(hits) + "\n(truncated)"
            except Exception:
                continue
    return "\n".join(hits) or "(no matches)"


TOOL_IMPLS = {
    "read_file": _tool_read_file,
    "grep": _tool_grep,
}


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a file (max 20KB returned).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search for a regex pattern across files in a directory (recursive).",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "description": "directory to search, default '.'"},
                },
                "required": ["pattern"],
            },
        },
    },
]


class OllamaBackend:
    name = "ollama"

    async def is_available(self) -> tuple[bool, str]:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.get(f"{OLLAMA_URL}/api/tags")
                if r.status_code == 200:
                    models = [m["name"] for m in r.json().get("models", [])]
                    return True, f"ollama available, {len(models)} model(s)"
                return False, f"ollama responded with {r.status_code}"
        except Exception as e:
            return False, f"ollama unreachable: {e}"

    async def run(
        self,
        agent: AgentConfig,
        prompt: str,
        *,
        task_id: str,
        emit: EventEmitter,
        cwd: str | None = None,
    ) -> AgentResult:
        model = agent.model or "llama3.1:8b"
        # Filter tool schemas to ones the agent is allowed to use
        allowed_tools = set(agent.tools) if agent.tools else {t["function"]["name"] for t in TOOL_SCHEMAS}
        tools = [t for t in TOOL_SCHEMAS if t["function"]["name"] in allowed_tools]

        messages = [
            {"role": "system", "content": agent.system_prompt},
            {"role": "user", "content": prompt},
        ]

        tool_calls_log: list[dict] = []
        final_text = ""

        async with httpx.AsyncClient(timeout=agent.timeout_seconds) as client:
            for _round in range(10):  # cap loop depth
                body = {"model": model, "messages": messages, "tools": tools, "stream": False}
                r = await client.post(f"{OLLAMA_URL}/api/chat", json=body)
                if r.status_code != 200:
                    return AgentResult(output="", error=f"ollama {r.status_code}: {r.text[:500]}")
                data = r.json()
                msg = data.get("message", {})
                messages.append(msg)

                calls = msg.get("tool_calls") or []
                if not calls:
                    final_text = msg.get("content", "")
                    break

                # Execute each tool call locally and feed the result back
                for call in calls:
                    fn = call.get("function", {})
                    tname = fn.get("name")
                    targs = fn.get("arguments", {}) or {}
                    if isinstance(targs, str):
                        try:
                            targs = json.loads(targs)
                        except Exception:
                            targs = {}
                    tool_calls_log.append({"name": tname, "input": targs})
                    await _emit(emit, Event(
                        task_id=task_id, agent=agent.name, type=EventType.tool_called,
                        data={"tool": tname, "input": targs},
                    ))

                    impl = TOOL_IMPLS.get(tname)
                    if not impl:
                        result = f"error: unknown tool {tname}"
                    else:
                        try:
                            result = await asyncio.to_thread(impl, **targs, cwd=cwd) if "cwd" not in targs else await asyncio.to_thread(impl, **targs)
                        except TypeError:
                            try:
                                result = await asyncio.to_thread(impl, **targs)
                            except Exception as e:
                                result = f"error: {e}"
                        except Exception as e:
                            result = f"error: {e}"

                    preview = result[:300] + ("…" if len(result) > 300 else "")
                    await _emit(emit, Event(
                        task_id=task_id, agent=agent.name, type=EventType.tool_result,
                        data={"tool": tname, "result_preview": preview},
                    ))
                    messages.append({"role": "tool", "content": result})

        return AgentResult(output=final_text.strip(), tool_calls=tool_calls_log)


async def _emit(emit: EventEmitter, event: Event) -> None:
    r = emit(event)
    if asyncio.iscoroutine(r):
        await r
