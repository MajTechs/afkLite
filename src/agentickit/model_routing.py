"""Per-role / per-tier model routing for native runs (UPGRADES §30, 2026-10-02).

The manager runs as `claude -p --model <m>`; each pipeline stage is a subagent the
manager launches with the Agent tool, whose `model` parameter overrides the
subagent's frontmatter. So routing has two halves:

  1. the manager's model  -> passed on the command line by NativeRunner.run()
  2. each stage's model   -> a "Model routing" block injected into the manager prompt

The table lives in `<workdir>/.agentickit/models.json` and is re-read at every task
start, so editing it never needs a daemon restart. Values are model aliases the
Claude Code CLI and the Agent tool both accept (sonnet / opus / haiku / fable) or
the token "@heavy", which resolves to `heavy_pool`. Flip `heavy_pool` between
"opus" and "fable" to move the expensive stages onto whichever usage limit has
room. A task may override the manager model (`model`) and the heavy pool (`heavy`).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

ROLES = ("architect", "coder", "researcher", "qa", "reviewer", "ux-reviewer", "security-auditor",
         "git-agent", "epic-reviewer", "planner", "librarian")
TIERS = ("full", "standard", "light")
ALIASES = ("sonnet", "opus", "haiku", "fable")
# v0.21 router: effort per role per tier. Claude Code 2.1.302 verified on 2026-10-20: `--effort` on the
# manager's `claude -p` sets the session default (subagents inherit it), the Agent tool's `effort`
# parameter overrides it per subagent, and CLAUDE_CODE_EFFORT_LEVEL in the environment beats both —
# so the runner strips that env var and passes the flag + prompt rows instead. `max` is accepted by
# the flag / Agent tool but never by settings files; the table caps automatic choices at xhigh.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
AUTO_EFFORT_CAP = "xhigh"
# Asymmetric review (v0.21): judgement roles are resolved one tier UP from the ticket's tier. v0.23
# tables (`"v": 23`) store the EFFECTIVE value per ticket tier instead (the step up is baked into the
# rows, which is what the human reads and edits), so `asymmetric_review` is false there.
REVIEW_ROLES = ("reviewer", "ux-reviewer", "qa", "security-auditor", "epic-reviewer")
# Escalation never touches the clerical roles.
NO_ESCALATE = ("git-agent", "librarian", "researcher")
# UPGRADES §50: roles that must never run on Haiku (judgement work). A haiku pick for
# these is substituted with sonnet and a routing warning is surfaced in the prompt block.
NEVER_HAIKU = ("reviewer", "ux-reviewer", "security-auditor", "epic-reviewer", "librarian", "git-agent", "planner")

TABLE_VERSION = 25

DEFAULT_TABLE: dict = {
    "v": TABLE_VERSION,
    "_doc": ("Model and effort per role and ticket tier (light / standard / full). Values are what runs for a "
             "ticket of that tier — review roles already sit one tier up. '@heavy' = heavy_pool (opus, or fable "
             "when the shared weekly plan window is tight, see heavy_switch). null = the stage is skipped. "
             "Read at every task start; edit freely."),
    "heavy_pool": "opus",
    # v0.23: spend Fable's own weekly window instead of the shared one when that one is nearly used up
    "heavy_switch": {"enabled": True, "to": "fable", "when_weekly_pct": 80, "unless_target_pct": 90},
    "asymmetric_review": False,
    "manager": {"light": "sonnet", "standard": "sonnet", "full": "sonnet"},
    "roles": {
        "architect":        {"light": None,     "standard": "sonnet", "full": "@heavy"},
        "coder":            {"light": "sonnet", "standard": "sonnet", "full": "@heavy"},   # v24: standard on sonnet
        "researcher":       {"light": "haiku",  "standard": "haiku",  "full": "sonnet"},
        "qa":               {"light": "sonnet", "standard": "sonnet", "full": "sonnet"},
        "reviewer":         {"light": "sonnet", "standard": "sonnet", "full": "@heavy"},   # v25: standard on sonnet
        "ux-reviewer":      {"light": "sonnet", "standard": "sonnet", "full": "sonnet"},
        "security-auditor": {"light": "sonnet", "standard": "sonnet", "full": "@heavy"},
        "git-agent":        {"light": "sonnet", "standard": "sonnet", "full": "sonnet"},
        "epic-reviewer":    {"light": "@heavy", "standard": "@heavy", "full": "@heavy"},
        "planner":          {"light": "@heavy", "standard": "@heavy", "full": "@heavy"},
        "librarian":        {"light": "sonnet", "standard": "sonnet", "full": "sonnet"},
    },
    "effort": {
        "manager":          {"light": "low",    "standard": "medium", "full": "medium"},
        "architect":        {"light": "low",    "standard": "high",   "full": "high"},
        "coder":            {"light": "medium", "standard": "medium", "full": "high"},
        "researcher":       {"light": "high",   "standard": "high",   "full": "medium"},
        "qa":               {"light": "medium", "standard": "high",   "full": "high"},
        "reviewer":         {"light": "high",   "standard": "medium", "full": "high"},
        "ux-reviewer":      {"light": "medium", "standard": "medium", "full": "medium"},
        "security-auditor": {"light": "high",   "standard": "high",   "full": "high"},
        "git-agent":        {"light": "low",    "standard": "low",    "full": "low"},
        "epic-reviewer":    {"light": "high",   "standard": "high",   "full": "high"},
        "planner":          {"light": "high",   "standard": "high",   "full": "high"},
        "librarian":        {"light": "low",    "standard": "low",    "full": "low"},
    },
    # v0.23 (Q2): the researcher starts on Haiku·high and moves to this when Haiku keeps missing
    # (re-asks / low-confidence answers above `max_reask_pct` of the last `window` runs, or a Haiku
    # request crossed the 100k price line).
    "researcher_fallback": {"model": "sonnet", "effort": "medium", "max_reask_pct": 20, "window": 20},
    # v0.23 (Q15): prices per million tokens and context windows. First substring match wins; a custom
    # endpoint's models get their own rows here (Settings → Models), so no code change is needed.
    "pricing": [
        {"match": "fable",     "in": 10.0, "out": 50.0, "cache_read": 0.25, "cache_write_5m": 12.50, "cache_write_1h": 20.0, "window": 1000000},
        {"match": "mythos",    "in": 10.0, "out": 50.0, "cache_read": 0.25, "cache_write_5m": 12.50, "cache_write_1h": 20.0, "window": 1000000},
        {"match": "opus-5-5",  "in": 4.0,  "out": 20.0, "cache_read": 0.20, "cache_write_5m": 5.0,   "cache_write_1h": 8.0,  "window": 1000000},
        {"match": "opus-4",    "in": 5.0,  "out": 25.0, "cache_read": 0.50, "cache_write_5m": 6.25,  "cache_write_1h": 10.0, "window": 1000000},
        {"match": "opus-5",    "in": 5.0,  "out": 25.0, "cache_read": 0.50, "cache_write_5m": 6.25,  "cache_write_1h": 10.0, "window": 1000000},
        {"match": "opus",      "in": 4.0,  "out": 20.0, "cache_read": 0.20, "cache_write_5m": 5.0,   "cache_write_1h": 8.0,  "window": 1000000},
        {"match": "sonnet-4",  "in": 3.0,  "out": 15.0, "cache_read": 0.30, "cache_write_5m": 3.75,  "cache_write_1h": 6.0,  "window": 1000000},
        {"match": "sonnet-5-5","in": 2.0,  "out": 10.0, "cache_read": 0.10, "cache_write_5m": 2.50,  "cache_write_1h": 4.0,  "window": 1000000},
        {"match": "sonnet",    "in": 2.0,  "out": 10.0, "cache_read": 0.10, "cache_write_5m": 2.50,  "cache_write_1h": 4.0,  "window": 1000000},
        {"match": "haiku-4",   "in": 1.0,  "out": 5.0,  "cache_read": 0.10, "cache_write_5m": 1.25,  "cache_write_1h": 2.0,  "window": 200000},
        {"match": "haiku",     "in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write_5m": 0.125, "cache_write_1h": 0.20, "window": 1000000,   # Haiku 5.5: a native 1M window
         "over": {"prompt_tokens": 100000, "factor": 5.0}},
    ],
    # v0.23 (Q6): adjustments by the ticket's `kind:` line (human-declared, so they apply in every router mode;
    # a manual `tier:` line still wins over force_tier).
    "kinds": {
        "bug":       {"effort_shift": {"coder": 1}, "note": "Bug: qa must reproduce the failure BEFORE the fix and show it passing after."},
        "docs":      {"force_tier": "light", "skip": ["architect", "qa"]},
        "chore":     {"force_tier": "light", "skip": ["architect", "qa"]},
        "research":  {"roles": {"coder": "sonnet"}, "note": "Research-heavy: every lookup goes through the researcher; the coder works from its notes."},
        "data":      {"roles": {"coder": "sonnet"}, "note": "Data/catalog work: lookups through the researcher; batch them, cache results in .brain/research/."},
        "refactor":  {"suggest_tier": "full", "effort": {"reviewer": "xhigh"}},
        "migration": {"suggest_tier": "full", "effort": {"reviewer": "xhigh"}},
    },
    # v0.23 (Q7): manager profiles. A ticket's `kind:` or `module:` picks one; none matches → the general
    # manager. Each profile adds its rules file (claude_templates/managers/<name>.md) and its stages.
    "profiles": {
        "frontend": {"modules": ["web", "ui", "frontend", "client", "app", "site", "dashboard"], "kinds": ["ui", "frontend"],
                     "add": ["ux-reviewer"]},
        "backend":  {"modules": ["api", "server", "backend", "core", "db", "auth", "worker"], "kinds": ["backend", "api"]},
        "data":     {"modules": ["data", "catalog", "scrape", "etl", "pipeline", "import", "crawl"], "kinds": ["research", "data"]},
        "docs":     {"modules": ["docs", "doc", "content", "copy"], "kinds": ["docs", "chore"]},
    },
}

# The v0.21 defaults: on migration to v23, a cell still holding exactly this value was never edited by the
# human and takes the new default; an edited cell is kept.
_V21_ROLES = {"architect": {"full": "@heavy", "standard": "sonnet", "light": "sonnet"},
              "coder": {"full": "@heavy", "standard": "@heavy", "light": "@heavy"},
              "qa": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"},
              "reviewer": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"},
              "security-auditor": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"},
              "git-agent": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"},
              "epic-reviewer": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"},
              "librarian": {"full": "sonnet", "standard": "sonnet", "light": "sonnet"}}
_V21_EFFORT = {"manager": {"full": "medium", "standard": "medium", "light": "low"},
               "architect": {"full": "high", "standard": "medium", "light": "low"},
               "coder": {"full": "high", "standard": "medium", "light": "medium"},
               "qa": {"full": "high", "standard": "high", "light": "medium"},
               "reviewer": {"full": "xhigh", "standard": "high", "light": "high"},
               "security-auditor": {"full": "xhigh", "standard": "high", "light": "high"},
               "git-agent": {"full": "low", "standard": "low", "light": "low"},
               "epic-reviewer": {"full": "xhigh", "standard": "high", "light": "high"},
               "librarian": {"full": "low", "standard": "low", "light": "low"}}


def migrate_table(t: dict) -> tuple[dict, list[str]]:
    """v21 (or older) table → v23. Untouched default cells take the new defaults, edited ones are kept;
    new roles and sections are added. Returns (table, notes)."""
    import copy
    notes: list[str] = []
    if int(t.get("v") or 0) >= TABLE_VERSION:
        return t, notes
    if int(t.get("v") or 0) in (23, 24):
        # v0.80.63 (v24): the standard-tier coder runs on sonnet. On two projects the coder on opus was 75–80 % of all
        # spend. v0.80.69 (v25): so does the standard-tier reviewer (it reads a diff; full tier keeps the heavy model).
        # An untouched cell moves, one you changed stays.
        new = copy.deepcopy(t)
        for role, since in (("coder", 23), ("reviewer", 24)):
            if int(t.get("v") or 0) > since:
                continue
            row = new.setdefault("roles", {}).setdefault(role, {})
            if row.get("standard", "@heavy") == "@heavy":
                row["standard"] = "sonnet"
                notes.append(f"{role}.standard @heavy → sonnet (the new default; set it back in Settings → Agents & models)")
            elif row.get("standard") != "sonnet":
                notes.append(f"kept your roles {role}.standard = {row.get('standard')}")
        new["v"] = TABLE_VERSION
        return new, notes
    old_asym = bool(t.get("asymmetric_review", True))
    new = copy.deepcopy(DEFAULT_TABLE)
    new["heavy_pool"] = t.get("heavy_pool", new["heavy_pool"])
    for sect, old_def in (("roles", _V21_ROLES), ("effort", _V21_EFFORT)):
        cur = t.get(sect) if isinstance(t.get(sect), dict) else {}
        for role, row in cur.items():
            if not isinstance(row, dict):
                continue
            for tier, val in row.items():
                if tier not in TIERS:
                    continue
                if val != (old_def.get(role) or {}).get(tier):
                    # an edited cell: keep it; in an asymmetric v21 table a review role's cell applied one tier
                    # BELOW its key, so move it there
                    tgt = tier
                    if old_asym and role in REVIEW_ROLES and role != "ux-reviewer":
                        tgt = TIERS[min(len(TIERS) - 1, TIERS.index(tier) + 1)] if tier != "light" else None
                    if tgt:
                        new[sect].setdefault(role, {})[tgt] = val
                        notes.append(f"kept your {sect[:-1] if sect == 'roles' else 'effort'} {role}.{tgt} = {val}")
    if isinstance(t.get("manager"), dict):
        for tier, val in t["manager"].items():
            if tier in TIERS and val != "sonnet":
                new["manager"][tier] = val; notes.append(f"kept your manager.{tier} = {val}")
    for k, v in t.items():
        if k not in new and not k.startswith("_"):
            new[k] = v
    return new, notes


def table_path(workdir: Path) -> Path:
    return workdir / ".agentickit" / "models.json"


# --- v0.23 (Q15): prices + context windows come from the table's `pricing` rows (editable per project) ---
_FALLBACK_PRICE = {"match": "", "in": 2.0, "out": 10.0, "cache_read": 0.10, "cache_write_5m": 2.50,
                   "cache_write_1h": 4.0, "window": 200000}   # unknown model: sonnet-ish, conservative window
_price_src: dict = {"workdir": None, "mtime": -1.0, "rows": None}


def set_pricing_source(workdir: Path | None) -> None:
    """The daemon points pricing at its project's models.json (edits there apply live)."""
    _price_src.update({"workdir": Path(workdir) if workdir else None, "mtime": -1.0, "rows": None})


