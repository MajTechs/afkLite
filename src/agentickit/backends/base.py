"""Backend protocol - every runtime implements this."""
from __future__ import annotations

from typing import Protocol, Callable, Awaitable

from ..models import AgentConfig, AgentResult, Event


EventEmitter = Callable[[Event], Awaitable[None] | None]


class Backend(Protocol):
    name: str

    async def is_available(self) -> tuple[bool, str]:
        """(available, reason)."""
        ...

    async def run(
        self,
        agent: AgentConfig,
        prompt: str,
        *,
        task_id: str,
        emit: EventEmitter,
        cwd: str | None = None,
    ) -> AgentResult:
        """Run an agent and return its result. Emit events along the way."""
        ...
