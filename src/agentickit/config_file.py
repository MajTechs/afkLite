"""Project config: .agentickit/config.yaml + .agentickit/modules.yaml."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml

DEFAULTS = {
    # v0.17: the Claude plan's own usage windows (5 h / 7 d / per-model) read from the Claude Code login.
    "plan": {"auto_pause": True, "pause_pct": 95, "alert_pct": 60,
             "session_margin_pct": 8,   # v0.80.70 the 5-hour window stops NEW tickets this far below pause_pct
             # v0.52 quota scheduler (warn | on | off): keep reserve_pct of the weekly window, full-tier tickets wait past full_tier_pct
             "schedule": "warn", "reserve_pct": 20, "full_tier_pct": 80},
    # v0.18: one-line "what is it doing" per live run from the local Ollama model ($0, never leaves the machine).
    "summaries": {"enabled": True, "model": "", "interval_s": 120},
    # v0.20 (#2): prompt-cache policy — subagent TTL env (if Claude Code honours it) and the idle warning threshold.
    "cache": {"subagent_ttl": "1h", "warn_pct": 80},
    # v0.20 (#11): sleep-time librarian — regenerates wiki/system pages while the fleet is idle (local model for digests).
    # v0.47 idle automations (automations.py): opt-in, at the cron time you set (local), only when no ticket runs;
    # each writes a report with ≤ 5 proposed tickets and changes no code
    "automations": {"idle_only": True,
                    "architecture_scan": {"enabled": False, "cron": "30 2 * * 0", "model": "sonnet"},
                    "dependency_audit": {"enabled": False, "cron": "30 2 * * 3", "model": "sonnet"},
                    "dead_code": {"enabled": False, "cron": "30 2 1 * *", "model": "sonnet"}},
    # v0.46 policies (policy.py): never_touch = globs agents may not edit; human_merge = globs whose changes always
    # wait for your merge; day_usd / ticket_usd = no new start past these ($, 0 = off)
    "policy": {"never_touch": [], "human_merge": [], "day_usd": 0.0, "ticket_usd": 0.0},
    "digest": {"time": "08:30", "notify": False},                     # v0.53 morning digest ("" = off)
    # v0.43: dream = propose consolidation on a brain/dream-<date> branch (never your branch), every dream_every_days
    "librarian": {"enabled": True, "model": "", "every_s": 600, "dream": False, "dream_every_days": 7},
    # v0.21 router: tier suggestion (shadow = show only; auto = apply when no `tier:` line), per-role
    # effort from .agentickit/models.json, and the escalation ladder (2nd handoff / failed check).
    "router": {"mode": "auto", "effort": True, "escalation": True},   # v0.80.57 auto (was shadow: suggestions were only logged)
    # v0.21: Claude Code launch hygiene — only the project's own .mcp.json servers ride into a run.
    "claude": {"strict_mcp": True, "user_settings": False, "static_prompt": True, "stage_cache_ttl": "5m"},
    "budget": {
        "enabled": False,
        "max_agent_runs_per_5h": 60,
        # UPGRADES §56.4 runaway ceiling (from the tier's median run cost).
        # v0.22: ON by default — with it off, a looping run had no ceiling and no --max-budget-usd.
        "run_ceiling": {"enabled": True, "warn_mult": 1.5, "hard_mult": 3.5,
                        "floor_usd": 5.0, "max_turns": 0},
        # v0.20 (#3): also pass Claude Code --max-budget-usd (hard ceiling × 1.15) so the CLI stops itself.
        "native_backstop": True,
    },
    # UPGRADES §56.1/§56.2: extra env vars passed to every `claude -p` run (and subagents).
    # e.g. CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL: 1h, CLAUDE_CODE_AUTO_COMPACT_WINDOW: 300000.
    "claude_env": {},
    # UPGRADES §56.9: glob -> fast command map, run by the post-edit hook on matching edits.
    "post_edit": [],
    # v0.11 ③: model endpoint (gateway via Claude Code — Claude-family models only).
    #   provider: anthropic | bedrock | vertex | litellm | custom
    #   base_url: the gateway / custom endpoint (empty = Anthropic default)
    #   auth_token_env: name of the key in .agentickit/secrets.env holding the bearer token
    #   models: role -> {full,standard,light} model ids (mirrors models.json; dashboard-edited)
    #   v0.24: map: alias -> your endpoint's model (ANTHROPIC_DEFAULT_<ALIAS>_MODEL); custom: per-model
    #   price / window / max output rows for models the kit doesn't know; compat: gateway flags.
    "models": {"provider": "anthropic", "base_url": "", "auth_token_env": "AGENTICKIT_GATEWAY_TOKEN",
               "map": {"opus": "", "sonnet": "", "haiku": "", "fable": ""},
               "custom": [],
               "compat": {"disable_experimental_betas": "auto", "attribution_header": "auto", "effort": "auto"}},
    # v0.11 E: context handoff + auto-compact (all 0 = off).
    "context": {"handoff_pct": 0, "window_tokens": 0, "auto_compact_window": 0, "compact_at": 100000},
    "queue": {
        "paused": False,
    },
    # v0.30: desktop pop-ups from the daemon + browser alerts in an open dashboard (notify.py)
    # v0.32 security: quarantine for untrusted text, Claude Code's sandbox for agent shells.
    "security": {
        "quarantine": {"mode": "warn", "summarise": False},     # warn | block | off — web results that address the agent
        "firewall": "warn",        # v0.51 warn | block | off — deletes/moves that resolve to home, a drive root or outside the worktree
        "deps": "warn",            # v0.51 warn | block | off — new packages: invented names, < 30 days old, typosquats
        "launch_watch": "warn",    # v0.51 warn | off — an AI CLI started with its safety off by an install script
        "sandbox": {"mode": "off",                               # off | on | strict (strict: no run without the sandbox)
                    "domains": ["github.com", "*.githubusercontent.com", "registry.npmjs.org", "*.npmjs.org", "pypi.org",
                                "files.pythonhosted.org", "crates.io", "static.crates.io", "proxy.golang.org", "rubygems.org",
                                "repo.maven.apache.org", "api.nuget.org", "localhost", "127.0.0.1"]},
    },
    "notify": {"desktop": True, "browser": True,
               "events": ["question", "gate", "stuck", "failed", "alert", "budget", "merged"], "dedupe_s": 60},
    "webhook": {
        # Fired when a task completes/fails/cancels. Either an http(s) URL (POSTed a
        # JSON task summary) or a local shell command (the JSON is passed as $AGENTICKIT_EVENT
        # and on argv). Empty = off. Lets external automations subscribe instead of polling.
        "on_task_completed": "",
        "on_alert": "",          # v0.24: stuck runs, fail-safe switches, kill switch (empty = on_task_completed)
    },
    "worktree": {
        # When true, a native task whose title carries a ticket id runs in its own
        # per-ticket git worktree (module-<m> otherwise). Enables true multi-ticket
        # concurrency within a module; off by default (module worktree is simpler).
        "per_ticket": True,               # v0.25: each ticket in its own worktree (removed after it lands, never when dirty)
        # v0.54 local setup for new worktrees: suggest (log what is missing) | on (copy / link / run) | off
        "provision": {"mode": "suggest", "copy": [], "link": [], "run": []},
        "cleanup_after_merge": True,
        "mode": "fresh",                  # v0.79 fresh (a worktree per ticket) | reused (pool_size worktrees kept, caches stay)
        "pool_size": 2,
        "mode_chosen": False,
        "lend_parked": True,              # v0.80.15 reused: a parked ticket (work committed, waiting on you) lends its folder
    },
    "unity": {"cache_server": "", "editor": ""},
    "project_setup": {"done": False},   # v0.79.1 the first-run pop-up was answered (or closed)   # v0.79 Unity Accelerator (host:port) and the editor's path (optional)
    "brain": {
        # v0.26: .brain/ as an Obsidian vault
        "obsidian": True,                 # init / agents sync write .brain/.obsidian (never overwritten)
        # v0.40 brain index + ranked retrieval (brainindex.py) — deterministic, no model
        "index": True,                    # keep .agentickit/brain-index/ (notes + code + git edges) up to date
        "pack": "off",                    # on: architect and coder get a ranked context pack; turn on after `afk brain eval` says it helps
        "pack_tokens": 2000, "pack_ceiling": 8000,
        "tools": True,                    # brain_search / brain_related / brain_note / brain_pack for the stages below
        "tools_roles": ["manager", "planner", "architect", "coder", "test-writer", "researcher"],
        # v0.42 PC-wide hub (hub.py): share = this project joins the hub (searched by and searches the other sharing
        # projects on this PC); code = others may search its code too, not just .brain/; ask_threshold: a match this strong
        # asks you reuse / adapt / do it differently before planning (0 = never; 1.6 ≈ top 3 % of cross-project matches, measured)
        "hub": {"share": False, "code": False, "ask_threshold": 1.6, "max_hits": 8},
        "ppr_restart": 0.5, "rrf_k": 60, "ppr_weight": 0.3,   # graph walk's weight in the fusion; 0 = BM25 only (`afk brain eval` picks it)
        "cochange": {"min_revs": 3, "min_shared": 2, "min_coupling": 0.5, "max_files": 30, "commits": 2000},
    },
    "qa": {
        # v0.36 QA evidence: screenshots of each acceptance item on UI tickets; a video when it will be watched
        "screenshots": True,
        "video": "gate",                  # gate (merge waits for a person, or QA fails) | ui | always | off
    },
    "evals": {
        # v0.33 golden suite (`afk eval`). Pairwise grading is opt-in and costs model calls.
        "pairwise": {"model": "sonnet", "max_chars": 24000},
    },
    "pr": {
        # v0.25 optional PR / CI watcher: land tickets through a GitHub PR (needs `gh`). Off = local kit merge.
        # Per ticket: a `merge: pr` or `merge: quick` detail line overrides this.
        "enabled": False,
        "base": "",                       # PR base branch; empty = the integration branch
        "poll_seconds": 45,
        "merge_method": "merge",          # merge | squash | rebase
        "delete_branch": True,
        "fail_cap": 3,                    # the same CI failure this many times -> NEEDS YOU
        "require_review": False,
        "draft": False,
    },
    "retention": {
        # Pruned on daemon startup. Keep the event log and task list bounded — one
        # native run can log thousands of events.
        "max_events": 20000,
        "max_tasks": 500,
    },
    # Git policy enforced by the merge-gate hook (UPGRADES §31). Empty = no policy.
    #   integration_branch: the ONLY branch ticket work is merged into in the main checkout
    #   protected_branches: branches agents must never merge/pull into (e.g. [main, master])
    #   allow_push:        false = agents' `git push` is rejected outright (not even gated)
    #   guard_main_checkout: with an integration_branch set, the hook also blocks branch
    #                      switches / stash / hard reset / clean / restore in the main checkout
    #                      and branch deletion / worktree removal repo-wide
    "git": {
        "integration_branch": None,
        "protected_branches": [],
        "allow_push": True,
        "guard_main_checkout": True,
        # Merge coordinator (UPGRADES §37).
        "auto_merge": False,              # dashboard toggle writes this line
        "allowed_dirty": [],              # tracked paths (fnmatch) that may be dirty in the target
        "manual_pass_seconds": 600,       # = Claude Code's hook timeout (pass countdown/detection)
        "design_docs_glob": "",           # e.g. docs/architecture/{ticket}-*.md
        "ledger_path": ".brain/runs/{ticket}.md",
        "merge_mode": "kit",              # kit (§49 pre-merge checks + kit merge; the default since v0.80.72) | agent (git-agent + hook gate)
    },
    # Epics / slices / done-gate / handoff (UPGRADES §43/§44/§45/§47).
    "slices": {
        "plan_epics": True,               # v0.23: an Opus·high planner writes every slice's task file once per epic
        "done_gate_blocks_cap": 3,        # Stop-hook blocks per run before override -> HANDOFF
        "subagent_gate": ["coder"],       # SubagentStop types the done-gate checks
        "handoff_cap": 2,                 # handoffs per slice before escalation (NEEDS YOU + stop)
        "same_check_failure_cap": 2,      # v0.73.8: the same pre-merge check red this many times in a row → stop and ask
        "require_result_block": False,    # true = a run without a RESULT block is a HANDOFF
        "require_task_json": False,       # true = COMPLETE needs a task JSON for every ticket
        "state_dir": ".agentickit/slice_state",
        "task_json": ".brain/wiki/epics/{epic}/{ticket}.task.json",
        "progress_log": ".brain/runs/{ticket}.md",
        "followups": ".brain/wiki/epics/{epic}/followups.md",
        "epic_page": ".brain/wiki/epics/{epic}/epic.md",
    },
    # Pre-merge checks + kit merge (UPGRADES §49).
    "checks": {
        "pre_merge": [],                  # [{name, cmd, timeout_minutes, pass_regex, summary_regex, cwd}]
        "smoke": {"cmd": None, "timeout_minutes": 5, "pass_regex": None},
        "max_parallel": 2,
        "log_dir": ".agentickit/checks",
        "rerun_red": 0,
        # v0.80.59 (preview issue #4) a green run at the same commit, worktree and check commands is not run again
        "reuse": True,
        "reuse_hours": 24,
        "build_root": ".agentickit/build",   # {build_dir} in a check command: one folder per worktree, ticket and check
        "build_keep_hours": 48,
        "warm_builds": False,             # v0.80.62 {build_dir} kept from ticket to ticket per worktree (worktree.mode: reused)
        "warm_fresh_every": 10,
        "warm_keep_hours": 168,
        # Before a kit merge, the kit itself runs the reviewer / security-auditor agent on the
        # branch diff when the ledger lacks that PASS (a review "self-check" does not count),
        # records the verdict in the ledger, and hands the ticket back on FAIL.
        "auto_stages": True,
        "auto_stage_timeout_minutes": 30,
        # v0.51 warn-first merge-gate rows (warn | block | off): tests run after the last change; weakened tests
        "evidence": "warn",
        "merged_tests": "warn",           # v0.67: tests on the merge result in a throwaway worktree (warn | block | off)
        "test_guard": "warn",
        "rules": "warn",                  # v0.54 "never X" lines in CLAUDE.md / CONTRIBUTING.md … checked on the diff
    },
    # Path-triggered security pass (UPGRADES §51). Empty = security PASS always required.
    "security_globs": [],
    # Stuck / no-progress detector (UPGRADES §46).
    "stuck": {
        "same_action_result": 4,
        "same_action_error": 3,
        "monologue_turns": 3,
        "alternation": 6,
        "no_progress_minutes": 45,
        "streak_max": 8,
        "total_max": {"Grep": 15, "Glob": 15, "Read": 40},
        "mode": "handoff",                # handoff | warn
    },
    # Weekly security audit (UPGRADES §51). audit.enabled off until the user says so.
    "audit": {
        "enabled": False,
        "every_merges": 10,               # v0.80.73 one read-only pass over everything merged, every N kit merges (0 = off)
        "schedule": "30 21 * * 0",        # Sunday 21:30 (local when local: true)
        "role": "security-auditor",
        "surface_globs": [],              # default = security_globs
        "full_globs": [],
        "state": ".agentickit/security_audit_state.json",
        "report_dir": ".brain/security-audits",
        "ledger": ".brain/security-audits/{date}.md",
    },
    # Run report / metrics (UPGRADES §48).
    "report": {
        "build_regex": r"(cmake|ctest|ninja|make|msbuild|clang|gcc|g\+\+|pytest|npm|pnpm|yarn|cargo|go test|dotnet|gradle|xcodebuild)",
        "startup_tools": ["Edit", "Write", "NotebookEdit"],
        "baselines": {},                  # {WEB-129: {cost_usd, minutes}}
    },
    # Auto-continue (UPGRADES §39): start the next planned ticket when the fleet is idle.
    "auto_continue": {
        "enabled": False,
        "hours": {"start": "09:00", "end": "21:00"},
        "lanes": {"main": [], "small": []},
        "brief_rules": ".brain/auto-brief.md",
        "brief_dir": ".brain/briefs",
        "poll_seconds": 60,
        # A run that ends BLOCKED / not merged parks its ticket (board: blocked) and the fleet
        # moves on; auto-continue stops after this many parked-or-failed runs in a row.
        "max_consecutive_failures": 3,
        "auto_fill": False,               # v0.80.15: when the lanes run dry, add the next ready tickets from the backlog
        "auto_fill_daily": 10,            # …at most this many tickets a day
    },
    # v0.80.15: nothing is running although tickets are left — one line that says why and what to do, one alert, a reminder
    "stall": {"enabled": True, "after_minutes": 10, "remind_hours": 3},
    # v0.80.18: a model audits the skills and learnings; you accept or reject each finding (nothing changes on its own)
    "skill_audit": {"schedule": "off", "model": "sonnet"},
    # v0.77 CLI agents: pipeline stage roles on another vendor's coding-agent CLI (Cursor, Codex…); off per project
    "cli_agents": {"enabled": False, "roles": {}, "default": {}, "side_model": "auto", "disabled": [], "on_limit": {}, "chosen": "", "trusted": []},
}


def _deep_merge(dst: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst.setdefault(k, v)


# v0.62.1: a plugin's own config defaults live in its services.py (DEFAULTS); a stripped build simply lacks them
from . import ext as _ext  # noqa: E402
for _d in _ext.defaults():
    _deep_merge(DEFAULTS, _d)


def merge_settings(workdir: Path) -> dict:
    """The merge-coordinator view of the `git:` section (UPGRADES §37)."""
    import json as _json
    g = load_config(workdir).get("git") or {}
    ad = g.get("allowed_dirty") or []
    state = {}
    sp = workdir / ".agentickit" / "merge_state.json"
    if sp.exists():
        try:
            state = _json.loads(sp.read_text(encoding="utf-8")) or {}
        except Exception:
            state = {}
    return {
        "auto_merge": bool(g.get("auto_merge", False)),
        "auto_paused": bool(state.get("auto_paused", False)),
        "paused_reason": state.get("paused_reason", ""),
        "allowed_dirty": [str(p) for p in ad] if isinstance(ad, list) else [],
        "manual_pass_seconds": int(g.get("manual_pass_seconds", 600) or 600),
        "design_docs_glob": str(g.get("design_docs_glob") or ""),
        "ledger_path": str(g.get("ledger_path") or ".brain/runs/{ticket}.md"),
        "integration_branch": (str(g["integration_branch"]).strip() or None)
                              if g.get("integration_branch") else None,
    }


def set_git_option(workdir: Path, key: str, value) -> None:
    """Edit a single `key:` line under the `git:` section of config.yaml IN PLACE,
    preserving comments and order (UPGRADES §37). Falls back to a full rewrite when the
    one-line edit cannot be made safely (parsed result must equal the old config plus
    that one key). Scalars only here; lists/blocks go through set_section_option (§39)."""
    set_section_option(workdir, "git", key, value)


def set_section_option(workdir: Path, section: str, key: str, value) -> None:
    """Comment-preserving single-key edit under `section:` (UPGRADES §37/§39). Replaces a
    scalar, a nested block or a `- item` list under the key; verifies the parsed result is
    the old config plus just that key, else falls back to a full round-trip rewrite."""
    import copy
    p = workdir / ".agentickit" / "config.yaml"
    try:
        raw = p.read_text(encoding="utf-8") if p.exists() else ""
    except Exception:
        raw = ""
    before = yaml.safe_load(raw) or {} if raw.strip() else {}
    want = copy.deepcopy(before)
    want.setdefault(section, {})
    if not isinstance(want[section], dict):
        want[section] = {}
    want[section][key] = value

    new_text = _try_inplace(raw, section, key, value)
    if new_text is not None:
        try:
            if (yaml.safe_load(new_text) or {}) == want:
                p.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write(p, new_text)
                return
        except Exception:
            pass
    # fallback: full rewrite (loses comments, but always correct)
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, yaml.safe_dump(want, sort_keys=False))


def set_values(workdir: Path, values: dict) -> None:
    """v0.28: `{"section.key": value}` edits (comment-preserving, one at a time)."""
    for path, v in values.items():
        sec, _, key = str(path).partition(".")
        if not key:
            raise ValueError(f"need section.key, got {path}")
        set_section_option(Path(workdir), sec, key, v)


def set_top_option(workdir: Path, key: str, value) -> None:
    """Comment-preserving edit of a TOP-LEVEL key (e.g. security_globs). Falls back to a full
    rewrite if the one-key edit can't be verified."""
    import copy
    p = workdir / ".agentickit" / "config.yaml"
    try:
        raw = p.read_text(encoding="utf-8") if p.exists() else ""
    except Exception:
        raw = ""
    before = (yaml.safe_load(raw) or {}) if raw.strip() else {}
    want = copy.deepcopy(before)
    want[key] = value
    import re as _re
    lines = raw.splitlines()
    key_re = _re.compile(rf"^{_re.escape(key)}\s*:(.*)$")
    ki = next((i for i, ln in enumerate(lines) if key_re.match(ln)), None)
    v = _emit_value(value, "")
    rendered = [f"{key}:{v[0]}"] + v[1:]
    if ki is None:
        new_text = raw.rstrip("\n") + ("\n" if raw.strip() else "") + "\n".join(rendered) + "\n"
    else:
        end = ki + 1
        while end < len(lines):
            ln = lines[end]
            if ln.strip() == "" or ln.startswith((" ", "\t")) or ln.lstrip().startswith("- "):
                end += 1
            else:
                break
        new_text = "\n".join(lines[:ki] + rendered + lines[end:]) + ("\n" if raw.endswith("\n") else "\n")
    try:
        if (yaml.safe_load(new_text) or {}) == want:
            p.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(p, new_text)
            return
    except Exception:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, yaml.safe_dump(want, sort_keys=False))


