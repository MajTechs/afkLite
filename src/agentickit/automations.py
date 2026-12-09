"""v0.47 idle automations — opt-in, at a time you choose, only while no ticket is running.

  architecture_scan   where the design is drifting: modules that grew too big or too coupled, layering broken,
                      duplicated logic, what the code map shows changing fastest
  dependency_audit    outdated / vulnerable / unused dependencies from the project's own manifests and tools
  dead_code           code nothing reaches: unused exports, files, flags, routes

Each runs as an ordinary kit run that READS the code and writes one report to `.brain/wiki/system/<name>/<date>.md`
with at most 5 proposed tickets (title + why + files) — it changes no code and opens no branch. You turn proposals
into tickets yourself. Config `automations:` (`enabled`, `cron` — local time, `model`), plus `idle_only` (default
on: a due automation waits until the fleet is idle, then runs).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

DEFAULTS = {
    "idle_only": True,
    "architecture_scan": {"enabled": False, "cron": "30 2 * * 0", "model": "sonnet"},
    "dependency_audit": {"enabled": False, "cron": "30 2 * * 3", "model": "sonnet"},
    "dead_code": {"enabled": False, "cron": "30 2 1 * *", "model": "sonnet"},
}
NAMES = ("architecture_scan", "dependency_audit", "dead_code")

_FOCUS = {
    "architecture_scan": ("an architecture scan",
                          "Find where the design is drifting: modules that grew too large or too coupled (imports going both "
                          "ways, one change touching many folders), layering that is broken (UI reaching into storage, etc.), "
                          "the same logic written twice, and the files that changed most in the last month (git log) and why. "
                          "Use the code map (.brain/tools/wiki_codemap.py if present) and git history; read code, don't run it."),
    "dependency_audit": ("a dependency audit",
                         "Check the project's dependency manifests (package.json / lockfiles, requirements / pyproject, go.mod, "
                         "pubspec, Cargo.toml …): outdated majors, known-vulnerable versions (use the ecosystem's own audit "
                         "command if it runs offline-safe, e.g. `npm audit --omit=dev`, `pip-audit` if installed), packages "
                         "declared but never imported, and duplicates. Never install, upgrade or remove anything."),
    "dead_code": ("a dead-code sweep",
                  "Find code nothing reaches: exported functions / classes never imported, files nothing imports, feature "
                  "flags that are always on or off, routes / handlers nothing links to, tests for code that no longer exists. "
                  "Verify each with a search before listing it; list only what you're confident about."),
}


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        a = load_config(workdir).get("automations") or {}
    except Exception:
        a = {}
    out = {"idle_only": bool(a.get("idle_only", True))}
    for n in NAMES:
        v = a.get(n) if isinstance(a.get(n), dict) else {}
        out[n] = {**DEFAULTS[n], **{k: v[k] for k in ("enabled", "cron", "model") if k in v}}
        out[n]["enabled"] = bool(out[n]["enabled"])
    return out


def schedules(workdir: Path, include_disabled: bool = False) -> list[dict]:
    s = settings(workdir)
    out = []
    for n in NAMES:
        if s[n]["enabled"] or include_disabled:
            out.append({"name": n.replace("_", "-"), "cron": s[n]["cron"], "native": True, "local": True,
                        "kind": f"automation:{n}", "model": s[n]["model"], "enabled": s[n]["enabled"],
                        "idle_only": s["idle_only"]})
    return out


def build(workdir: Path, name: str, model: str = "") -> dict:
    what, focus = _FOCUS[name]
    date = datetime.now().strftime("%Y-%m-%d")
    report = f".brain/wiki/system/{name.replace('_', '-')}/{date}.md"
    prompt = (f"Scheduled {what} of this project (AgenticKit idle automation). READ ONLY: do not edit, create or delete "
              f"any file except the report below, do not commit, do not open a branch, do not install anything.\n\n"
              f"{focus}\n\nWrite the findings to `{report}`: a one-paragraph summary first, then each finding with the "
              "files and lines it rests on, then at most 5 proposed tickets as `- PROPOSED: <title> — <why> — <files>` "
              "(only the ones worth doing; none is a fine answer). Keep it under 150 lines. End with RESULT: DONE.")
    return {"title": f"[automation] {name.replace('_', '-')} {date}", "prompt": prompt, "native": True, "module": None,
            "model": model or None, "kind": f"automation:{name}", "artifacts": {"kind": "automation", "automation": name, "report": report}}
