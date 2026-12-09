"""Daemon state holder (v0.21.1).

Until v0.21 this module was the LangGraph runner (pipeline + supervisor graphs, YAML
`on_complete` handoff rules, manual approval stops, `checkpoints.db`). Every run since v0.17 has
gone through `native.py` — one fresh `claude -p` per ticket run, stages as subagents, HANDOFF via
slice state + the Resume block — so the graph half was removed together with the langgraph /
langchain / aiosqlite dependencies. What the rest of the daemon still needs from "the orchestrator"
is only this: the working directory, the loaded config, the agent definitions, and reload hooks.

Legacy entry points (`POST /api/tasks` without `native: true`, `/approve`, `afk run|plan|retro`,
schedules without `native: true`) now run natively; see README v0.21.1.
"""
from __future__ import annotations

from pathlib import Path

from .config import load_agents
from .config_file import load_config
from .events import EventLog


class Orchestrator:
    def __init__(self, log: EventLog, workdir: Path | None = None):
        self.log = log
        self.workdir = workdir or Path.cwd()
        self.backlog_path = self.workdir / "BACKLOG.md"
        self.agents = load_agents()
        self.config = load_config(self.workdir)

    async def start(self) -> None:
        """Nothing to open any more (no checkpoint store)."""

    async def stop(self) -> None:
        """Nothing to cancel any more (native runs are owned by NativeRunner)."""

    def reload_agents(self) -> None:
        self.agents = load_agents()

    def reload_config(self) -> None:
        self.config = load_config(self.workdir)

    def specialists(self) -> dict[str, dict]:
        return {n: {"description": a.description, "parallel_safe": a.parallel_safe}
                for n, a in self.agents.items() if a.kind == "specialist"}
