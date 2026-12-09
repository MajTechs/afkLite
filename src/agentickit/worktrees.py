"""Git worktree management for isolated agent workspaces."""
from __future__ import annotations

import os
import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

WT_ROOT = ".agentickit/worktrees"


def _run(args: list[str], cwd: Path) -> tuple[int, str]:
    p = _bounded(args, cwd=str(cwd), capture_output=True, text=True, timeout=60)
    return p.returncode, (p.stdout + p.stderr).strip()


def eol_only(cwd: Path, path: str) -> bool:
    """v0.80.10: is this tracked file "modified" only by line endings? A file committed with CRLF under a
    `.gitattributes` text rule shows as modified in every fresh checkout and `git reset --hard` can't clear it — it is
    not work. (Seen live: one such .bat made both reused worktrees "dirty", so no ticket could start.)"""
    try:
        p = _bounded(["git", "diff", "--quiet", "--ignore-cr-at-eol", "--", path], cwd=str(cwd), capture_output=True, timeout=30)
        return p.returncode == 0
    except Exception:
        return False


def real_changes(cwd: Path, porcelain: str, cap: int = 60) -> list[str]:
    """The lines of a `git status --porcelain` output that are real changes: unstaged modifications that differ only by
    line endings are dropped. Beyond `cap` lines nothing is checked (that is real work)."""
    lines = [ln for ln in (porcelain or "").splitlines() if ln.strip()]
    if lines and len(lines[0]) > 2 and lines[0][0] != " " and lines[0][1] == " " and lines[0][2] != " ":
        lines[0] = " " + lines[0]          # the caller stripped the output: " M path" lost its leading blank
    if len(lines) > cap:
        return lines
    out = []
    for ln in lines:
        if ln[:2] == " M" and eol_only(cwd, ln[3:].strip().strip('"')):
            continue
        out.append(ln)
    return out