def _scalar(v) -> str:
    """A single valid-YAML flow scalar (JSON is a YAML subset, so this is safe)."""
    import json as _json
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _json.dumps(v)
    return _json.dumps(str(v))   # quoted string


def _emit_value(value, indent: str) -> list[str]:
    """Render `value` as the lines that follow `key:` — element [0] is appended to the
    `key:` line (a leading space for a scalar, or "" for a block); the rest are new lines."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return [f" {_scalar(value)}"]
    if isinstance(value, list):
        if not value:
            return [" []"]
        out = [""]
        for item in value:
            out.append(f"{indent}  - {_scalar(item)}")
        return out
    if isinstance(value, dict):
        if not value:
            return [" {}"]
        out = [""]
        for k, v in value.items():
            sub = _emit_value(v, indent + "  ")
            out.append(f"{indent}  {k}:{sub[0]}")
            out.extend(sub[1:])
        return out
    return [f" {_scalar(value)}"]


def _try_inplace(raw: str, section: str, key: str, value):
    """Return edited text, or None if the structure isn't the simple case we handle."""
    import re as _re
    lines = raw.splitlines()
    sec_re = _re.compile(rf"^{_re.escape(section)}\s*:\s*$")
    sec_i = next((i for i, ln in enumerate(lines) if sec_re.match(ln)), None)
    if sec_i is None:
        # append a fresh section at the end (the key sits at 2-space indent)
        block = [f"{section}:"]
        v = _emit_value(value, "  ")
        block.append(f"  {key}:{v[0]}")
        block.extend(v[1:])
        return raw.rstrip("\n") + ("\n" if raw.strip() else "") + "\n".join(block) + "\n"
    # find the section body (indented lines) and the key within it
    body_end = len(lines)
    for j in range(sec_i + 1, len(lines)):
        ln = lines[j]
        if ln.strip() and not ln.startswith((" ", "\t")):
            body_end = j
            break
    key_re = _re.compile(rf"^(\s+){_re.escape(key)}\s*:(.*)$")
    key_i = None
    indent = "  "
    for j in range(sec_i + 1, body_end):
        m = key_re.match(lines[j])
        if m:
            key_i = j
            indent = m.group(1)
            break
    v = _emit_value(value, indent)
    newline = f"{indent}{key}:{v[0]}"
    rendered = [newline] + v[1:]
    if key_i is None:
        return "\n".join(lines[:body_end] + rendered + lines[body_end:]) + ("\n" if raw.endswith("\n") else "")
    # v0.80.9: a one-line value keeps the comment that stood after the old one (`merge_mode: agent   # agent | kit`)
    if len(rendered) == 1:
        import re as _rc
        m = _rc.search(r"\s+#(?![^\"']*[\"'][^\"']*$).*$", lines[key_i])
        if m and "#" not in rendered[0]:
            rendered = [rendered[0] + "   " + m.group(0).strip()]
    # replace the key line + any indented continuation lines belonging to it
    k_end = key_i + 1
    while k_end < body_end:
        ln = lines[k_end]
        if ln.strip() == "" or (ln.startswith(indent + " ") or ln.lstrip().startswith("- ")):
            k_end += 1
        else:
            break
    return "\n".join(lines[:key_i] + rendered + lines[k_end:]) + ("\n" if raw.endswith("\n") else "")