def custom_price_rows(workdir: Path) -> list[dict]:
    """v0.24: Settings → Models → custom models (config `models.custom`) as pricing rows. Exact id match
    first (they go in front of the table's rows); a model with no prices costs $0 (local models)."""
    try:
        from .config_file import models_endpoint
        rows = []
        for c in models_endpoint(workdir)["custom"]:
            f = lambda k: float(c.get(k) or 0)
            rows.append({"match": str(c["id"]).strip(), "in": f("in"), "out": f("out"), "cache_read": f("cache_read"),
                         "cache_write_5m": f("cache_write_5m") or f("in"), "cache_write_1h": f("cache_write_1h") or f("in"),
                         "window": int(c.get("window") or 200000), "max_output": int(c.get("max_output") or 0),
                         "custom": True})
        try:   # v0.41: models of Settings → Providers (local ones cost $0)
            from .providers import price_rows as _ppr
            rows += _ppr(workdir)
        except Exception:
            pass
        return rows
    except Exception:
        return []


def pricing_rows() -> list[dict]:
    wd = _price_src.get("workdir")
    if wd is not None:
        p = table_path(wd)
        cfgp = Path(wd) / ".agentickit" / "config.yaml"
        pvp = Path(wd) / ".agentickit" / "providers.json"
        try:
            mt = (p.stat().st_mtime if p.exists() else 0.0, cfgp.stat().st_mtime if cfgp.exists() else 0.0,
                  pvp.stat().st_mtime if pvp.exists() else 0.0)
        except OSError:
            mt = (0.0, 0.0, 0.0)
        if _price_src["rows"] is None or mt != _price_src["mtime"]:
            rows = (load_table(wd).get("pricing") if p.exists() else None) or DEFAULT_TABLE["pricing"]
            rows = custom_price_rows(wd) + [r for r in rows if isinstance(r, dict) and r.get("match")]
            _price_src.update({"rows": rows, "mtime": mt})
        return _price_src["rows"] or DEFAULT_TABLE["pricing"]
    return DEFAULT_TABLE["pricing"]


