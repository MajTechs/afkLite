"""Claude backend - shells out to `claude` CLI (Claude Code).

Uses Claude Code's headless mode so execution bills against the user's Max
subscription rather than requiring a separate API key. Requires:
  - `claude` CLI installed and on PATH
  - User logged in via `claude /login`
"""
from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime, timezone

from ..models import AgentConfig, AgentResult, Event, EventType
from .base import EventEmitter


class ClaudeBackend:
    name = "claude"

    async def is_available(self) -> tuple[bool, str]:
        if shutil.which("claude") is None:
            return False, "`claude` CLI not found on PATH. Install from https://docs.claude.com/en/docs/claude-code"
        # We can't easily verify login without invoking; trust that install + login == ready.
        return True, "claude CLI available"

    async def run(
        self,
        agent: AgentConfig,
        prompt: str,
        *,
        task_id: str,
        emit: EventEmitter,
        cwd: str | None = None,
    ) -> AgentResult:
        # Build command. --output-format stream-json streams tool uses as NDJSON.
        cmd = [
            "claude",
            "-p", prompt,
            "--append-system-prompt", agent.system_prompt,
            "--output-format", "stream-json",
            "--verbose",
        ]
        if agent.model:
            cmd += ["--model", agent.model]
        if agent.tools:
            cmd += ["--allowed-tools", ",".join(agent.tools)]

        await _emit(emit, Event(
            task_id=task_id, agent=agent.name, type=EventType.agent_thought,
            data={"msg": f"invoking claude: model={agent.model or 'default'} tools={agent.tools}"},
        ))

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )

        collected_output: list[str] = []
        tool_calls: list[dict] = []

        assert proc.stdout is not None
        try:
            async for line in proc.stdout:
                line = line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                await _handle_stream_event(evt, agent.name, task_id, emit, collected_output, tool_calls)
        except asyncio.CancelledError:
            proc.kill()
            raise

        rc = await asyncio.wait_for(proc.wait(), timeout=agent.timeout_seconds)
        stderr = (await proc.stderr.read()).decode("utf-8", errors="replace") if proc.stderr else ""

        if rc != 0:
            return AgentResult(
                output="",
                tool_calls=tool_calls,
                error=f"claude exited {rc}: {stderr[:500]}",
            )

        return AgentResult(
            output="\n".join(collected_output).strip(),
            tool_calls=tool_calls,
        )


async def _handle_stream_event(
    evt: dict,
    agent_name: str,
    task_id: str,
    emit: EventEmitter,
    collected_output: list[str],
    tool_calls: list[dict],
) -> None:
    """Parse one line of Claude Code's stream-json output and emit our events."""
    evt_type = evt.get("type")
    # Claude Code emits messages like {"type":"assistant","message":{"content":[...]}}
    if evt_type == "assistant":
        content = evt.get("message", {}).get("content", [])
        for block in content:
            bt = block.get("type")
            if bt == "text":
                collected_output.append(block.get("text", ""))
            elif bt == "tool_use":
                tool_name = block.get("name", "?")
                tool_input = block.get("input", {})
                tool_calls.append({"name": tool_name, "input": tool_input})
                await _emit(emit, Event(
                    task_id=task_id, agent=agent_name, type=EventType.tool_called,
                    data={"tool": tool_name, "input": _truncate(tool_input)},
                ))
    elif evt_type == "user":
        # tool_result messages
        content = evt.get("message", {}).get("content", [])
        for block in content:
            if block.get("type") == "tool_result":
                await _emit(emit, Event(
                    task_id=task_id, agent=agent_name, type=EventType.tool_result,
                    data={"result_preview": _truncate(block.get("content", ""))},
                ))


def _truncate(x, limit: int = 300):
    s = x if isinstance(x, str) else json.dumps(x, default=str)
    return s if len(s) <= limit else s[:limit] + "…"


async def _emit(emit: EventEmitter, event: Event) -> None:
    r = emit(event)
    if asyncio.iscoroutine(r):
        await r