def parse_hhmm(v) -> int | None:
    """Minutes-of-day from "HH:MM" or the YAML-1.1 sexagesimal int (unquoted 21:00 → 1260)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 <= v <= 1439 else None
    s = str(v).strip()
    import re as _re
    m = _re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    return hh * 60 + mm if 0 <= hh <= 23 and 0 <= mm <= 59 else None


def auto_continue_settings(workdir: Path) -> dict:
    """Parsed `auto_continue:` section with warnings (UPGRADES §39)."""
    ac = load_config(workdir).get("auto_continue") or {}
    warnings: list[str] = []
    hours = ac.get("hours") or {}
    sm = parse_hhmm(hours.get("start")); em = parse_hhmm(hours.get("end"))
    if hours and (sm is None or em is None):
        warnings.append("invalid hours; using 09:00–21:00")
    if sm is None:
        sm = 9 * 60
    if em is None:
        em = 21 * 60
    lanes = ac.get("lanes") or {}
    main = [str(x).strip() for x in (lanes.get("main") or []) if str(x).strip()]
    small = [str(x).strip() for x in (lanes.get("small") or []) if str(x).strip()]
    both = set(main) & set(small)
    if both:
        small = [x for x in small if x not in both]     # a ticket in both lanes stays in main only
        warnings.append(f"ticket(s) in both lanes kept in main only: {', '.join(sorted(both))}")
    poll = int(ac.get("poll_seconds", 60) or 60)
    poll = max(10, min(poll, 3600))
    try:
        mcf = max(1, int(ac.get("max_consecutive_failures", 3) or 3))
    except (TypeError, ValueError):
        mcf = 3
        warnings.append("invalid max_consecutive_failures; using 3")
    return {
        "enabled": bool(ac.get("enabled", False)),
        "hours": {"start": _mins_to_hhmm(sm), "end": _mins_to_hhmm(em), "start_min": sm, "end_min": em},
        "lanes": {"main": main, "small": small},
        "brief_rules": str(ac.get("brief_rules") or ".brain/auto-brief.md"),
        "brief_dir": str(ac.get("brief_dir") or ".brain/briefs"),
        "poll_seconds": poll,
        "max_consecutive_failures": mcf,
        "queue_new": bool(ac.get("queue_new", False)),   # v0.73.1: new tickets join their lane as they're created
        "queue_agent": bool(ac.get("queue_agent", False)),   # v0.73.6: …including tickets an agent writes into BACKLOG.md
        "auto_fill": bool(ac.get("auto_fill", False)),       # v0.80.15: lanes ran dry → take the next ready tickets from the backlog
        "auto_fill_daily": max(1, min(200, int(ac.get("auto_fill_daily") or 10))) if str(ac.get("auto_fill_daily") or "10").strip().isdigit() else 10,
        # v0.80.43 (issue #1 #14) runs a daemon restart cut off: ask (default — you decide, one card per restart) or
        # resume (they are back in to do and auto-continue goes on by itself)
        "after_restart": "resume" if str(ac.get("after_restart") or "ask").lower() == "resume" else "ask",
        "configured": bool(ac),
        "warnings": warnings,
    }


def _mins_to_hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def git_policy(workdir: Path) -> dict:
    """The `git:` section with defaults, plus the main checkout path (served to the hook)."""
    g = load_config(workdir).get("git") or {}
    prot = g.get("protected_branches") or []
    return {
        "workdir": str(workdir.resolve()),
        "integration_branch": (str(g["integration_branch"]).strip() or None)
                              if g.get("integration_branch") else None,
        "protected_branches": [str(b).strip() for b in prot if str(b).strip()]
                              if isinstance(prot, list) else [],
        "allow_push": bool(g.get("allow_push", True)),
        "guard_main_checkout": bool(g.get("guard_main_checkout", True)),
    }


def slices_settings(workdir: Path) -> dict:
    """Parsed `slices:` section with path patterns (UPGRADES §44/§45/§47)."""
    s = load_config(workdir).get("slices") or {}
    d = DEFAULTS["slices"]
    sg = s.get("subagent_gate")
    sg = [str(x).strip().lower() for x in sg] if isinstance(sg, list) else list(d["subagent_gate"])
    return {
        "done_gate_blocks_cap": int(s.get("done_gate_blocks_cap", d["done_gate_blocks_cap"]) or 3),
        "subagent_gate": sg,
        "handoff_cap": int(s.get("handoff_cap", d["handoff_cap"]) or 2),
        "same_check_failure_cap": max(1, int(s.get("same_check_failure_cap", d["same_check_failure_cap"]) or 2)),
        "same_failure_cap": max(1, int(s.get("same_failure_cap", 3) or 3)),   # v0.80.7: was read by the runner but never returned here — always 3
        "require_result_block": bool(s.get("require_result_block", False)),
        "require_task_json": bool(s.get("require_task_json", False)),
        "state_dir": str(s.get("state_dir") or d["state_dir"]),
        "task_json": str(s.get("task_json") or d["task_json"]),
        "progress_log": str(s.get("progress_log") or d["progress_log"]),
        "followups": str(s.get("followups") or d["followups"]),
        "epic_page": str(s.get("epic_page") or d["epic_page"]),
    }


def checks_settings(workdir: Path) -> dict:
    """Parsed `checks:` section (UPGRADES §49)."""
    c = load_config(workdir).get("checks") or {}
    d = DEFAULTS["checks"]
    pm = c.get("pre_merge") or []
    items = []
    for e in pm if isinstance(pm, list) else []:
        if not isinstance(e, dict) or not e.get("name") or not e.get("cmd"):
            continue
        items.append({
            "name": str(e["name"]), "cmd": str(e["cmd"]),
            "timeout_minutes": float(e.get("timeout_minutes", 15) or 15),
            "pass_regex": e.get("pass_regex") or None,
            "summary_regex": e.get("summary_regex") or None,
            "cwd": str(e.get("cwd") or ""),
            # v0.80.43 environment vs code (issue #1: a red gate that was the machine, not the diff)
            "probe": str(e.get("probe") or ""),          # a tiny command that proves the toolchain works
            "rerun_cmd": str(e.get("rerun_cmd") or ""),  # rerun only what failed (ctest --rerun-failed, pytest --lf)
            "error_regex": str(e.get("error_regex") or ""),
            "when": str(e.get("when") or "ticket"),       # v0.80.64 ticket | after_merge (tiered checks)
        })
    smoke = c.get("smoke") or {}
    if isinstance(smoke, bool):
        smoke = {"cmd": None, "timeout_minutes": 5, "pass_regex": None} if not smoke else \
                {"cmd": None, "timeout_minutes": 5, "pass_regex": None}
    return {
        "pre_merge": items,
        "smoke": {"cmd": smoke.get("cmd") or None,
                  "timeout_minutes": float(smoke.get("timeout_minutes", 5) or 5),
                  "pass_regex": smoke.get("pass_regex") or None},
        "max_parallel": int(c.get("max_parallel", d["max_parallel"]) or 2),
        "log_dir": str(c.get("log_dir") or d["log_dir"]),
        "rerun_red": int(c.get("rerun_red", 0) or 0),
        "auto_stages": bool(c.get("auto_stages", d["auto_stages"])),
        "auto_stage_timeout_minutes": float(c.get("auto_stage_timeout_minutes",
                                                  d["auto_stage_timeout_minutes"]) or 30),
        "before": [str(x) for x in (c.get("before") or []) if str(x).strip()] if isinstance(c.get("before"), list) else
                  ([str(c["before"])] if c.get("before") else []),
        "env_patterns": [str(x) for x in (c.get("env_patterns") or []) if str(x).strip()]
                        if isinstance(c.get("env_patterns"), list) else [],
        "machine_lock": c.get("machine_lock", True) is not False,
        "lock_commands": [str(x) for x in (c.get("lock_commands") or []) if str(x).strip()]
                         if isinstance(c.get("lock_commands"), list) else [],
        "lock_wait_minutes": float(c.get("lock_wait_minutes", 30) or 30),
        "reuse": c.get("reuse", d["reuse"]) is not False,
        "reuse_hours": float(c.get("reuse_hours", d["reuse_hours"]) or d["reuse_hours"]),
        "build_root": str(c.get("build_root") or d["build_root"]),
        "build_keep_hours": float(c.get("build_keep_hours", d["build_keep_hours"]) or d["build_keep_hours"]),
        "warm_builds": c.get("warm_builds", d["warm_builds"]) is True,
        "warm_fresh_every": max(1, int(c.get("warm_fresh_every", d["warm_fresh_every"]) or d["warm_fresh_every"])),
        "warm_keep_hours": float(c.get("warm_keep_hours", d["warm_keep_hours"]) or d["warm_keep_hours"]),
    }


def stuck_settings(workdir: Path) -> dict:
    """Parsed `stuck:` section (UPGRADES §46). 0 switches a pattern off."""
    s = load_config(workdir).get("stuck") or {}
    d = DEFAULTS["stuck"]
    tm = s.get("total_max")
    tm = tm if isinstance(tm, dict) else dict(d["total_max"])
    def _i(k): return int(s.get(k, d[k]) or 0)
    return {
        "same_action_result": _i("same_action_result"),
        "same_action_error": _i("same_action_error"),
        "monologue_turns": _i("monologue_turns"),
        "alternation": _i("alternation"),
        "no_progress_minutes": float(s.get("no_progress_minutes", d["no_progress_minutes"]) or 0),
        "silent_minutes": float(s.get("silent_minutes", 30) or 0),   # v0.80.4: no output at all for this long (0 = off)
        "streak_max": _i("streak_max"),
        "total_max": {str(k): int(v) for k, v in tm.items()},
        "mode": str(s.get("mode") or "handoff").lower(),
    }


_SEC_WORDS = ("auth", "login", "session", "token", "secret", "password", "passwd", "credential", "crypt", "oauth", "jwt",
              "permission", "payment", "billing", "checkout", "webhook", "upload", "sanitiz", "security")
# v0.80.69 the paths a security review is for when a project lists none (was: no list = a security session on every ticket —
# 45 and 42 sessions on two projects in a week). Names that say what the code guards, plus schema, deploy and CI files.
DEFAULT_SECURITY_GLOBS = ([f"**/*{w}*" for w in _SEC_WORDS] + [f"**/*{w}*/**" for w in _SEC_WORDS]
                          + ["**/migrations/**", "**/*.sql", "**/.env*", "**/Dockerfile*", "**/docker-compose*",
                             ".github/workflows/**", "**/*.pem", "**/*.key", "**/middleware/**"])


def security_settings(workdir: Path) -> dict:
    """`security_globs` + the audit config (UPGRADES §51). v0.80.69: with no globs set, the built-in list applies
    (`security_default_globs: false` = a security pass on every ticket, as before)."""
    cfg = load_config(workdir)
    globs = cfg.get("security_globs") or []
    globs = [str(g).strip() for g in globs if str(g).strip()] if isinstance(globs, list) else []
    a = cfg.get("audit") or {}
    d = DEFAULTS["audit"]
    surface = a.get("surface_globs")
    surface = [str(g).strip() for g in surface if str(g).strip()] if isinstance(surface, list) and surface else list(globs)
    own = bool(globs)
    if not globs and cfg.get("security_default_globs", True) is not False:
        globs = list(DEFAULT_SECURITY_GLOBS)
    full = a.get("full_globs") or []
    full = [str(g).strip() for g in full if str(g).strip()] if isinstance(full, list) else []
    try:
        every = max(0, int(a.get("every_merges", d.get("every_merges", 10)) or 0))
    except (TypeError, ValueError):
        every = 10
    return {
        "own_globs": own,
        "security_globs": globs,
        # v0.80.73 with a path list in force: the diff's CODE can also ask for the review (security_code_scan), and one
        # pass reads everything merged every `audit.every_merges` kit merges (0 = off)
        "code_scan": bool(globs) and cfg.get("security_code_scan", True) is not False,
        "audit": {
            "every_merges": every if globs else 0,
            "enabled": bool(a.get("enabled", False)),
            "schedule": str(a.get("schedule") or d["schedule"]),
            "role": str(a.get("role") or d["role"]),
            "surface_globs": surface,
            "full_globs": full,
            "state": str(a.get("state") or d["state"]),
            "report_dir": str(a.get("report_dir") or d["report_dir"]),
            "ledger": str(a.get("ledger") or d["ledger"]),
        },
    }


def report_settings(workdir: Path) -> dict:
    """Parsed `report:` section (UPGRADES §48)."""
    r = load_config(workdir).get("report") or {}
    d = DEFAULTS["report"]
    st = r.get("startup_tools")
    st = [str(x) for x in st] if isinstance(st, list) and st else list(d["startup_tools"])
    bl = r.get("baselines") if isinstance(r.get("baselines"), dict) else {}
    return {
        "build_regex": str(r.get("build_regex") or d["build_regex"]),
        "startup_tools": st,
        "baselines": bl,
    }


def claude_env(workdir: Path) -> dict:
    """Extra env vars for `claude -p` runs (UPGRADES §56.1/§56.2). String values only."""
    cfg = load_config(workdir)
    e = cfg.get("claude_env") or {}
    out = {str(k): str(v) for k, v in e.items()} if isinstance(e, dict) else {}
    if any("${" in v for v in out.values()):   # v0.80.39 `${NAME}` comes from .agentickit/secrets.env (never written back)
        from .cfgsecrets import fill
        sec = load_secrets(workdir)
        out = {k: fill(v, sec) for k, v in out.items()}
    # v0.20 (#2): the cache policy's subagent TTL (the user's explicit claude_env still wins)
    ttl = str((cfg.get("cache") or {}).get("subagent_ttl") or "").strip()
    if ttl in ("5m", "1h"):
        out.setdefault("CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL", ttl)
    if os.name == "nt":   # v0.80.43 Claude Code's Bash keeps the cwd in a temp file it can't write on Windows: every
        # Bash call then exits 1 ("claude-xxxx-cwd: No such file or directory") although the command worked
        out.setdefault("CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", "1")
        if "CLAUDE_CODE_TMPDIR" not in out and not os.environ.get("CLAUDE_CODE_TMPDIR"):
            t = win_tmpdir(workdir, os.environ)
            if t:
                out["CLAUDE_CODE_TMPDIR"] = t
    return out


def _long_path(p: str) -> str:
    """Windows: the long form of an 8.3 path (C:\\Users\\FIRSTN~1 → C:\\Users\\Firstname Lastname)."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetLongPathNameW(str(p), buf, 32768)
        return buf.value if 0 < n < 32768 else str(p)
    except Exception:
        return str(p)


