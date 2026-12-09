"""Skills & MCP services (see ext.py)."""
from __future__ import annotations

FEATURE = "extensions"


def _overrides(w, role, ticket_text=""):
    """Claude Code `skillOverrides` for a run (a stage gets its role's set)."""
    from ...extensions import overrides_for_run, stage_overrides
    return stage_overrides(w, role, ticket_text) if role else overrides_for_run(w)


SERVICES = {"skills.overrides": _overrides}


# Settings → fields this feature owns: (the core field it follows, the field)
SETTINGS = [
    ("diagnosis.model",
     dict(path="skills.auto_install", tab="skills", kind="bool", default=True,
          label="Install skills that fit this project",
          hint="On init and `afk agents sync`: the kit's own skills plus vendored ones matching the detected stack (web, react, react-native, flutter, dart, mcp, perf). Your edits are never overwritten.",
          help="Re-syncing replaces a skill file only when you haven't changed it since install; otherwise the new version goes beside it as *.agentickit-new.")),
    ("skills.auto_install",
     dict(path="skills.update_check", tab="skills", kind="select", default="weekly", choices=["off", "daily", "weekly"],
          label="Check upstream for skill updates",
          hint="Read-only GitHub requests for the vendored skills (Superpowers, Anthropic, Vercel, Flutter). New versions show here with a diff; nothing changes until you apply one.")),
    ("skills.update_check",
     dict(path="skills.per_stage", tab="skills", kind="bool", default=True,
          label="Each stage loads only the skills its role needs",
          hint="A stage session lists the rest by name only (it can still load one by name): the coder keeps build/test/debug skills and the stack's vendored ones, reviewers keep review skills, the architect keeps planning skills — plus any skill the ticket's text matches. Your own name-only / off settings always apply.")),
    ("skills.per_stage",
     dict(path="skills.extra", tab="skills", kind="list", default=[],
          label="Always install these skills", hint="Names from the catalog, comma-separated — e.g. a stack the detector missed.", example="frontend-design, webapp-testing")),
    ("skills.extra",
     dict(path="skills.exclude", tab="skills", kind="list", default=[],
          label="Never install these skills", hint="Names from the catalog, comma-separated.", example="mcp-builder")),
]
TABS = [("checks",
    ("skills", "Skills & MCP", "What the agents load and what they actually use. Every listed skill costs tokens on every turn: "
               "the verdicts show which ones earn it, and name-only / off cut the rest without deleting anything. Add skills "
               "(folder, git, zip) and MCP servers (JSON) — each is scanned and can be reviewed by Haiku before it installs; "
               "high risk stays out until you approve it. Vendored skills keep their licences and are pinned."))]
