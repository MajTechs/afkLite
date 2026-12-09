"""Where the bundled templates live, for every way the package can be installed.

- editable / source checkout:  <repo>/claude_templates and <repo>/.agentickit/agents
- wheel (pip / pipx):          agentickit/claude_templates and agentickit/starter_agents inside the package
                               (hatch force-include), with the old shared-data location as a fallback
"""
from __future__ import annotations

import sys
from pathlib import Path

_PKG = Path(__file__).resolve().parent
_REPO = _PKG.parent.parent          # src/agentickit → src → repo root (source checkouts only)


def _first(*cands: Path) -> Path:
    for c in cands:
        if c.is_dir():
            return c
    return cands[0]


def templates_dir() -> Path:
    """claude_templates/: MANAGER.md, BOOTSTRAP.md, agents/, hooks/, skills/, wiki/, epics/, commands/."""
    return _first(_PKG / "claude_templates", _REPO / "claude_templates",
                  Path(sys.prefix) / "agentickit" / "claude_templates")


def starter_agents_dir() -> Path:
    """The YAML agent definitions `afk init` copies into a project's .agentickit/agents/."""
    return _first(_PKG / "starter" / "agents", _REPO / ".agentickit" / "agents",
                  _PKG / "starter_agents", Path(sys.prefix) / "agentickit" / "starter_agents")
