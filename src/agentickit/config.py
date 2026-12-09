"""Load agent configs from disk."""
from __future__ import annotations

from pathlib import Path

import yaml

from .models import AgentConfig


def find_agents_dir(start: Path | None = None) -> Path:
    """Walk up from CWD to find .agentickit/agents/. Fall back to ~/.agentickit/agents."""
    start = start or Path.cwd()
    for parent in [start, *start.parents]:
        candidate = parent / ".agentickit" / "agents"
        if candidate.is_dir():
            return candidate
    home = Path.home() / ".agentickit" / "agents"
    home.mkdir(parents=True, exist_ok=True)
    return home


def load_agents(agents_dir: Path | None = None) -> dict[str, AgentConfig]:
    agents_dir = agents_dir or find_agents_dir()
    out: dict[str, AgentConfig] = {}
    if not agents_dir.is_dir():
        return out
    for f in sorted(agents_dir.glob("*.yaml")) + sorted(agents_dir.glob("*.yml")):
        try:
            raw = yaml.safe_load(f.read_text())
            cfg = AgentConfig.model_validate(raw)
            out[cfg.name] = cfg
        except Exception as e:
            print(f"[AgenticKit] skipping {f}: {e}")
    return out