def win_tmpdir(workdir: Path, environ: dict, long_path=None) -> str:
    """v0.80.61 (preview issues #3, #5) Claude Code's temp folder for runs on Windows, when the system's would cause
    trouble: an 8.3 short name in TEMP (FIRSTN~1), or TEMP inside the project (anything that cleans or locks the project
    then takes Claude Code's cwd file with it). "" = leave it as it is. Your own CLAUDE_CODE_TMPDIR always wins."""
    long_path = long_path or _long_path
    t = str(environ.get("TEMP") or environ.get("TMP") or "")
    if not t:
        return ""
    lt = long_path(t)
    try:
        inside = Path(lt).resolve().is_relative_to(Path(workdir).resolve())
    except Exception:
        inside = False
    if inside:
        la = str(environ.get("LOCALAPPDATA") or "")
        return long_path(str(Path(la) / "Temp")) if la else ""
    return lt if ("~" in t and lt != t) else ""


def protect_secrets(workdir: Path) -> None:
    """v0.80: secrets.env is readable by you only (POSIX mode 600; Windows keeps the folder's own permissions)."""
    try:
        if os.name != "nt":
            os.chmod(Path(workdir) / ".agentickit" / "secrets.env", 0o600)
    except OSError:
        pass


def write_secret(workdir: Path, name: str, value: str) -> None:
    """Set NAME=value in .agentickit/secrets.env. One line per secret: a name that isn't a variable name, or a value
    with a line break in it (which would smuggle a second NAME=value in), is refused."""
    name, value = str(name), str(value)
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$", name):
        raise ValueError("a secret's name is letters, digits and _")
    if re.search(r"[\r\n\x00]", value):
        raise ValueError("a secret can't contain a line break")
    sec = Path(workdir) / ".agentickit" / "secrets.env"
    sec.parent.mkdir(parents=True, exist_ok=True)
    lines, found = [], False
    if sec.exists():
        for ln in sec.read_text(encoding="utf-8").splitlines():
            if ln.strip().startswith(name + "="):
                lines.append(f"{name}={value}"); found = True
            else:
                lines.append(ln)
    if not found:
        lines.append(f"{name}={value}")
    sec.write_text("\n".join(lines) + "\n", encoding="utf-8")
    protect_secrets(workdir)


