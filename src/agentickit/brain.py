"""v0.26 the project brain as an Obsidian vault.

`.brain/` opens in Obsidian as a vault: `afk init` (or `afk brain setup`) writes `.brain/.obsidian/`
with the core plugins on (graph, backlinks, properties, outline, tags, search), noisy run folders
excluded from the graph and search, and a `HOME.md` landing note. Per-user UI state
(`workspace*.json`) is gitignored. Plugins add to the HOME note, the status and the ticket package (ext.py).
"""
from __future__ import annotations

import json
import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
from datetime import datetime, timedelta
from pathlib import Path

DEFAULTS = {"obsidian": True, "learnings": False}   # v0.62.1: plugins bring their own keys (learnings turns this on)
try:
    from . import ext as _ext
    for _d in _ext.defaults():
        DEFAULTS.update({k: v for k, v in (_d.get("brain") or {}).items() if not isinstance(v, dict)})
except Exception:
    pass
LEARN_RE = re.compile(r"^\s*LEARNING:\s*(.+?)\s*$", re.M)
_lock = threading.RLock()

_APP = {"userIgnoreFilters": ["runs/", "diagnosis/", "salvage/", "prompt-audit.diff"],
        "alwaysUpdateLinks": True, "newLinkFormat": "relative", "useMarkdownLinks": False,
        "propertiesInDocument": "visible", "attachmentFolderPath": "attachments"}
_PLUGINS = {k: True for k in ("file-explorer", "global-search", "switcher", "graph", "backlinks", "outgoing-link",
                              "tag-pane", "properties", "page-preview", "outline", "file-recovery", "bookmarks")}
_GRAPH = {"colorGroups": [{"query": "path:wiki", "color": {"a": 1, "rgb": 15381292}},
                          {"query": "path:research", "color": {"a": 1, "rgb": 11751600}}],
          "showOrphans": False}

_HOME = """---
type: home
tags: [brain]
---
# {repo} brain

- [[wiki/index|Wiki]]: rules, system pages, epics
- Run ledgers: `runs/` (one per ticket, written by the kit)
- Research notes: `research/`
- Diagnoses of bad runs: `diagnosis/`
{extra}
Open this folder (`.brain/`) as a vault in Obsidian. The kit keeps writing here while you read.
"""



def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(workdir).get("brain") or {}
    except Exception:
        c = {}
    return {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}


def _git(cwd: Path, *args: str, timeout: int = 120) -> tuple[int, str]:
    try:
        p = _bounded(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def _commit(cwd: Path, msg: str) -> tuple[int, str]:
    """git commit, with a fallback identity when the machine has none configured."""
    rc, em = _git(cwd, "config", "user.email")
    ident = [] if (rc == 0 and em.strip()) else ["-c", "user.name=AgenticKit", "-c", "user.email=agentickit@localhost"]
    return _git(cwd, *ident, "commit", "-qm", msg)


# ---------- vault ----------
def setup_vault(workdir: Path) -> list[str]:
    """Write the Obsidian config and HOME note when missing. Never overwrites. Returns what it wrote."""
    w = Path(workdir)
    b = w / ".brain"
    ob = b / ".obsidian"
    wrote = []
    ob.mkdir(parents=True, exist_ok=True)
    for name, data in (("app.json", _APP), ("core-plugins.json", _PLUGINS), ("graph.json", _GRAPH)):
        p = ob / name
        if not p.exists():
            p.write_text(json.dumps(data, indent=2), encoding="utf-8"); wrote.append(f".brain/.obsidian/{name}")
    gi = ob / ".gitignore"
    if not gi.exists():
        gi.write_text("workspace.json\nworkspace-mobile.json\nworkspaces.json\ncache\n", encoding="utf-8")
        wrote.append(".brain/.obsidian/.gitignore")
    home = b / "HOME.md"
    if not home.exists():
        from . import ext as _ext   # v0.62.1: plugins' lines
        extra = "".join(_ext.call("brain.home_lines", w, default=[]) or [])
        home.write_text(_HOME.format(repo=w.name, extra=extra), encoding="utf-8"); wrote.append(".brain/HOME.md")
    return wrote


_status_cache: dict = {}


def status(workdir: Path, fresh: bool = False) -> dict:
    """v0.56.4: cached for 20 s (plugins' parts may run git, ~200 ms on Windows); `forget_status` refreshes it."""
    import time as _t
    k = str(workdir); c = _status_cache.get(k)
    if not fresh and c and _t.time() - c[0] < 20:
        return dict(c[1])
    r = _status(workdir)
    _status_cache[k] = (_t.time(), r)
    return dict(r)


def forget_status(workdir: Path) -> None:
    _status_cache.pop(str(workdir), None)


def _status(workdir: Path) -> dict:
    w = Path(workdir)
    cfg = settings(w)
    out = {"vault": str((w / ".brain").resolve()), "obsidian": (w / ".brain" / ".obsidian").is_dir(),
           "enabled": bool(cfg["obsidian"])}
    from . import ext as _ext   # v0.62.1: plugins' parts of the state
    for k, v in (_ext.call("brain.status_parts", w, default={}) or {}).items():
        out[k] = v
    return out
