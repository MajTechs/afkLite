"""v0.24 salvage: never lose uncommitted work when a run is killed (kill switch, ceiling, stuck).

Writes the worktree's uncommitted changes — tracked diff plus untracked files — to
`.agentickit/salvage/<ticket>-<stamp>.patch` and leaves the worktree exactly as it was, so the next run
still sees the work and you can `git apply` the patch anywhere. A line goes into the ticket's brief.
(Bernstein's salvage branch idea, re-done without touching branches.)
"""
from __future__ import annotations

import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from datetime import datetime
from pathlib import Path


def _git(cwd: Path, *args, timeout: int = 60) -> tuple[int, str]:
    try:
        cp = _bounded(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout)
        return cp.returncode, cp.stdout
    except Exception as e:
        return 1, str(e)


def salvage(workdir: Path, worktree: Path, ticket: str = "", why: str = "", brief_dir: str = ".brain/briefs") -> str:
    """Returns the patch path (relative to workdir) or '' when there was nothing uncommitted."""
    worktree = Path(worktree)
    rc, st = _git(worktree, "status", "--porcelain")
    if rc != 0 or not st.strip():
        return ""
    rc, diff = _git(worktree, "diff", "HEAD", "--binary")
    rc2, untracked = _git(worktree, "ls-files", "--others", "--exclude-standard", "-z")
    parts = [diff if rc == 0 else ""]
    for f in [x for x in (untracked or "").split("\0") if x][:200]:
        # `git diff --no-index` exits 1 when files differ — that's the normal case here
        import os
        cp = _bounded(["git", "-C", str(worktree), "diff", "--no-index", "--binary", "--", "/dev/null", f],
                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        parts.append(cp.stdout)
    body = "".join(p for p in parts if p)
    if not body.strip():
        return ""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = Path(workdir) / ".agentickit" / "salvage"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{ticket or 'run'}-{stamp}.patch"
    p.write_text(f"# AgenticKit salvage — {ticket or 'run'} — {why}\n# worktree: {worktree}\n" + body, encoding="utf-8")
    rel = p.relative_to(workdir).as_posix()
    if ticket:
        b = Path(workdir) / brief_dir / f"{ticket}.md"
        b.parent.mkdir(parents=True, exist_ok=True)
        with open(b, "a", encoding="utf-8") as fh:
            fh.write(f"\n## Salvaged work ({why})\nUncommitted changes from the stopped run are still in the worktree and saved in "
                     f"`{rel}` (`git apply {rel}` restores them elsewhere). Check `git status` before starting.\n")
    return rel