def price_row(model: str) -> dict:
    """First row whose `match` is a substring of the model id (rows are ordered specific → generic)."""
    m = (model or "").lower()
    if m.startswith("cli"):   # v0.80.5 a turn on another agent tool is billed by that tool's plan: tokens count, $ don't
        return {**_FALLBACK_PRICE, "in": 0.0, "out": 0.0, "cache_read": 0.0, "cache_write_5m": 0.0, "cache_write_1h": 0.0, "plan": True}
    rows = pricing_rows()
    for r in rows:   # a custom model matches exactly before any substring row
        if r.get("custom") and str(r.get("match") or "").lower() == m:
            return {**_FALLBACK_PRICE, **r}
    for r in rows:
        if not r.get("custom") and str(r.get("match") or "").lower() in m:
            return {**_FALLBACK_PRICE, **r}
    return dict(_FALLBACK_PRICE)


def turn_cost(model: str, inp: int = 0, out: int = 0, cr: int = 0, cw: int = 0, c1h: int = 0, c5m: int = 0) -> float:
    """$ for one assistant turn. Cache writes split by TTL when the split is known (else all 5 m);
    a row's `over` tier (Haiku 5.5: ×5 on the whole request above 100k prompt tokens) is applied."""
    r = price_row(model)
    split = c1h + c5m
    w = (c5m * r["cache_write_5m"] + c1h * r["cache_write_1h"] + max(0, cw - split) * r["cache_write_5m"]) if split else cw * r["cache_write_5m"]
    usd = (inp * r["in"] + out * r["out"] + cr * r["cache_read"] + w) / 1e6
    ov = r.get("over") or {}
    if ov and (inp + cr + cw) > int(ov.get("prompt_tokens") or 0):
        usd *= float(ov.get("factor") or 1.0)
    return usd


