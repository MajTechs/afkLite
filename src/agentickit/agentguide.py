"""v0.80.57 the guide for an agent that plans work for an afkLite project — a Claude chat, another Claude Code session,
any assistant that writes tickets. `afk guide` prints it with this project's facts (ticket prefix, epics, modules, checks,
branch, tiers); the kit's MCP server has it as the `kit_guide` tool; docs/agent-guide.md is the same text without them.

Why: tickets written outside the kit cost the most when they can't finish alone (a person's step, a missing key, data
outside the project, a wait for a quota), when they're too big for one session, or when they ask for the heavy tier for
no reason. The guide says how the kit spends tokens so the writer can avoid that.
"""
from __future__ import annotations

import re
from pathlib import Path

GUIDE = """# Working with afkLite — a guide for the agent that writes the tickets

Give this to the assistant that plans work and writes tickets for an afkLite project (a Claude chat, a Claude Code
session, any agent). It says how the kit runs a ticket, how to write one it can finish alone, and what costs tokens.

## How the kit runs a ticket

- Tickets live in `BACKLOG.md` in the project root. Add them there, or with the kit's MCP tool `create_ticket`
  (`claude mcp add agentickit -- afk mcp`), or on the dashboard (**+ new task**), or `afk bug` for a bug.
- For each ticket the kit makes a fresh branch and worktree. In **standard** mode (the default) one session builds the
  ticket (Sonnet, with the strong model as its advisor where the model supports it); in **strong** mode the strong model
  builds it alone. Then the kit proves the work itself — no tests weakened, no files outside the plan, the project's
  checks — sends a failure back once, adds a security check when the change needs one, and merges into the integration
  branch only when everything passes. It never pushes. (The legacy **kit** mode runs staged sessions instead:
  architect → coder → reviewers → QA.)
- **The ticket is the whole prompt.** Every session reads it, and nobody can ask you a question mid-run. A missing fact
  means a guess, a wrong guess means rework, and a question means the ticket stops and waits on the owner's NEEDS YOU list.
- Statuses on the board: `todo`, `in_progress`, `handoff` (continues where it stopped), `blocked` (waits for the owner),
  `done`. Don't edit a ticket while it's `in_progress`. To run a blocked ticket again, set it back to `todo`.

## The format (the kit parses it exactly)

```
## E7 — <epic name>
- E7-T1 | todo | P1 | <title> | deps: -
  <detail lines, indented two spaces — never start one with "- "; use "• " for bullets>
  module: <name>                      (only when the project has modules)
  kind: feature|bug|chore|docs|refactor
  tier: light|standard|full           (optional — leave it out unless you have a reason, see Tiers)
```

- **Title:** one line, 80 characters or less, imperative, one outcome (`Fix discount codes ignored at checkout`).
- **Detail, in this order:** why (for a bug: the real input and the wrong result) · the rules with real values ·
  2–5 acceptance lines, each checkable true/false (`• SAVE10 on a 20.00 cart charges 18.00`) · files if you know them ·
  out of scope · how to check it (a test command, or the steps and the expected screen).
- **No vague words** ("improve", "polish", "clean up") without a measurable target. Write the numbers. Quote errors exactly.
- `deps:` lists tickets that must be `done` first. The order in the file is the priority order.

## Size

One ticket = one outcome = one build session (under about an hour of agent work). More than ~5 acceptance lines, or two
unrelated outcomes → split it and chain the parts with `deps:`. A long session costs more per step the longer it runs
(every step re-reads everything so far), so two small tickets are cheaper than one big one.

## Tiers — leave them out unless you have a reason

- No `tier:` line → **standard**, and the kit's router may move it to light or full from the ticket text (risky words,
  size, a failed earlier run). This is the right choice for most tickets.
- `tier: light` — docs, copy, config, a small isolated change.
- `tier: full` — only for real risk: auth, payments, migrations, security-sensitive paths, data loss. In standard
  mode the tier sets the thinking effort (light low, standard medium, full high) unless the project sets one effort
  for every ticket; in the legacy kit mode full brings the heaviest models on every stage, several times the cost.

## Write tickets the kit can finish alone

Most wasted spend comes from runs that can't finish, hit the wall and hand off — again and again. Before writing a
ticket, check that everything it needs exists **now**:

- **No steps for a person inside a ticket.** Labelling data, recording footage, signing in, approving, buying, testing on
  a phone — list these for the owner instead, and write the follow-up ticket with `deps:` (or after it's done).
- **Secrets:** name the variable (`GEMINI_API_KEY`) — never the value. It must already be in `.agentickit/secrets.env`.
- **Data and files:** in the repository, or a path that exists on the PC now. Not "once access to … is granted".
- **No waiting** for a time, a quota reset, an overnight job or another process. Write the ticket when the wait is over.
- The kit checks this before it starts a ticket and holds the ones that wait for a person, a secret, a missing folder,
  a time or a quota — but a held ticket still waits for the owner; better not to write it that way.

## Long jobs, builds and screenshots

- A job that runs for minutes (a long test, a batch, an export): say so and how long it takes. The agent runs it in the
  background and waits with `afk wait` in one call — tell it which line in the log means "done" if it's not obvious.
- Screenshots: say what to look for, so the agent looks once.
- Give the test command if it isn't the project's usual one.

## Don't

- Don't put secrets, personal data or customer data in a ticket.
- Don't ask the agents to skip checks or reviews, push, merge by hand, or edit the kit's own files
  (`.claude/hooks/`, `.agentickit/`).
- Don't write epics as one ticket. Don't restate the whole project in each ticket — say what's different.
- Don't re-add a ticket that is `blocked`: read why (its card on the dashboard) and fix the cause, or set it back to `todo`.
"""