def safe_name(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", name).strip("-").lower() or "wt"


def is_git_repo(workdir: Path) -> bool:
    rc, _ = _run(["git", "rev-parse", "--git-dir"], workdir)
    return rc == 0


def ensure_worktree(workdir: Path, name: str) -> Path:
    """Create (or reuse) a worktree + branch for `name`. Returns its absolute path.
    Falls back to workdir if not a git repo (with a warning)."""
    if not is_git_repo(workdir):
        print(f"[worktrees] {workdir} is not a git repo; running in-place")
        return workdir
    name = safe_name(name)
    wt_path = workdir / WT_ROOT / name
    branch = f"afk/{name}"
    if wt_path.exists():
        # §20: reuse ONLY a path git still resolves to a live worktree. A failed
        # `git worktree remove` (e.g. Permission denied on Windows) drops the
        # registration and empties the folder but leaves the folder itself behind;
        # the bare exists() check then reused that EMPTY, non-git dir and the headless
        # session ran in it. Treat a path that is not a registered worktree as stale:
        # prune the dropped registration and re-add below (git accepts an empty dir).
        rc, top = _run(["git", "-C", str(wt_path), "rev-parse", "--show-toplevel"], workdir)
        if rc == 0 and top.strip() and Path(top.strip()).resolve() == wt_path.resolve():
            return wt_path
        print(f"[worktrees] {name} exists but is not a live worktree; pruning + re-adding")
        _run(["git", "worktree", "prune"], workdir)
    wt_path.parent.mkdir(parents=True, exist_ok=True)
    rc, out = _run(["git", "worktree", "add", str(wt_path), "-b", branch], workdir)
    if rc != 0 and ("already exists" in out or "not empty" in out or "already checked out" in out):
        # branch exists from a previous run (attach without -b), and/or a stale empty
        # dir is sitting there (--force lets git reuse it).
        for attempt in (["git", "worktree", "add", str(wt_path), branch],
                        ["git", "worktree", "add", "--force", str(wt_path), branch],
                        ["git", "worktree", "add", "--force", str(wt_path), "-b", branch]):
            rc, out = _run(attempt, workdir)
            if rc == 0:
                break
    if rc != 0 and "Filename too long" in out and _windows():
        # v0.82.1: a repo with deep paths (terraform's testdata, node_modules-style trees) can't be checked out past
        # Windows' 260-character limit; git's own switch for it is core.longpaths. Set in this repo, clean the half-made
        # worktree, try once more.
        print(f"[worktrees] {name}: paths too long for Windows; setting core.longpaths in this repo and retrying")
        _run(["git", "config", "core.longpaths", "true"], workdir)
        _run(["git", "worktree", "remove", "--force", str(wt_path)], workdir)
        _run(["git", "worktree", "prune"], workdir)
        rc, out = _run(["git", "worktree", "add", "--force", str(wt_path), branch], workdir)
        if rc != 0:
            rc, out = _run(["git", "worktree", "add", "--force", str(wt_path), "-b", branch], workdir)
    if rc != 0:
        # v0.82.1: never run a ticket in the main checkout because its worktree failed: the guard holds every write
        # there and the run burns its budget asking for approvals (seen three runs in a row on a deep repo).
        raise WorktreeError(f"could not create the worktree {name}: {out.strip()[-600:]}")
    return wt_path


def _windows() -> bool:
    return os.name == "nt"


class WorktreeError(RuntimeError):
    """The ticket's worktree could not be created (git's message inside)."""


def ticket_branch(cwd: Path, ticket: str, base: str = "") -> str:
    """v0.27.1: put a shared (module) worktree on the ticket's own branch `afk/<ticket>` before a run.
    A module worktree used to stay on whatever branch the previous ticket left checked out, so the next
    ticket worked and merged under the old ticket's branch name (and on top of its unmerged commits).
    Existing `afk/<ticket>` (a resumed handoff) is checked out as is; a new one starts from `base`
    (the integration branch) when that resolves, else from HEAD. A dirty tree is never touched.
    Returns: same | switched | created | dirty | failed | skipped."""
    if not ticket or not is_git_repo(cwd):
        return "skipped"
    want = f"afk/{ticket}"
    rc, cur = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd)
    if rc == 0 and cur.strip() == want:
        return "same"
    rc, dirty = _run(["git", "status", "--porcelain", "--untracked-files=no"], cwd)
    if rc != 0:
        return "failed"
    if real_changes(cwd, dirty):
        print(f"[worktrees] {cwd.name}: uncommitted changes on {cur.strip()} — not switching to {want}")
        return "dirty"
    rc, _ = _run(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{want}"], cwd)
    if rc == 0:
        rc, out = _run(["git", "checkout", want], cwd)
        return "switched" if rc == 0 else "failed"
    start = "HEAD"
    if base:
        rc, _ = _run(["git", "rev-parse", "--verify", "--quiet", base + "^{commit}"], cwd)
        if rc == 0:
            start = base
    rc, out = _run(["git", "checkout", "-b", want, start], cwd)
    if rc != 0:
        print(f"[worktrees] could not create {want}: {out}")
        return "failed"
    return "created"


def ticket_dir(workdir: Path, ticket: str, branch: str = "", module: str = "") -> Path | None:
    """v0.80.3: the folder that holds this ticket's work — its reused worktree, its own worktree, or its module's —
    when it exists and is on the ticket's branch. None otherwise (never the main checkout)."""
    w = Path(workdir)
    cands = []
    try:
        from . import pool
        for n, v in (pool.load(w) or {}).items():
            if (v or {}).get("ticket") == ticket:
                cands.append(pool.slot_path(w, n))
    except Exception:
        pass
    cands.append(w / WT_ROOT / safe_name(f"ticket-{ticket}"))
    if module:
        cands.append(w / WT_ROOT / safe_name(f"module-{module}"))
    want = branch or f"afk/{ticket}"
    for p in cands:
        if not p.is_dir():
            continue
        rc, cur = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], p)
        if rc == 0 and cur.strip() == want:
            return p
    return None