def merge_table_edit(table: dict, edit: dict) -> dict:
    """Apply a dashboard grid edit (roles / effort / manager / heavy_pool) onto the full table.
    A cell sent as "" or null removes the override (the default row applies again). Every other
    section — pricing, kinds, profiles, heavy_switch, researcher_fallback, v — is kept as is."""
    import copy
    out = copy.deepcopy(table if isinstance(table, dict) else DEFAULT_TABLE)
    for sec in ("roles", "effort"):
        rows = edit.get(sec)
        if not isinstance(rows, dict):
            continue
        dst = out.setdefault(sec, {})
        for role, row in rows.items():
            if not isinstance(row, dict):
                continue
            cur = dst.get(role)
            cur = dict(cur) if isinstance(cur, dict) else ({t: cur for t in TIERS} if isinstance(cur, str) else {})
            for tier, val in row.items():
                if tier not in TIERS:
                    continue
                if val in ("", None):
                    cur.pop(tier, None)
                elif sec == "roles" and val == "skip":   # v0.63: the picker's "skip this stage" (null)
                    cur[tier] = None
                else:
                    cur[tier] = str(val)
            if cur:
                dst[role] = cur
            else:
                dst.pop(role, None)
    if isinstance(edit.get("manager"), dict):
        m = dict(out.get("manager") or {})
        for tier, val in edit["manager"].items():
            if tier in TIERS and val:
                m[tier] = str(val)
        out["manager"] = m
    if edit.get("heavy_pool"):
        out["heavy_pool"] = str(edit["heavy_pool"])
    out["v"] = max(int(out.get("v") or 0), TABLE_VERSION)
    return out