def load_secrets(workdir: Path) -> dict:
    """Parse .agentickit/secrets.env (KEY=VALUE lines; gitignored). Never logged (v0.11 ③)."""
    p = Path(workdir) / ".agentickit" / "secrets.env"
    out = {}
    try:
        raw = p.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:          # saved as ANSI by Notepad: keep every key instead of losing the whole file
            text = raw.decode("cp1252", errors="replace")
        for ln in text.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#") or "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    from .legacy import OLD_ENV, NEW_ENV      # a token saved under the pre-v0.26 name still resolves
    for k in list(out):
        if k.startswith(OLD_ENV):
            out.setdefault(NEW_ENV + k[len(OLD_ENV):], out[k])
        elif k.startswith(NEW_ENV):
            out.setdefault(OLD_ENV + k[len(NEW_ENV):], out[k])
    return out


ALIASES = ("opus", "sonnet", "haiku", "fable")


def models_endpoint(workdir: Path) -> dict:
    m = load_config(workdir).get("models") or {}
    prov = str(m.get("provider") or "anthropic").lower()
    mp = m.get("map") if isinstance(m.get("map"), dict) else {}
    compat = m.get("compat") if isinstance(m.get("compat"), dict) else {}
    custom = [c for c in (m.get("custom") or []) if isinstance(c, dict) and str(c.get("id") or "").strip()]
    return {"provider": prov if prov in ("anthropic", "bedrock", "vertex", "litellm", "custom") else "anthropic",
            "base_url": str(m.get("base_url") or "").strip(),
            "auth_token_env": str(m.get("auth_token_env") or "AGENTICKIT_GATEWAY_TOKEN"),
            "map": {a: str(mp.get(a) or "").strip() for a in ALIASES},
            "custom": custom,
            "compat": {"disable_experimental_betas": str(compat.get("disable_experimental_betas", "auto")).lower(),
                       "attribution_header": str(compat.get("attribution_header", "auto")).lower(),
                       "effort": str(compat.get("effort", "auto")).lower(),
                       "quiet": str(compat.get("quiet", "auto")).lower(),
                       "advisor": str(compat.get("advisor", "auto")).lower()}}


