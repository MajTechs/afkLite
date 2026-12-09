"""v0.53 review card: one page per ticket at the merge gate, so approving takes a minute, not a diff read.

Everything on it is already recorded — no model, no cost:
  what was asked   the ticket's title and acceptance lines (BACKLOG.md)
  what changed     files and +/- against the integration branch, how many are tests
  proof            tests run after the last change and their result (evidence), weakened tests, new dependencies
  risk             the lean/kit route and why, firewall / dependency warnings, overlap with other open branches
  what it cost     runs, rework rounds, questions, guard blocks, spend (the outcome record's numbers)
  the kit's calls  its own decisions for this ticket (kit decision log)
`GET /api/review-card/{ticket}` returns the card as data and as markdown; the merge-gate card shows it.
"""
from __future__ import annotations

import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path


def _git(repo, *a) -> str:
    r = _bounded(["git", "-C", str(repo), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return r.stdout if r.returncode == 0 else ""


def find_branch(repo, ticket: str) -> str:
    """The newest local branch whose name holds the ticket id."""
    out = _git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/heads/")
    for b in out.split():
        if ticket and ticket.lower() in b.lower():
            return b
    return ""


def build(workdir: Path, log, ticket: str, branch: str = "") -> dict:
    w = Path(workdir)
    from .config_file import merge_settings
    integ = __import__("agentickit.branches", fromlist=["x"]).integration_branch(w, "main")   # v0.77.6
    branch = branch or find_branch(w, ticket)
    card: dict = {"ticket": ticket, "branch": branch, "into": integ, "title": "", "acceptance": []}
    try:
        from .backlog import load_backlog
        t = load_backlog(w / "BACKLOG.md").get(ticket)
        if t:
            card["title"] = t.title
            card["acceptance"] = [l.strip()[2:].strip() for l in (t.detail or "").splitlines() if l.strip().startswith(("- ", "* "))][:12]
    except Exception:
        pass
    files = []
    if branch:
        for ln in _git(w, "diff", "--numstat", f"{integ}...{branch}").splitlines():
            p = ln.split("\t")
            if len(p) == 3 and not p[2].startswith((".brain/", ".agentickit/")):
                files.append({"path": p[2], "added": int(p[0]) if p[0].isdigit() else 0, "deleted": int(p[1]) if p[1].isdigit() else 0})
    from .testguard import TEST_PATH
    card["files"] = files
    card["tests_changed"] = sum(1 for f in files if TEST_PATH.search(f["path"]))
    card["added"] = sum(f["added"] for f in files)
    card["deleted"] = sum(f["deleted"] for f in files)
    rows = []
    try:
        from . import evidence
        r = evidence.gate_row(log, w, ticket)
        if r:
            rows.append(r)
    except Exception:
        pass
    if branch:
        for mod in ("testguard", "depgate", "rulechecks", "lessonchecks"):
            try:
                import importlib
                r = (importlib.import_module(f".{mod}", __package__).gate_row(w, w, branch, ticket=ticket or "") if mod in ("testguard", "lessonchecks")
                     else importlib.import_module(f".{mod}", __package__).gate_row(w, w, branch))
                if r:
                    rows.append(r)
            except Exception:
                pass
        try:   # v0.83.0 suppression guard
            from . import ext as _ext
            r = _ext.call("suppress.gate_row", w, w, branch)
            if r:
                rows.append(r)
        except Exception:
            pass
        try:
            from . import conflicts
            r = conflicts.gate_row(w, integ, branch)
            if r:
                rows.append(r)
        except Exception:
            pass
    card["proof"] = rows
    try:
        from .kitlog import read
        card["kit"] = read(w, ticket=ticket, limit=30)
    except Exception:
        card["kit"] = []
    card["route"] = next((k["what"] + " — " + k["why"] for k in reversed(card["kit"]) if k.get("kind") == "route"), "")
    try:
        from .outcomes import build as _ob
        o = _ob(w, log, ticket) if log is not None else {}
        card["cost"] = {k: o.get(k) for k in ("runs", "rework", "asked", "guard_blocks", "cost", "models")}
        card["cost"]["checks_first_ok"] = (o.get("checks") or {}).get("first_ok")
    except Exception:
        card["cost"] = {}
    card["markdown"] = markdown(card)
    return card


def _mark(r: dict) -> str:
    return "✗" if not r.get("ok") else "⚠" if r.get("warn") else "✓"


def markdown(c: dict) -> str:
    L = [f"# {c['ticket']} — {c.get('title') or ''}".rstrip(" —"), ""]
    if c.get("branch"):
        L.append(f"`{c['branch']}` → `{c['into']}` · {len(c['files'])} file(s), +{c['added']}/-{c['deleted']}, {c['tests_changed']} test file(s)")
    else:
        L.append("no branch found for this ticket")
    if c.get("acceptance"):
        L += ["", "## Asked"] + [f"- {a}" for a in c["acceptance"]]
    L += ["", "## Proof"] + ([f"- {_mark(r)} **{r['id']}** — {r.get('detail', '')}" for r in c.get("proof") or []] or ["- nothing recorded"])
    k = c.get("cost") or {}
    if k:
        L += ["", "## Cost", f"- {k.get('runs') or 0} run(s), {k.get('rework') or 0} rework round(s), {k.get('asked') or 0} question(s), "
              f"{k.get('guard_blocks') or 0} guard block(s), ${float(k.get('cost') or 0):.2f}"
              + ("" if k.get("checks_first_ok") is None else f", checks green first time: {'yes' if k['checks_first_ok'] else 'no'}")]
    if c.get("route"):
        L += ["", "## Route", f"- {c['route']}"]
    kit = [x for x in c.get("kit") or [] if x.get("kind") != "route"]
    if kit:
        L += ["", "## The kit's calls"] + [f"- {x['kind']}: {x['what']} — {x.get('why', '')}" for x in kit[-10:]]
    if c.get("files"):
        L += ["", "## Files"] + [f"- {f['path']} +{f['added']}/-{f['deleted']}" for f in c["files"][:30]]
        if len(c["files"]) > 30:
            L.append(f"- … {len(c['files']) - 30} more")
    return "\n".join(L) + "\n"