def result_cost(evt: dict) -> float:
    """Cost of a finished `claude -p` from its result envelope. Claude Code prices models it doesn't
    know at its own default rate, so for any model with a custom price row (Settings → Your models)
    the kit recomputes that model's share from `modelUsage` with your prices (v0.24)."""
    total = float(evt.get("total_cost_usd") or 0.0)
    mu = evt.get("modelUsage")
    if not isinstance(mu, dict) or not mu:
        return total
    custom = {str(r.get("match")) for r in pricing_rows() if r.get("custom")}
    if not any(m in custom for m in mu):
        return total
    out = 0.0
    for m, u in mu.items():
        if not isinstance(u, dict):
            continue
        if m in custom:
            out += turn_cost(m, int(u.get("inputTokens") or 0), int(u.get("outputTokens") or 0),
                             int(u.get("cacheReadInputTokens") or 0), int(u.get("cacheCreationInputTokens") or 0))
        else:
            out += float(u.get("costUSD") or 0.0)
    return round(out, 6)


PRICE_KEYS = ("in", "out", "cache_read", "cache_write_5m", "cache_write_1h", "window", "over")


def pricing_diff(workdir: Path) -> list[dict]:
    """v0.74.3: the project's price rows that differ from the kit's current ones (same `match`) — a project keeps the
    copy written when it was set up, so a later window or price change never reaches it on its own."""
    p = table_path(Path(workdir))
    if not p.exists():
        return []
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cur = {r["match"]: r for r in DEFAULT_TABLE["pricing"]}
    out = []
    for r in t.get("pricing") or []:
        if not isinstance(r, dict) or r.get("custom") or r.get("match") not in cur:
            continue
        ch = {k: [r.get(k), cur[r["match"]].get(k)] for k in PRICE_KEYS if r.get(k) != cur[r["match"]].get(k)}
        if ch:
            out.append({"match": r["match"], "changes": ch})
    have = {r.get("match") for r in t.get("pricing") or [] if isinstance(r, dict)}
    out += [{"match": m, "changes": {"added": [None, True]}} for m in cur if m not in have and t.get("pricing")]
    return out


def pricing_refresh(workdir: Path) -> dict:
    """Replace the kit's own price rows with the current ones (your custom rows stay; a backup is kept)."""
    p = table_path(Path(workdir))
    t = json.loads(p.read_text(encoding="utf-8"))
    p.with_name(f"models.before-prices-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8")
    mine = [r for r in t.get("pricing") or [] if isinstance(r, dict) and (r.get("custom") or r.get("match") not in
                                                                         {x["match"] for x in DEFAULT_TABLE["pricing"]})]
    t["pricing"] = mine + [dict(r) for r in DEFAULT_TABLE["pricing"]]
    p.write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8")
    _price_src.update({"rows": None, "mtime": -1.0})
    return {"ok": True, "kept": [r.get("match") for r in mine]}