def advisor_ok(workdir: Path, strong: str = "opus") -> tuple[bool, str]:
    """v0.84.2 may the builder get Claude Code's `--advisor <strong>`? The advisor is a Claude feature: on a gateway or a
    provider that serves other models it fails the session. On Anthropic / Bedrock / Vertex: yes. On a gateway:
    `models.compat.advisor` pass / drop, or auto = only when the strong model the gateway gets is a Claude id."""
    w = Path(workdir)
    try:
        from .providers import for_role as _pfr
        p = _pfr(w, "coder")
        if p:
            return False, f"the builder runs on the provider {p.get('id') or p.get('name') or '?'}"
    except Exception:
        pass
    ep = models_endpoint(w)
    if not is_gateway(ep):
        return True, ""
    mode = ep["compat"].get("advisor", "auto")
    if mode in ("pass", "true", "1", "yes", "on"):
        return True, ""
    if mode in ("drop", "false", "0", "no", "off"):
        return False, "models.compat.advisor is drop"
    target = ep["map"].get(strong) or strong
    if str(target).lower().startswith("claude"):
        return True, ""
    return False, f"the gateway serves {target} as the strong model (the advisor needs Claude)"


def effort_ok(workdir: Path, model: str = "") -> bool:
    """v0.74.2: may `--effort` go with this model? Always on Anthropic / Bedrock / Vertex. On a gateway: `models.compat.effort`
    pass / drop, or auto = only when the model the gateway gets is a Claude id (others reject the field and the stage
    dies at launch)."""
    ep = models_endpoint(Path(workdir))
    if not is_gateway(ep):
        return True
    mode = ep["compat"].get("effort", "auto")
    if mode in ("pass", "true", "1", "yes", "on"):
        return True
    if mode in ("drop", "false", "0", "no", "off"):
        return False
    from .ctxwindow import family, is_claude_id
    m = str(model or "").strip()
    mapped = ep["map"].get(family(m) or "", "") if (m.lower() in ep["map"] or m.startswith("@")) or family(m) == m.lower() else ""
    return is_claude_id(mapped or m) if (mapped or m) else False


def is_gateway(ep: dict) -> bool:
    """A non-Anthropic endpoint (LiteLLM / custom): different billing, possibly non-Claude models."""
    return ep["provider"] in ("litellm", "custom") or (bool(ep["base_url"]) and "api.anthropic.com" not in ep["base_url"]
                                                        and ep["provider"] not in ("bedrock", "vertex"))


def custom_window(ep: dict, model: str) -> int:
    for c in ep.get("custom") or []:
        if str(c.get("id")) == model:
            try:
                return int(c.get("window") or 0)
            except (TypeError, ValueError):
                return 0
    return 0


QUIET_ENV = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
             "DISABLE_AUTOUPDATER": "1"}


def endpoint_env(workdir: Path) -> dict:
    """The env vars that point Claude Code at the configured endpoint (v0.11 ③, v0.24).

    v0.24: aliases map to the endpoint's own models (ANTHROPIC_DEFAULT_<ALIAS>_MODEL, so subagent
    frontmatter `model: haiku` lands on your small model); a gateway gets
    CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1 and CLAUDE_CODE_ATTRIBUTION_HEADER=0 unless turned off
    (OpenAI-backed LiteLLM routes reject pre-release fields, and the attribution block would sit
    in front of the prompt cache); and the context window of the model `sonnet` maps to, when you
    gave one, becomes CLAUDE_CODE_MAX_CONTEXT_TOKENS (Claude Code assumes 200k for unknown ids)."""
    ep = models_endpoint(workdir)
    env: dict[str, str] = {}
    if ep["base_url"]:
        env["ANTHROPIC_BASE_URL"] = ep["base_url"]
    tok = load_secrets(workdir).get(ep["auth_token_env"])
    if tok:
        env["ANTHROPIC_AUTH_TOKEN"] = tok
    if ep["provider"] == "bedrock":
        env["CLAUDE_CODE_USE_BEDROCK"] = "1"
    elif ep["provider"] == "vertex":
        env["CLAUDE_CODE_USE_VERTEX"] = "1"
    mp = dict(ep["map"])
    if is_gateway(ep) and any(mp.values()):
        # v0.80.43 an alias you didn't map would still ask the gateway for a Claude id (Claude Code's own background
        # calls and the auto-mode classifier use haiku / sonnet): every alias goes to a model the gateway serves
        first = mp.get("sonnet") or next(v for v in mp.values() if v)
        for a in mp:
            mp[a] = mp[a] or first
        env["ANTHROPIC_SMALL_FAST_MODEL"] = mp.get("haiku") or first
    for alias, model in mp.items():
        if model:
            env[f"ANTHROPIC_DEFAULT_{alias.upper()}_MODEL"] = model
    if is_gateway(ep):
        c = ep["compat"]
        if c.get("quiet", "auto") in ("auto", "true", "1", "yes", "on"):
            # v0.80.43 nothing goes to Anthropic from a gateway project: no telemetry, error reports or update checks
            # (seen live on a managed network: the SSL-inspecting proxy popped a page at every telemetry flush)
            env.update(QUIET_ENV)
        if c["disable_experimental_betas"] in ("auto", "true", "1", "yes", "on"):
            env["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"] = "1"
        if c["attribution_header"] in ("auto", "false", "0", "no", "off"):
            env["CLAUDE_CODE_ATTRIBUTION_HEADER"] = "0"
        w = custom_window(ep, ep["map"].get("sonnet") or "")
        if w > 0 and not (context_settings(workdir)["window_tokens"] > 0):
            env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(w)
    try:   # v0.80.54 a model the endpoint turned down runs on the fallback you set for it, for models.fallback_minutes
        from . import modelretry as _mr
        env = _mr.apply(env, _mr.active(Path(workdir)))
    except Exception:
        pass
    return env


