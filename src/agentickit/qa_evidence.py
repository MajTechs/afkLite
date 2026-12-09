"""v0.36 QA evidence: screenshots on UI tickets, a video when it will be watched.

The QA stage is read-only and can only write inside its worktree, so it saves into the git-ignored scratch folder
(`.agentickit-scratch/qa/`); after the stage the kit moves the files to `.agentickit/qa/<ticket>/<round>/` and the
merge gate and the ticket panel show them.

  qa.screenshots  true (default)   UI tickets: each acceptance item at 390 px and 1280 px wide
  qa.video        gate (default)   a short video when the merge will wait for a person (auto-merge off) or QA fails
                  ui               every UI ticket · always · off

Video needs Playwright in the project (or `npx playwright`); without it QA says so and carries on.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

DEFAULTS = {"screenshots": True, "video": "gate"}
EXT = {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".webm": "video", ".mp4": "video"}
_UI = re.compile(r"\b(page|browser|ui|screen|frontend|component|widget|form|button|layout|css|html|dom|modal|dialog|menu)\b", re.I)
SCRATCH_QA = ".agentickit-scratch/qa"


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = (load_config(workdir).get("qa") or {})
    except Exception:
        c = {}
    out = {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}
    if out["video"] not in ("off", "gate", "ui", "always"):
        out["video"] = "gate"
    return out


def is_ui(ticket_text: str) -> bool:
    t = ticket_text or ""
    m = re.search(r"^\s*module\s*:\s*(\S+)", t, re.M | re.I)
    if m and m.group(1).lower() in {"web", "ui", "frontend", "client", "app", "site", "dashboard", "mobile"}:
        return True
    return bool(_UI.search(t))


def _gated(workdir: Path) -> bool:
    try:
        from .config_file import load_config
        return not bool(((load_config(workdir).get("git") or {}).get("auto_merge", False)))
    except Exception:
        return True


def brief(workdir: Path, ticket_text: str) -> str:
    """The QA stage's evidence instructions ('' for a non-UI ticket with video off/gate-and-auto)."""
    s = settings(workdir)
    ui = is_ui(ticket_text)
    parts = []
    if ui and s["screenshots"]:
        parts.append(f"Evidence: save a screenshot of each acceptance item at 390 px and at 1280 px wide as PNG files in "
                     f"`{SCRATCH_QA}/` inside this worktree, named `NN-<short-slug>-<width>.png` (create the folder). "
                     "The kit moves them to the merge gate for the owner.")
    v = s["video"]
    if v == "always" or (v == "ui" and ui) or (v == "gate" and ui and _gated(workdir)):
        parts.append(f"Record one short video (Playwright `recordVideo`, under 60 s) of the main flow of this ticket into "
                     f"`{SCRATCH_QA}/` — the owner will watch it before approving the merge.")
    if ui and v != "off":
        parts.append(f"If anything FAILS, record a short video of the failing flow into `{SCRATCH_QA}/` as well.")
    if parts:
        parts.append("No Playwright in the project and `npx playwright` unavailable? Say so in one line and carry on; "
                     "never install browsers or add dependencies for this.")
    return ("\n" + " ".join(parts)) if parts else ""


def collect(workdir: Path, cwd: Path, ticket: str) -> list[str]:
    src = Path(cwd) / SCRATCH_QA
    if not src.is_dir():
        return []
    files = [p for p in src.iterdir() if p.is_file() and p.suffix.lower() in EXT and p.stat().st_size < 60_000_000]
    if not files:
        return []
    base = folder(workdir, ticket)
    n = len([d for d in base.iterdir() if d.is_dir()]) + 1 if base.is_dir() else 1
    dst = base / f"{n:02d}"
    dst.mkdir(parents=True, exist_ok=True)
    moved = []
    for p in sorted(files):
        try:
            shutil.move(str(p), str(dst / p.name))
            moved.append(p.name)
        except OSError:
            pass
    return moved


def folder(workdir: Path, ticket: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", ticket).strip("-") or "ticket"
    return Path(workdir) / ".agentickit" / "qa" / safe


def listing(workdir: Path, ticket: str) -> list[dict]:
    base = folder(workdir, ticket)
    if not base.is_dir():
        return []
    out = []
    for d in sorted((x for x in base.iterdir() if x.is_dir()), reverse=True):
        fs = [{"name": f.name, "kind": EXT.get(f.suffix.lower(), "file"), "size": f.stat().st_size, "path": f"{d.name}/{f.name}"}
              for f in sorted(d.iterdir()) if f.is_file() and f.suffix.lower() in EXT]
        if fs:
            out.append({"round": d.name, "files": fs})
    return out


def resolve(workdir: Path, ticket: str, rel: str) -> Path | None:
    base = folder(workdir, ticket).resolve()
    p = (base / rel).resolve()
    try:
        p.relative_to(base)
    except ValueError:
        return None
    return p if p.is_file() and p.suffix.lower() in EXT else None