def load_table(workdir: Path) -> dict:
    """The routing table; written with defaults on first use. A malformed file
    falls back to the defaults (logged) rather than failing the run."""
    p = table_path(workdir)
    if not p.exists():
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(DEFAULT_TABLE, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            print(f"[routing] could not write default {p}: {e}")
        return DEFAULT_TABLE
    try:
        t = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(t, dict) or not isinstance(t.get("roles"), dict):
            raise ValueError("missing 'roles'")
        if int(t.get("v") or 0) < TABLE_VERSION:
            # v0.23: migrate once (untouched defaults take the new table, edits are kept), with a backup
            t2, notes = migrate_table(t)
            try:
                p.with_suffix(".v21.json" if int(t.get("v") or 0) < 23 else f".v{int(t.get('v'))}.json").write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8")
                p.write_text(json.dumps(t2, indent=2) + "\n", encoding="utf-8")
                print(f"[routing] migrated {p} to v{TABLE_VERSION}" + (f" ({'; '.join(notes)})" if notes else ""))
            except OSError as e:
                print(f"[routing] could not migrate {p}: {e}")
            t = t2
        return t
    except Exception as e:
        print(f"[routing] {p} unreadable ({e}); using defaults")
        return DEFAULT_TABLE


DEFAULT_TIER = "standard"   # v0.80.57 a ticket with no `tier:` line


def ticket_tier(detail: str) -> str:
    """`tier: X` detail line of a ticket. v0.80.57: a ticket without one is standard (was full: every such ticket went to
    the manager with the heaviest models — on two projects 37 of 47 and 27 of 33 runs, most of them suggested standard)."""
    m = re.search(r"^\s*tier\s*:\s*(\w+)", detail or "", re.I | re.M)
    t = m.group(1).lower() if m else DEFAULT_TIER
    return t if t in TIERS else DEFAULT_TIER


def tier_up(tier: str, steps: int = 1) -> str:
    """light → standard → full (saturates)."""
    i = TIERS.index(tier) if tier in TIERS else 0
    return TIERS[max(0, i - steps)]


def effort_up(effort: str, steps: int = 1, cap: str = AUTO_EFFORT_CAP) -> str:
    """low → medium → high → xhigh (saturates at `cap`)."""
    i = EFFORTS.index(effort) if effort in EFFORTS else 1
    if steps < 0:   # v0.34: `effort: -1` on a ticket lowers it
        return EFFORTS[max(0, i + steps)]
    j = min(i + steps, EFFORTS.index(cap))
    return EFFORTS[max(i, j)] if effort in EFFORTS else EFFORTS[j]


def _valid_effort(e) -> str | None:
    e = str(e or "").strip().lower()
    return e if e in EFFORTS else None


def _valid(model: str | None) -> str | None:
    if not model:
        return None
    m = str(model).strip().lower()
    # aliases, or full ids such as claude-fable-5-1 / claude-opus-5-5
    return m if (m in ALIASES or re.fullmatch(r"claude-[a-z0-9.\-]+", m)) else None


def pick_profile(t: dict, kind: str = "", module: str = "") -> str:
    """v0.23 (Q7): the manager profile for a ticket — by `kind:` first, then by module name; '' = general."""
    kind = (kind or "").lower(); module = (module or "").lower()
    profs = t.get("profiles") if isinstance(t.get("profiles"), dict) else {}
    for name, pr in profs.items():
        if kind and kind in [k.lower() for k in (pr.get("kinds") or [])]:
            return name
    toks = set(re.split(r"[^a-z0-9]+", module)) - {""}
    for name, pr in profs.items():
        if toks & {m.lower() for m in (pr.get("modules") or [])}:      # whole words: "build" is not "ui"
            return name
    return ""


def heavy_switch(t: dict, plan_snapshot: dict | None = None) -> tuple[str | None, str]:
    """v0.23 (Q5): (model, why) when the shared weekly window is tight and the target's own window is not."""
    hs = t.get("heavy_switch") if isinstance(t.get("heavy_switch"), dict) else {}
    if not hs.get("enabled"):
        return None, ""
    snap = plan_snapshot
    if snap is None:
        try:
            from . import plan as _plan
            snap = _plan.snapshot()
        except Exception:
            snap = {}
    wins = {w.get("key"): w for w in (snap or {}).get("windows") or []}
    weekly = wins.get("7d") or {}
    target = str(hs.get("to") or "fable")
    tw = next((w for k, w in wins.items() if k and k.startswith("7d:") and target in k.lower()), None)
    if float(weekly.get("pct") or 0) >= float(hs.get("when_weekly_pct") or 80) and \
            (tw is None or float(tw.get("pct") or 0) < float(hs.get("unless_target_pct") or 90)):
        return target, f"shared weekly window at {round(float(weekly.get('pct') or 0))}% — heavy work moved to {target}"
    return None, ""


def resolve(workdir: Path, tier: str, manager_override: str | None = None,
            heavy_override: str | None = None, allow_custom: bool = False,
            effort_shift: int = 0, manager_effort_override: str | None = None,
            kind: str = "", module: str = "", plan_snapshot: dict | None = None) -> dict:
    """{'manager', 'roles': {role: model}, 'efforts': {role: effort}, 'manager_effort', 'tier', 'heavy',
    'review_tier', 'skip': [roles], 'profile', 'notes': [...], 'warnings': [...]}.

    v0.23: rows hold the effective value per ticket tier (review roles already one tier up); null skips a
    stage; `kind` applies the table's kind rules; `module`/`kind` pick a manager profile (which can add
    stages, e.g. the ux-reviewer for frontend); the heavy pool can switch to Fable when the shared weekly
    plan window is tight; the researcher falls back to Sonnet when Haiku keeps missing. Older (v21)
    tables keep their asymmetric lookup. Unknown values are dropped (that role keeps its frontmatter
    default). With allow_custom (a gateway endpoint) any non-empty model id string is accepted."""
    t = load_table(workdir)
    tier = tier if tier in TIERS else "full"
    kind = (kind or "").strip().lower()
    def _custom(v):   # v0.74.2: None / "None" / "null" is no model (str(None) launched stages with --model None)
        t = "" if v is None else str(v).strip()
        return None if t.lower() in ("", "none", "null", "~") else t
    _ok = _custom if allow_custom else _valid
    notes: list[str] = []
    heavy = _ok(heavy_override) or _ok(t.get("heavy_pool")) or "opus"
    if not heavy_override and not allow_custom:
        sw, why = heavy_switch(t, plan_snapshot)
        if sw:
            heavy = sw; notes.append(why)
    asym = bool(t.get("asymmetric_review", int(t.get("v") or 0) < TABLE_VERSION))
    review_tier = tier_up(tier) if asym else tier
    krule = ((t.get("kinds") or {}).get(kind) or {}) if kind else {}
    profile = pick_profile(t, kind, module)
    pr = ((t.get("profiles") or {}).get(profile) or {}) if profile else {}

    def pick(entry, at_tier=None):
        v = entry.get(at_tier or tier) if isinstance(entry, dict) else entry
        return heavy if v == "@heavy" else _ok(v)

    roles: dict[str, str] = {}
    skip: list[str] = []
    warnings: list[str] = []
    rows = t.get("roles") or {}
    for r in ROLES:
        entry = rows.get(r, DEFAULT_TABLE["roles"].get(r))
        rt = review_tier if r in REVIEW_ROLES else tier
        if isinstance(entry, dict) and rt in entry and entry[rt] is None:
            skip.append(r); continue
        m = pick(entry or {}, rt)
        if r in (krule.get("roles") or {}):
            m = pick({rt: krule["roles"][r]}, rt)
        if m == "haiku" and r in NEVER_HAIKU:
            warnings.append(f"{r} must not run on Haiku — using sonnet instead")
            m = "sonnet"
        if m:
            roles[r] = m
    for r in krule.get("skip") or []:
        if r in roles:
            roles.pop(r, None); skip.append(r)
    if "ux-reviewer" in roles and "ux-reviewer" not in (pr.get("add") or []):
        roles.pop("ux-reviewer", None)           # only frontend-type profiles review UX/UI
    kit_roles = {}
    for r in ("planner", "epic-reviewer", "librarian"):
        if r in roles:
            kit_roles[r] = roles.pop(r)           # never dispatched by a ticket's manager (the kit runs them)
    manager = _ok(manager_override) or pick(t.get("manager", {}))
    etab = t.get("effort") if isinstance(t.get("effort"), dict) else DEFAULT_TABLE["effort"]
    efforts: dict[str, str] = {}
    for r in list(roles) + list(kit_roles):
        row = etab.get(r) or DEFAULT_TABLE["effort"].get(r) or {}
        rt = review_tier if r in REVIEW_ROLES else tier
        e = _valid_effort(row.get(rt) if isinstance(row, dict) else row) or \
            _valid_effort((DEFAULT_TABLE["effort"].get(r) or {}).get(rt)) or "medium"
        if r in (krule.get("effort") or {}):
            e = _valid_effort(krule["effort"][r]) or e
        ks = (krule.get("effort_shift") or {}).get(r)
        if ks:
            e = effort_up(e, int(ks))
        if effort_shift and r not in NO_ESCALATE:
            e = effort_up(e, effort_shift)
        efforts[r] = e
    # Q2: researcher on Haiku until it keeps missing
    if roles.get("researcher") == "haiku":
        fb = t.get("researcher_fallback") or {}
        st = researcher_stats(workdir, int(fb.get("window") or 20))
        if st["n"] >= 5 and (st["reask_pct"] > float(fb.get("max_reask_pct") or 20) or st["over_cliff"]):
            roles["researcher"] = _ok(fb.get("model") or "sonnet") or "sonnet"
            efforts["researcher"] = _valid_effort(fb.get("effort")) or "medium"
            notes.append(f"researcher on {roles['researcher']}: Haiku re-ask rate {st['reask_pct']}% over the last {st['n']} runs"
                         + (" and a request crossed the 100k price line" if st["over_cliff"] else ""))
    mrow = etab.get("manager") or DEFAULT_TABLE["effort"]["manager"]
    manager_effort = (_valid_effort(manager_effort_override)
                      or _valid_effort(mrow.get(tier) if isinstance(mrow, dict) else mrow)
                      or DEFAULT_TABLE["effort"]["manager"][tier])
    if effort_shift and not manager_effort_override:
        manager_effort = effort_up(manager_effort, effort_shift)
    if krule.get("note"):
        notes.append(krule["note"])
    return {"manager": manager, "roles": roles, "tier": tier, "heavy": heavy, "warnings": warnings,
            "efforts": efforts, "manager_effort": manager_effort, "review_tier": review_tier,
            "effort_shift": int(effort_shift or 0), "skip": sorted(set(skip)), "profile": profile, "kit_roles": kit_roles,
            "kind": kind, "notes": notes, "force_tier": krule.get("force_tier"), "suggest_tier": krule.get("suggest_tier")}


STATS = ".agentickit/researcher_stats.jsonl"


def record_researcher(workdir: Path, task_id: str, model: str, spawns: int, low_conf: int, max_ctx: int) -> None:
    """One line per run that used the researcher: re-ask = more than one dispatch, or a low-confidence answer."""
    try:
        p = Path(workdir) / STATS
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"task": task_id, "model": model, "spawns": spawns, "low_conf": low_conf,
                                 "max_ctx": max_ctx}) + "\n")
    except Exception:
        pass