def side_env(workdir, base=None) -> dict:
    """v0.80.43 the environment for a one-off Claude call the kit makes for a project (skill audit, shift report,
    prompt audit): the project's endpoint (gateway + model aliases + quiet), its claude_env, and no task ids. Those
    calls used the bare process environment — on a gateway project they went to Anthropic with whatever login the PC had."""
    env = {k: v for k, v in dict(os.environ if base is None else base).items()
           if not k.startswith("AGENTICKIT_TASK") and k not in ("AGENTICKIT_TICKET", "AGENTICKIT_ROLE", "CLAUDE_CODE_EFFORT_LEVEL")}
    try:
        ep = project_claude_env(workdir)
        env.update(claude_env(Path(workdir)))
        if ep.get("ANTHROPIC_BASE_URL"):   # a provider's env replaces every inherited endpoint / alias / login variable
            from .providers import _STRIP
            env = {k: v for k, v in env.items() if k not in _STRIP}
        env.update(ep)
        if ep.get("ANTHROPIC_AUTH_TOKEN"):
            env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
            env.pop("ANTHROPIC_API_KEY", None)
    except Exception:
        pass
    return env


def context_settings(workdir: Path) -> dict:
    c = load_config(workdir).get("context") or {}
    return {"handoff_pct": int(c.get("handoff_pct", 0) or 0),
            "window_tokens": int(c.get("window_tokens", 0) or 0),
            "auto_compact_window": int(c.get("auto_compact_window", 0) or 0)}


def context_env(workdir: Path) -> dict:
    """CLAUDE_CODE_AUTO_COMPACT_WINDOW / CLAUDE_CODE_MAX_CONTEXT_TOKENS from context config (E)."""
    c = context_settings(workdir)
    env = {}
    if c["auto_compact_window"] > 0:
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(c["auto_compact_window"])
    if c["window_tokens"] > 0:
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(c["window_tokens"])
    return env


def run_ceiling(workdir: Path) -> dict:
    b = (load_config(workdir).get("budget") or {}).get("run_ceiling") or {}
    return {"enabled": bool(b.get("enabled", False)),
            "warn_mult": float(b.get("warn_mult", 1.5) or 1.5),
            "hard_mult": float(b.get("hard_mult", 3.5) or 3.5),
            "floor_usd": float(b.get("floor_usd", 5.0) or 5.0),
            "max_turns": int(b.get("max_turns", 0) or 0)}


def default_moved(workdir: Path) -> bool:
    """v0.80.72 True once, for a project that has run before, never set `git.merge_mode` and so moved from `agent` to the
    new default `kit`. A marker file makes it once; a new project just gets the marker."""
    w = Path(workdir)
    marker = w / ".agentickit" / "defaults-seen.json"
    try:
        seen = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if seen.get("merge_mode"):
        return False
    explicit = False
    try:
        raw = yaml.safe_load((w / ".agentickit" / "config.yaml").read_text(encoding="utf-8-sig")) or {}
        explicit = isinstance(raw.get("git"), dict) and "merge_mode" in raw["git"]
    except Exception:
        pass
    try:
        ran_before = (w / ".agentickit" / "events.db").stat().st_size > 200_000
    except OSError:
        ran_before = False
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({**seen, "merge_mode": "kit"}), encoding="utf-8")
    except OSError:
        return False
    return ran_before and not explicit


def lean_default_moved(workdir: Path) -> bool:
    """v0.84.0 True once, for a project that has run before and follows the default `pipeline.mode` or set a retired
    one (lean / auto / manager): its tickets now run `standard`. (v0.80.75 used the same marker for lean.)"""
    w = Path(workdir)
    marker = w / ".agentickit" / "defaults-seen.json"
    try:
        seen = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if seen.get("pipeline_mode") == "standard":
        return False
    follows = True
    try:
        raw = yaml.safe_load((w / ".agentickit" / "config.yaml").read_text(encoding="utf-8-sig")) or {}
        if isinstance(raw.get("pipeline"), dict) and "mode" in raw["pipeline"]:
            follows = str(raw["pipeline"]["mode"] or "").strip().lower() in ("lean", "auto", "manager")
    except Exception:
        pass
    try:
        ran_before = (w / ".agentickit" / "events.db").stat().st_size > 200_000
    except OSError:
        ran_before = False
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({**seen, "pipeline_mode": "standard"}), encoding="utf-8")
    except OSError:
        return False
    return ran_before and follows


def merge_mode(workdir: Path) -> str:
    g = load_config(workdir).get("git") or {}
    m = str(g.get("merge_mode") or "kit").lower()
    return m if m in ("agent", "kit") else "agent"


def redesign_config(workdir: Path) -> dict:
    """Combined view served by GET /api/config/redesign — the dashboard's feature probe.
    Carries the user-dependent choices (merge mode, stuck mode, check names, audit) and
    any parser warnings."""
    warnings: list[str] = []
    sl = slices_settings(workdir)
    ck = checks_settings(workdir)
    st = stuck_settings(workdir)
    sec = security_settings(workdir)
    rp = report_settings(workdir)
    mm = merge_mode(workdir)
    if st["mode"] not in ("handoff", "warn"):
        warnings.append(f"unknown stuck.mode {st['mode']!r}; using handoff")
    if mm == "kit" and not ck["pre_merge"]:
        warnings.append("merge_mode: kit with no checks.pre_merge — the kit merge runs with no checks")
    return {
        "redesign": True,
        "merge_mode": mm,
        "stuck_mode": st["mode"],
        "checks": [c["name"] for c in ck["pre_merge"]],
        "smoke": bool(ck["smoke"]["cmd"]),
        "audit_enabled": sec["audit"]["enabled"],
        "security_globs": sec["security_globs"],
        "slices": sl,
        "report": {"baselines": rp["baselines"]},
        "warnings": warnings,
    }


_GOOD_SEEN: dict = {}        # config path → (mtime_ns, size) of the last version that parsed (and was kept as last-good)
_PROBLEM: dict = {}          # config path → why the current config.yaml is not in use


