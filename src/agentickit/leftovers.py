"""v0.73.10: processes a run left running in its own worktree (a `next start` a reviewer forgot) are stopped when the
run ends. Only processes whose working folder or command line is inside that worktree — never the daemon, its
parents, or anything of yours elsewhere (your own dev server in the main checkout stays)."""
from __future__ import annotations

import os
from pathlib import Path


def _inside(p: str, root: str) -> bool:
    p = (p or "").replace("\\", "/").lower()
    return bool(p) and (p == root or p.startswith(root + "/"))


def _long(p: str) -> str:
    try:
        return str(Path(p).resolve()).replace("\\", "/").lower()
    except OSError:
        return p


def find_leftovers(worktree: Path, workdir: Path | None = None) -> list:
    try:
        import psutil
    except ImportError:
        return []
    wt = str(Path(worktree).resolve()).replace("\\", "/").lower().rstrip("/")
    if not wt or "/.agentickit/worktrees/" not in wt + "/":
        return []                          # only a kit worktree, never the main checkout
    # v0.85.4 a Windows path can come in its 8.3 short form (C:/Users/RUNNER~1/...) and resolve to the long one: a
    # process started in the short form reports that form, so both are matched
    roots = {wt} | ({str(worktree).replace("\\", "/").lower().rstrip("/")} if Path(worktree).is_absolute() else set())
    me = {os.getpid()}
    try:
        me |= {p.pid for p in psutil.Process().parents()}
    except Exception:
        pass
    out = []
    for p in psutil.process_iter(["pid", "cwd", "cmdline", "name"]):
        try:
            if p.info["pid"] in me:
                continue
            cmd = " ".join(p.info.get("cmdline") or [])
            cwd = p.info.get("cwd") or ""
            low = cmd.replace("\\", "/").lower()
            if any(_inside(cwd, r) or r in low for r in roots) or (cwd and _inside(_long(cwd), wt)):
                out.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return out


def stop_leftovers(worktree: Path, workdir: Path | None = None) -> list[str]:
    """Stop them (terminate, then kill what's left after 5 s). Returns 'name (pid)' for each."""
    try:
        import psutil
    except ImportError:
        return []
    procs = find_leftovers(worktree, workdir)
    names = []
    for p in procs:
        try:
            names.append(f"{p.info.get('name') or 'process'} ({p.pid}): {' '.join((p.info.get('cmdline') or [])[:4])[:80]}")
            p.terminate()
        except Exception:
            pass
    try:
        _, alive = psutil.wait_procs(procs, timeout=5)
        for p in alive:
            try:
                p.kill()
            except Exception:
                pass
    except Exception:
        pass
    return names