def researcher_stats(workdir: Path, window: int = 20, guard: int = 80000) -> dict:
    p = Path(workdir) / STATS
    rows = []
    try:
        for ln in p.read_text(encoding="utf-8").splitlines()[-200:]:
            try:
                r = json.loads(ln)
                if r.get("model") == "haiku":
                    rows.append(r)
            except Exception:
                pass
    except Exception:
        pass
    rows = rows[-window:]
    n = len(rows)
    # v0.23: a run whose researcher crossed the context guard counts as a re-ask too (it needed more room)
    reask = sum(1 for r in rows if int(r.get("spawns") or 0) > 1 or int(r.get("low_conf") or 0) > 0
                or int(r.get("max_ctx") or 0) > guard)
    return {"n": n, "reask_pct": round(100 * reask / n) if n else 0,
            "over_guard": sum(1 for r in rows if int(r.get("max_ctx") or 0) > guard),
            "over_cliff": any(int(r.get("max_ctx") or 0) > 100000 for r in rows)}


OPTIONAL_AGENTS = ("researcher", "ux-reviewer", "planner")   # added in v0.23 — older projects lack the files


def has_agent(workdir: Path, name: str) -> bool:
    """A subagent definition the run can use: the project's .claude/agents or the user's ~/.claude/agents."""
    return (Path(workdir) / ".claude" / "agents" / f"{name}.md").exists() or \
        (Path.home() / ".claude" / "agents" / f"{name}.md").exists()