def _atomic_write(p: Path, text: str) -> None:
    """v0.80.5: config.yaml is never left half-written (a crash or a second writer mid-write gave an unreadable file,
    which silently became "all defaults": no checks, no budgets)."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    from .fsutil import replace
    replace(tmp, p)


def config_problem(workdir: Path) -> str:
    """'' or why config.yaml is not in use right now (the last good version is)."""
    return _PROBLEM.get(str(Path(workdir) / ".agentickit" / "config.yaml"), "")


def load_config(workdir: Path) -> dict:
    p = workdir / ".agentickit" / "config.yaml"
    import copy
    # v0.22: deep copy — `dict(v)` turned list defaults (security_globs, post_edit) into {}.
    cfg = copy.deepcopy(DEFAULTS)
    if p.exists():
        key, good = str(p), p.with_name("config.last-good.yaml")
        raw = None
        try:
            text = p.read_text(encoding="utf-8")
            raw = yaml.safe_load(text) or {}
            if not isinstance(raw, dict):
                raise ValueError("the top level is not a mapping (key: value lines)")
            _PROBLEM.pop(key, None)
            try:   # keep this version as the last good one (once per change)
                st = p.stat()
                sig = (st.st_mtime_ns, st.st_size)
                if _GOOD_SEEN.get(key) != sig and text.strip():
                    _GOOD_SEEN[key] = sig
                    if not good.exists() or good.read_text(encoding="utf-8") != text:
                        good.write_text(text, encoding="utf-8")
            except OSError:
                pass
        except Exception as e:
            # v0.80.5: a typo in config.yaml used to mean "every setting back to its default" — checks off, budgets off,
            # auto-merge as shipped — with one line in a hidden console. Now the last version that parsed stays in use
            # and the daemon says so (health → problems, an alert).
            why = f"config.yaml can't be read ({type(e).__name__}: {str(e).splitlines()[0][:160]})"
            raw = None
            try:
                raw = yaml.safe_load(good.read_text(encoding="utf-8")) or {}
                if not isinstance(raw, dict):
                    raw = None
            except Exception:
                raw = None
            why += " — the last good version is in use until it is fixed" if raw is not None else " — defaults are in use until it is fixed"
            if _PROBLEM.get(key) != why:
                print(f"[config] {why}")
            _PROBLEM[key] = why
        for k, v in (raw or {}).items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def save_config(workdir: Path, cfg: dict) -> None:
    """Persist what changed in `cfg` relative to the current effective config — key by key, comment-
    preserving. v0.22: this used to dump the whole merged config (every default, no comments) into
    config.yaml on every queue pause/resume, freezing defaults so later releases could never change
    them. Keys removed from a section are written as null."""
    before = load_config(workdir)
    for section, val in cfg.items():
        old = before.get(section)
        if val == old:
            continue
        if isinstance(val, dict) and isinstance(old, dict):
            for k in set(val) | set(old):
                if val.get(k) != old.get(k):
                    set_section_option(workdir, section, k, val.get(k))
        elif isinstance(val, dict):
            for k, v in val.items():
                set_section_option(workdir, section, k, v)
        else:
            _set_top_level(workdir, section, val)


def _set_top_level(workdir: Path, key: str, value) -> None:
    p = workdir / ".agentickit" / "config.yaml"
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {} if p.exists() else {}
    raw[key] = value
    p.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(p, yaml.safe_dump(raw, sort_keys=False))


def load_modules(workdir: Path) -> list[dict]:
    """[{name, paths: [...], hint}] from .agentickit/modules.yaml."""
    p = workdir / ".agentickit" / "modules.yaml"
    if not p.exists():
        return []
    try:
        raw = yaml.safe_load(p.read_text()) or []
        return [m for m in raw if isinstance(m, dict) and m.get("name")]
    except Exception as e:
        print(f"[config] bad modules.yaml: {e}")
        return []


def router_settings(workdir) -> dict:
    """v0.21 router: {mode: shadow|auto|off, effort: bool, escalation: bool}."""
    c = load_config(workdir).get("router") or {}
    mode = str(c.get("mode", "auto")).lower()
    return {"mode": mode if mode in ("shadow", "auto", "off") else "auto",
            "effort": bool(c.get("effort", True)), "escalation": bool(c.get("escalation", True))}


def claude_settings(workdir) -> dict:
    c = load_config(workdir).get("claude") or {}
    ttl = str(c.get("stage_cache_ttl") or "5m").strip()
    return {"strict_mcp": bool(c.get("strict_mcp", True)),
            # v0.28: kit runs load project + local settings only — the user's synced plugins, user skills,
            # user CLAUDE.md and user settings stay out (measured: 10.7k fewer tokens per session start)
            "user_settings": bool(c.get("user_settings", False)),
            # v0.28: cwd / env / git status move out of the system prompt so every stage session shares it
            "static_prompt": bool(c.get("static_prompt", True)),
            # v0.28: one-shot stages (reviewers, qa, architect…) write the 5 m cache; resumed sessions keep 1 h
            "stage_cache_ttl": ttl if ttl in ("5m", "1h") else "5m",
            # v0.80.43 auto (default): `--permission-mode default` on a gateway project or when your settings pick
            # `auto` — the kit's own PermissionRequest hook decides, not Claude Code's auto-mode classifier (it runs on
            # the routed model and denies on its own errors). Or name a mode, or `inherit` to pass nothing.
            "permission_mode": str(c.get("permission_mode") or "auto").strip()}


def _settings_mode(workdir, user: bool) -> str:
    """permissions.defaultMode from the settings files a kit session loads ('' when none sets it)."""
    files = [Path(workdir) / ".claude" / "settings.local.json", Path(workdir) / ".claude" / "settings.json"]
    if user:
        files.append(Path.home() / ".claude" / "settings.json")
    for f in files:
        try:
            m = ((json.loads(f.read_text(encoding="utf-8")) or {}).get("permissions") or {}).get("defaultMode")
        except Exception:
            continue
        if m:
            return str(m)
    return ""


def permission_flags(workdir) -> list:
    cs = claude_settings(workdir)
    want = cs["permission_mode"]
    if want == "inherit":
        return []
    if want != "auto":
        return ["--permission-mode", want]
    if not_claude(workdir) or _settings_mode(workdir, cs["user_settings"]) == "auto":
        return ["--permission-mode", "default"]
    return []


def _main_provider(workdir):
    try:
        from .providers import main_provider
        return main_provider(Path(workdir))
    except Exception:
        return None


def not_claude(workdir) -> str:
    """v0.80.43 '' when this project's Claude Code sessions talk to Anthropic; else where they go instead: a gateway in
    Settings → Models, or a main provider (Settings → Providers: `main`, or every role routed to one)."""
    if is_gateway(models_endpoint(Path(workdir))):
        return "gateway"
    mp = _main_provider(workdir)
    return f"provider:{mp['id']}" if mp else ""


def project_claude_env(workdir) -> dict:
    """The env that points a kit-made Claude call at this project's models: the gateway's, else the main provider's."""
    env = endpoint_env(Path(workdir))
    if not is_gateway(models_endpoint(Path(workdir))):
        mp = _main_provider(workdir)
        if mp:
            from .providers import env_for
            env = {**env, **env_for(Path(workdir), mp)}
    return env


def plan_applies(workdir) -> tuple[bool, str]:
    """v0.80.43 does the Claude plan of the person logged into Claude Code on this PC bind this project? Not when its
    models run on a gateway (the gateway's limits apply, not the plan's), nor when every role runs on another agent tool.
    Seen live: a project running a non-Claude model through an internal gateway paused at the logged-in user's Claude plan limit."""
    try:
        if is_gateway(models_endpoint(Path(workdir))):
            return False, "this project's models run on your gateway, so the Claude plan doesn't limit it"
        mp = _main_provider(workdir)
        if mp:
            return False, f"this project runs on the provider {mp.get('label') or mp['id']}, so the Claude plan doesn't limit it"
        ca = (load_config(Path(workdir)).get("cli_agents") or {})
        d = ca.get("default")
        tool = (d.get("tool") if isinstance(d, dict) else d) or ""
        if ca.get("enabled") and tool:
            return False, f"every role runs on {tool}, so the Claude plan doesn't limit this project"
    except Exception:
        pass
    return True, ""


def lean_flags(workdir, stage: bool = False) -> list:
    """v0.28: Claude Code flags every kit-launched session gets (manager, stages, helpers)."""
    cs = claude_settings(workdir)
    out = []
    if not cs["user_settings"]:
        out += ["--setting-sources", "project,local"]
    if cs["static_prompt"]:
        out += ["--exclude-dynamic-system-prompt-sections"]
    out += permission_flags(workdir)
    if stage:
        # a stage is one role — it never fans out (each subagent re-pays the whole cold prefix)
        out += ["--disallowedTools", "Task", "--disallowedTools", "Agent"]
    return out


RESUMED_ROLES = ("coder", "manager")


def stage_ttl(workdir, role: str) -> str:
    """v0.28: the prompt-cache TTL for a session of `role` (CLAUDE_CODE_PROMPT_CACHE_TTL)."""
    return "1h" if role in RESUMED_ROLES else claude_settings(workdir)["stage_cache_ttl"]
