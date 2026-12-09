"""v0.60 feature registry: every non-core feature is a switchable plugin, and belongs to a tier.

`features:` in `.agentickit/config.yaml` turns a feature off (`governance: false`). Off means: its routes are not
registered (404), its background loops never start, its hooks do nothing, its dashboard nav, panels and settings
are hidden. Nothing in core imports a feature's module when it is off. Everything defaults to on, so an existing
project changes nothing until the owner flips a switch. A change takes effect at the next daemon start (loops and
routes are registered at boot); the Settings page says so.

Tiers are for the strip-build and for paid plans later: core (free), pro, team. `afk strip --out DIR` copies the kit
without the features outside the kept tiers and lists any trace left. Core reaches features only through ext.py. A feature's `files`, `tests` and `strings`
are what the strip removes and checks; `settings` are its config.yaml sections, hidden when it is off.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

TIERS = ("core", "pro", "team")


@dataclass(frozen=True)
class Feature:
    id: str
    label: str
    tier: str
    blurb: str
    routes: tuple = ()          # route path prefixes this feature owns (for the 404 gate and the strip check)
    files: tuple = ()           # modules under src/agentickit/ it owns outright (removed by the strip)
    settings: tuple = ()        # config.yaml sections / keys it owns (hidden in Settings when off)
    nav: tuple = ()             # dashboard nav / dock ids it owns (hidden when off)
    needs: tuple = ()           # features it depends on (turning the parent off turns it off)


FEATURES: tuple[Feature, ...] = (
    Feature("brain", "Brain", "core", "The project vault: notes, index, context pack, access log, brain page.",
            routes=("/api/brain",), nav=("brain",)),
    Feature("lean_context", "Lean context", "core", "Fewer tokens per run, no model call: long test and build output cut to its failures; "
            "re-reads of an unchanged file counted (or refused).", settings=("lean",)),
    Feature("readiness", "Ready check", "core", "Before auto-continue starts a ticket: does it need you first (a person's action, a "
            "secret, a folder outside the project, a time or quota)? Rules, then Haiku when unclear; not ready → parked with a card.",
            routes=("/api/readiness",), files=("readiness.py",), settings=("readiness",)),
    Feature("proof", "Proof of tests", "core", "No model call: the acceptance tests come first and must fail before the "
            "change (contract), and operators flipped in the new code must make a test fail (mutation check). Weak tests "
            "go back to the coder once, then show as an amber row at the merge gate.",
            routes=("/api/proof",), files=("proof.py",), settings=("proof",)),
    Feature("core_v2", "Builder (standard / strong)", "core", "Runs pipeline.mode standard and strong: one builder "
            "session per ticket (standard: Sonnet with the strong model as advisor; strong: the strong model alone), the "
            "kit proves the result without a model (checks, no tests weakened, files outside the plan), failures go back "
            "once, a security check when one is required. Off: tickets run the older lean flow.",
            routes=("/api/spec",), settings=("core",)),
    Feature("suppression_guard", "Suppression guard", "core", "No model: new lint or type suppressions (noqa, ts-ignore, "
            "eslint-disable, nolint…) and comments that excuse a quick fix (for now, temporary, hack, TODO) in a branch's "
            "added lines → an amber row at the merge gate (checks.suppressions: warn / block / off).",
            routes=("/api/suppressions",), settings=("checks.suppressions",)),
    Feature("needs_triage", "Needs-you triage", "core", "No model: the same question on several tickets becomes one group "
            "answered once (never security, secrets, access, deleting or spending); open cards ordered by how many tickets "
            "an answer unblocks.", routes=("/api/needs/group",)),
    Feature("attention", "Attention metric", "core", "Your touches (answers, hand approvals, handoff approvals) per merged "
            "ticket over the last 7 days, with the trend: the number to push down.", routes=("/api/attention",)),
    Feature("needs_inbox", "Needs-you inbox", "core", "The focus view's right column as one inbox: one count, merges to "
            "approve, decisions (short choices, answered in place, 'later' folds one away) and notices folded; toasts "
            "kept clear of it. Off: the focus view lists the first questions and opens the side panel."),
    Feature("tiered_checks", "Tiered checks", "core","Checks marked `when: after_merge` run on the integration branch after "
            "several merges or when the queue is idle, not before every merge (full-tier tickets still run them). Red: "
            "auto-continue holds, the kit finds the merge that broke it and asks you with a drafted bug ticket.",
            routes=("/api/checks/after-merge",), files=("tiered.py",), settings=("checks.after_merge",)),
    Feature("assistant", "Kit assistant", "core", "Ask the kit in plain words (dashboard chat or `afk chat`): tickets, status, reports, "
            "the queue, settings. Every change waits for your confirm; merges and security questions stay on their cards.",
            routes=("/api/assistant", "/api/mcp/assistant"), settings=("assistant",)),
    Feature("reports", "Reports", "core", "A short report while you're away — done, not done, issues, errors, what needs you, alerts — "
            "when and where you choose.", routes=("/api/reports",), settings=("reports",)),
    Feature("cli_agents", "CLI agents", "core", "Run pipeline roles on another vendor's coding-agent CLI (Cursor, OpenAI Codex) "
            "with that tool's plan.", routes=("/api/cli-agents",), settings=("cli_agents",)),
    Feature("kit_update", "One-click kit update", "core", "A badge when a newer kit is out, and an update that waits for idle, "
            "backs up, restarts and rolls back if needed.", routes=("/api/kit/update",), settings=("kit_update",)),
    Feature("projdocs", "Docs → plan", "core", "Your documents (BRD, PRD, specs; md, pdf, docx) become a backlog you review first; their questions go to NEEDS YOU.",
            routes=("/api/setup",), files=("projdocs.py",), settings=("setup",)),
    Feature("learnings", "Learnings", "pro", "Agents' lessons: routine ones filed on their own, critical ones wait for you, weekly check, area-scoped briefs.",
            routes=("/api/brain/learnings", "/api/brain/conflict", "/api/brain/evolve", "/api/audit", "/api/kit-issues"), files=("lessons.py", "learnstore.py", "tension.py", "curate.py", "skillaudit.py", "kitissues.py"),
            settings=("brain.learnings", "brain.learnings_gate", "brain.verify_after", "brain.promote_per_week", "brain.auto_accept",
                      "brain.auto_accept_per_week", "brain.auto_expire_days", "brain.learn_age_days", "brain.learnings_view", "brain.learnings_budget_tokens", "brain.learn_check",
                      "librarian.dream", "librarian.dream_every_days"),
            needs=("brain",)),
    Feature("extensions", "Skills and extensions", "pro", "Settings → Skills & MCP: use and overrides per stage, adding skills / servers (staged, scanned, reviewed), learnings evolved into skills.",
            routes=("/api/extensions", "/api/skills"), files=("extensions.py",), settings=("skills",), nav=("skills",)),   # v0.62: skills.py (the installer) is core
    Feature("intake", "Ticket import", "pro", "Issues from GitHub (and more platforms later) become tickets, text fenced as untrusted.",
            routes=("/api/intake",), files=("intake.py",), settings=("intake",)),
    Feature("coordinator", "PC-wide coordinator", "pro", "Several projects on one PC: a cap on runs at once across all of them and a priority order (PROJECTS page).",
            routes=("/api/coord",), files=("coord.py",), nav=("projects",)),
)
BY_ID = {f.id: f for f in FEATURES}


def _cfg(w: Path | None) -> dict:
    if w is None:
        return {}
    try:
        from .config_file import load_config
        f = load_config(Path(w)).get("features") or {}
        return f if isinstance(f, dict) else {}
    except Exception:
        return {}


def enabled_map(w: Path | None) -> dict[str, bool]:
    """{feature id: on?} — a feature whose `needs` parent is off is off too."""
    cfg = _cfg(w)
    out = {}
    for f in FEATURES:
        v = cfg.get(f.id, True)
        out[f.id] = v if isinstance(v, bool) else str(v).strip().lower() not in ("0", "false", "off", "no")
    changed = True
    while changed:
        changed = False
        for f in FEATURES:
            if out[f.id] and any(not out.get(n, True) for n in f.needs):
                out[f.id] = False; changed = True
    return out


def on(w: Path | None, fid: str) -> bool:
    """Is a feature on? Unknown ids are on (core is never switchable)."""
    if fid not in BY_ID:
        return True
    return enabled_map(w)[fid]


def set_on(w: Path, fid: str, value: bool) -> dict:
    if fid not in BY_ID:
        raise ValueError(f"unknown feature: {fid}")
    from .config_file import set_section_option
    set_section_option(Path(w), "features", fid, bool(value))
    return status(w)


def status(w: Path | None) -> dict:
    m = enabled_map(w)
    return {"features": [{"id": f.id, "label": f.label, "tier": f.tier, "blurb": f.blurb, "on": m[f.id], "nav": list(f.nav),
                          "settings": list(f.settings), "needs": list(f.needs), "configured": f.id in _cfg(w)} for f in FEATURES],
            "tiers": list(TIERS)}


def route_blocked(w: Path | None, path: str) -> str:
    """The id of the OFF feature that owns this route path, else ''. Longest prefix wins (learnings before brain)."""
    m = enabled_map(w)
    best = ""
    best_len = -1
    for f in FEATURES:
        for r in f.routes:
            if (path == r or path.startswith(r + "/") or path.startswith(r + "?")) and len(r) > best_len:
                best, best_len = (f.id if not m[f.id] else ""), len(r)
    return best


def hidden_settings(w: Path | None) -> list[str]:
    m = enabled_map(w)
    return [s for f in FEATURES if not m[f.id] for s in f.settings]