def _facts(w: Path) -> list[str]:
    """This project's facts, for the head of the guide (best-effort: each line is skipped when it can't be read)."""
    w = Path(w)
    out = [f"- Project folder: `{w.name}`"]
    try:
        from .backlog import load_backlog
        bl = load_backlog(w / "BACKLOG.md")
        ids = [t.id for t in bl.tickets if not getattr(t, "derived", False)]
        if ids:
            top: dict[str, tuple[tuple, str]] = {}
            for i in ids:   # each prefix with its highest id (E2-T10 > E2-T9 > E1-T30: every number counts, in order)
                m = re.match(r"([A-Za-z]+)", i)
                n = tuple(int(x) for x in re.findall(r"\d+", i))
                if m and n and (m.group(1) not in top or n > top[m.group(1)][0]):
                    top[m.group(1)] = (n, i)
            order = sorted(top.items(), key=lambda kv: -sum(1 for i in ids if i.startswith(kv[0])))
            out.append(f"- Ticket ids: " + ", ".join(f"{p} (highest `{v[1]}`)" for p, v in order)
                       + f"; {len(ids)} on the board, {sum(1 for t in bl.tickets if t.status == 'done')} done")
        epics = [t for t in bl.tickets if getattr(t, "derived", False)]
        if epics:
            out.append("- Epics: " + "; ".join(f"`{e.id}` {e.title[:50]}" for e in epics[-8:]))
        mods = sorted({t.module for t in bl.tickets if t.module})
        if mods:
            out.append("- Modules in use: " + ", ".join(f"`{m}`" for m in mods[:20]))
    except Exception:
        pass
    try:
        from .config_file import checks_settings
        ck = checks_settings(w)["pre_merge"]
        if ck:
            out.append("- Checks before every merge: " + "; ".join(f"`{c.get('name')}` (`{str(c.get('cmd') or '')[:70]}`)" for c in ck[:6]))
    except Exception:
        pass
    try:
        from .branches import integration_branch
        b = integration_branch(w, "")
        if b:
            out.append(f"- Integration branch: `{b}`")
    except Exception:
        pass
    try:
        from . import pipeline
        ps = pipeline.settings(w)
        mode = ps.get("profile") if ps.get("mode") == "core" else ps.get("mode")
        out.append(f"- Who builds: `{mode}`" + (" (one session, the kit's checks)" if mode in ("standard", "strong") else ""))
    except Exception:
        pass
    try:
        from .config_file import router_settings
        rs = router_settings(w)
        out.append(f"- Router: `{rs['mode']}` (no `tier:` line = standard" + (", moved by the router" if rs["mode"] == "auto" else "") + ")")
    except Exception:
        pass
    try:
        from . import features
        if features.on(w, "readiness"):
            out.append("- Ready check: on (tickets that wait for a person, a secret, a missing folder, a time or a quota are held)")
    except Exception:
        pass
    if (w / ".agentickit" / "modules.yaml").exists():
        out.append("- This project uses modules: every ticket needs a `module:` line (see `.agentickit/modules.yaml`)")
    return out


def text(w: Path | None = None) -> str:
    """The guide; with a project folder, its facts go first."""
    if w is None:
        return GUIDE
    facts = _facts(Path(w))
    return GUIDE.replace("## How the kit runs a ticket", "## This project\n\n" + "\n".join(facts) + "\n\n## How the kit runs a ticket", 1)