def drop_missing_agents(workdir: Path, routing: dict) -> dict:
    """v0.23: a project initialised before v0.23 has no researcher / ux-reviewer files until
    `afk agents sync`. Route only what exists — otherwise the web guard would leave nobody
    able to search. Mutates and returns `routing`; adds a warning naming the fix."""
    missing = [r for r in OPTIONAL_AGENTS if r in (routing.get("roles") or {}) and not has_agent(workdir, r)]
    for r in missing:
        routing["roles"].pop(r, None)
        (routing.get("efforts") or {}).pop(r, None)
    if missing:
        routing.setdefault("warnings", []).append(
            f"{', '.join(missing)} not installed in .claude/agents (run `afk agents sync`) — "
            + ("web lookups stay with the coder" if "researcher" in missing else "stage skipped"))
    return routing


def prompt_block(routing: dict, profile_text: str = "") -> str:
    """Instructions appended to the manager prompt: model + effort per stage, skipped stages, the
    profile's rules, research and rework policy (v0.23)."""
    if not routing.get("roles"):
        return ""
    eff = routing.get("efforts") or {}
    rows = "\n".join(f"- {r}: model \"{m}\"" + (f", effort \"{eff[r]}\"" if eff.get(r) else "")
                     for r, m in routing["roles"].items())
    out = ["## Model routing (tier: " + routing["tier"] + (f", profile: {routing['profile']}" if routing.get("profile") else "")
           + (f", kind: {routing['kind']}" if routing.get("kind") else "") + ")",
           "Every Agent call you make MUST pass the `model` and `effort` parameters for that subagent type, "
           "exactly as listed (this overrides the subagent's defaults and is how the human balances usage "
           "limits and review strength):", rows]
    if routing.get("skip"):
        out.append("Skip these stages for this ticket: " + ", ".join(routing["skip"]) + ".")
    if routing.get("review_tier") and routing["review_tier"] != routing["tier"]:
        out.append(f"Review roles are routed one tier up ({routing['review_tier']}) on purpose: the check must be "
                   "stronger than the work.")
    if routing.get("effort_shift"):
        out.append(f"This ticket runs at {routing['effort_shift']:+d} effort (set on the ticket, or escalated after earlier runs handed off or failed a check).")
    for n in routing.get("notes") or []:
        out.append(n)
    if routing.get("warnings"):
        out.append("Routing notes: " + "; ".join(routing["warnings"]))
    if "researcher" in routing["roles"]:
        out.append("Research: you and the coder have NO web tools. Put every web question to the `researcher` "
                   "(batch questions into one dispatch). It saves what it finds in `.brain/research/<TICKET>.md` — "
                   "read that file before asking again. If its answer ends `CONFIDENCE: low`, decide whether to ask "
                   "a narrower question or proceed without it.")
    reviewers = [r for r in ("reviewer", "ux-reviewer") if r in routing["roles"]]
    out.append("Reviews: dispatch " + " and ".join(reviewers) + (" (plus security-auditor when the Security line says "
               "REQUIRED)" if "security-auditor" in routing["roles"] else "") + " IN PARALLEL on the same commit and wait "
               "for all of them; then send ONE combined list of BLOCKER/MAJOR findings back to the coder.")
    out.append("Rework: when review sends work back, continue the SAME coder with SendMessage (its agent id) — it keeps "
               "its context — instead of starting a new coder. Then a RE-REVIEW (previous findings + fix base commit + new "
               "head; the reviewer checks only those findings and the fix diff), not a second full review. At most 2 "
               "rework rounds, then HANDOFF.")
    if profile_text.strip():
        out.append("")
        out.append(profile_text.strip())
    out.append("Do not pick a different model or effort on your own. If a stage fails because of its model "
               "(e.g. a usage-limit error), report it in your summary instead of switching models.")
    return "\n".join(out)