def remove_worktree(workdir: Path, name: str, delete_branch: bool = False) -> bool:
    name = safe_name(name)
    wt_path = workdir / WT_ROOT / name
    if not wt_path.exists():
        return False
    try:   # v0.70.1: linked node_modules / .venv (worktree setup) go first — the link only, never what it points to
        from .provision import unlink_links as _ul
        _ul(wt_path)
    except Exception:
        pass
    rc, out = _run(["git", "worktree", "remove", "--force", str(wt_path)], workdir)
    if rc != 0:
        print(f"[worktrees] remove failed: {out}")
        return False
    if delete_branch:
        _run(["git", "branch", "-D", f"afk/{name}"], workdir)
    return True


def list_worktrees(workdir: Path) -> list[str]:
    rc, out = _run(["git", "worktree", "list", "--porcelain"], workdir)
    if rc != 0:
        return []
    return [l.split(" ", 1)[1] for l in out.splitlines() if l.startswith("worktree ")]


def cleanup_ticket_worktree(workdir: Path, ticket: str) -> str:
    """v0.25: after a ticket lands, remove its per-ticket worktree — never one with uncommitted or untracked
    work (Orchestrator.inc's rule). Keeps the branch unless git agrees it is fully merged (`branch -d`).
    Returns what happened: removed | kept-dirty | none | failed."""
    name = safe_name(f"ticket-{ticket}")
    wt_path = workdir / WT_ROOT / name
    if not wt_path.exists():
        return "none"
    rc, out = _run(["git", "-C", str(wt_path), "status", "--porcelain"], workdir)
    if rc != 0:
        return "failed"
    if real_changes(wt_path, out):
        print(f"[worktrees] {name} has uncommitted work — kept")
        return "kept-dirty"
    try:   # v0.70.1: linked node_modules / .venv go first (the link only)
        from .provision import unlink_links as _ul
        _ul(wt_path)
    except Exception:
        pass
    rc, out = _run(["git", "worktree", "remove", str(wt_path)], workdir)      # no --force: git refuses dirty trees too
    if rc != 0:
        print(f"[worktrees] remove {name} failed: {out}")
        return "failed"
    _run(["git", "branch", "-d", f"afk/{name}"], workdir)               # -d: only when merged
    return "removed"


def init_submodules(workdir: Path, cwd: Path, timeout: float = 300) -> str:
    """v0.80.54 a fresh worktree has empty submodule folders (the pre-rename kit filled them; the port dropped it): when
    the repo has a .gitmodules, `git submodule update --init --recursive` in the worktree. Best-effort and idempotent.
    Returns '' (nothing to do / done quietly), 'ok: …' or 'warning: …' for the run's page. `worktree.submodules: off`
    turns it off; `worktree.submodules_timeout_s` (300)."""
    cwd = Path(cwd)
    if Path(cwd).resolve() == Path(workdir).resolve() or not (cwd / ".gitmodules").is_file():
        return ""
    try:
        from .config_file import load_config
        wc = load_config(Path(workdir)).get("worktree") or {}
        if str(wc.get("submodules", "auto")).lower() in ("off", "false", "0", "no"):
            return ""
        timeout = float(wc.get("submodules_timeout_s") or timeout)
    except Exception:
        pass
    try:
        rc, st = _run(["git", "submodule", "status", "--recursive"], cwd)
        if rc == 0 and st and not any(ln[:1] in ("-", "+", "U") for ln in st.splitlines()):
            return ""                                  # every submodule is there at the recorded commit
        p = _bounded(["git", "submodule", "update", "--init", "--recursive"], cwd=str(cwd), capture_output=True,
                           text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"warning: git submodule update --init --recursive took over {int(timeout)} s — stopped; the build may miss submodules"
    except Exception as e:
        return f"warning: submodules not set up ({e})"
    if p.returncode != 0:
        out = (p.stderr or p.stdout or "").strip()
        why = " / ".join(ln.strip() for ln in out.splitlines() if ln.strip().lower().startswith(("fatal:", "error:")))[:400]
        return "warning: git submodule update --init --recursive failed: " + (why or out[-300:])
    return "ok: submodules checked out (git submodule update --init --recursive)"
