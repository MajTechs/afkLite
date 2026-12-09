"""v0.54 worktree environment provisioning: a fresh worktree has the code but not your local setup.

A git worktree holds tracked files only — no `.env`, no `node_modules`, no virtualenv — so an agent's first test run
fails for reasons that have nothing to do with the ticket, and it spends turns rebuilding what your checkout already
has. `worktree.provision`:
  mode    suggest (default — the run log says once which local files / folders the worktree lacks) | on | off
  copy    git-ignored files to copy from your checkout, e.g. [".env.test", "config/local.json"] (globs; never anything
          under .agentickit/ — secrets.env stays where it is)
  link    folders to link instead of copying, e.g. ["node_modules", ".venv"] (a symlink; a junction on Windows)
  run     commands run once in a new worktree, e.g. ["npm ci"] (again when the lockfile changes; 10 min each)
No model; nothing leaves the PC.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

MODES = ("suggest", "on", "off")
ENV_HINTS = (".env", ".env.*", "*.local", "*.local.*", "local_settings.py", "config/*.local.*")
DIR_HINTS = ("node_modules", ".venv", "venv", "vendor/bundle")
LOCKS = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "uv.lock", "requirements.txt", "Gemfile.lock")
RUN_TIMEOUT = 600
_SUGGESTED: set = set()


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = (((load_config(workdir) or {}).get("worktree") or {}).get("provision")) or {}
    except Exception:
        c = {}
    if not isinstance(c, dict):
        c = {}
    m = c.get("mode")
    m = "on" if m is True else "off" if m is False else str(m or "suggest")
    lst = lambda k: [str(x).strip() for x in (c.get(k) or []) if str(x).strip()] if isinstance(c.get(k), list) else \
        [x.strip() for x in str(c.get(k) or "").split(",") if x.strip()]
    return {"mode": m if m in MODES else "suggest", "copy": lst("copy"), "link": lst("link"), "run": lst("run")}


def _ignored(main: Path, paths: list[str]) -> set[str]:
    if not paths:
        return set()
    r = _bounded(["git", "-C", str(main), "check-ignore", "--stdin"], input="\n".join(paths), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=30)
    return {l.strip() for l in r.stdout.splitlines() if l.strip()}


def _candidates(main: Path) -> list[str]:
    out = []
    for pat in ENV_HINTS:
        for p in main.glob(pat):
            if p.is_file() and ".agentickit" not in p.parts and p.name != "secrets.env":
                out.append(p.relative_to(main).as_posix())
    return sorted(set(out))


def missing(main: Path, wt: Path) -> dict:
    """What your checkout has locally (git-ignored) that the worktree lacks."""
    files = [f for f in _candidates(main) if not (wt / f).exists()]
    files = sorted(_ignored(main, files))
    dirs = [d for d in DIR_HINTS if (main / d).is_dir() and not (wt / d).exists()]
    return {"files": files, "dirs": dirs}


def _link(src: Path, dst: Path) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(src, dst, target_is_directory=True)
        return True
    except OSError:
        if os.name == "nt":   # no symlink privilege: a directory junction needs none
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], capture_output=True, text=True, timeout=30)
            return r.returncode == 0
        return False


def link_brain(main: Path, wt: Path) -> str:
    """v0.80.43 a worktree gets the kit's `.brain` (wiki, ledgers, briefs) as a link to the main checkout's, when git
    ignores it there and the worktree has none — whatever worktree.provision says. Every brief starts "read
    .brain/wiki/index.md", and in such a project that read failed in every worktree (seen live: 169 failed reads in 4
    days). A tracked .brain is checked out with the branch and left alone; an untracked one that isn't ignored is not
    linked (a reused worktree's `git clean -fd` would walk into it). '' when nothing was done."""
    main, wt = Path(main), Path(wt)
    src, dst = main / ".brain", wt / ".brain"
    if main.resolve() == wt.resolve() or not src.is_dir() or dst.exists() or is_link(dst):
        return ""
    try:
        if not ({".brain", ".brain/"} & _ignored(main, [".brain", ".brain/"])):
            return ""
    except Exception:
        return ""
    return "linked .brain (the main checkout's wiki and ledgers)" if _link(src, dst) else ""


def scaffold_epic(workdir: Path, ticket: str) -> str:
    """v0.80.43 the epic's follow-ups file exists before an agent is told to read or append to it."""
    try:
        from .config_file import slices_settings
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(ticket)
        epic = ((t.parent or t.epic) if t else "") or ticket
        rel = slices_settings(Path(workdir))["followups"].replace("{epic}", epic).replace("{ticket}", ticket)
        f = Path(workdir) / rel
        if f.exists():
            return ""
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"# {epic} follow-ups\n\nMinor findings to do later, one line each.\n", encoding="utf-8")
        return f"created {rel}"
    except Exception:
        return ""


def is_link(p: Path) -> bool:
    """A symlink, or a Windows junction / other reparse point (never descend into those)."""
    try:
        if p.is_symlink():
            return True
        st = os.lstat(p)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def unlink_links(wt: Path) -> list[str]:
    """v0.70.1: remove every symlink / junction inside a worktree (the link only, never what it points to), so that
    removing the worktree can never walk into your real node_modules or .venv. Returns the relative paths unlinked."""
    wt = Path(wt)
    done: list[str] = []
    stack = [wt]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            p = Path(e.path)
            if e.name == ".git":
                continue
            if is_link(p):
                try:
                    if p.is_symlink() and not (os.name == "nt" and p.is_dir()):
                        p.unlink()
                    else:
                        os.rmdir(p)          # a directory link / junction: rmdir removes the link itself
                    done.append(p.relative_to(wt).as_posix())
                except OSError:
                    try:
                        p.unlink()
                        done.append(p.relative_to(wt).as_posix())
                    except OSError:
                        pass
            elif e.is_dir(follow_symlinks=False):
                stack.append(p)
    return done


def _lock_hash(wt: Path) -> str:
    h = hashlib.sha1()
    for n in LOCKS:
        p = wt / n
        if p.is_file():
            h.update(n.encode()); h.update(p.read_bytes())
    return h.hexdigest()[:12]


def _state_path(main: Path) -> Path:
    return main / ".agentickit" / "provision.json"


_JS_WIPE = re.compile(r"(?:^|[;&|(]\s*|\s)(?:npm\s+(?:ci|prune|install|i)(?=\s*(?:$|[;&|)]|\s+-))|pnpm\s+(?:install|i)(?=\s*(?:$|[;&|)]|\s+-))"
                      r"|yarn(?:\s+install)?(?=\s*(?:$|[;&|)]|\s+-)))", re.I)
_PY_WIPE = re.compile(r"(?:^|[;&|(]\s*|\s)(?:pip3?\s+(?:install\s+(?:-r\b|-e\b|\.(?:\s|$)|--upgrade\s+-r\b)|uninstall\b)|uv\s+sync\b|poetry\s+install\b"
                      r"|python3?\s+-m\s+pip\s+(?:install\s+(?:-r\b|-e\b|\.(?:\s|$))|uninstall\b))", re.I)
_RM = re.compile(r"(?:\brm\s+-[a-z]*r[a-z]*\s+|Remove-Item\b[^;|&]*-Recurse[^;|&]*?\s|\brmdir\s+/s\s+)[\"']?\.?[\\/]?(node_modules|\.venv|venv)\b", re.I)


def shared_install(cmd: str, wt: Path) -> str:
    """v0.75.1: when this worktree's node_modules / .venv is a LINK to your checkout's (worktree.provision.link), a
    command that reinstalls, prunes or deletes it would do that to your real one. Returns why ('' = fine). Adding one
    named package (`npm install x`, `pip install x`) is not refused."""
    c = str(cmd or "")
    base = Path(wt)
    mcd = re.match(r"\s*(?:cd|Set-Location|pushd)\s+[\"']?([^\"';&|]+?)[\"']?\s*(?:&&|;)", c, re.I)
    if mcd:   # `cd web && npm ci` installs into web/node_modules
        sub = mcd.group(1).strip()
        base = Path(sub) if os.path.isabs(sub) else base / sub
    linked = {d for d in ("node_modules", ".venv", "venv") if is_link(base / d)}
    if not linked:
        return ""
    m = _RM.search(c)
    if m and m.group(1) in linked:
        return f"{m.group(1)} in this worktree is a link to your checkout's — deleting it would delete the real one"
    if "node_modules" in linked and _JS_WIPE.search(c):
        return "node_modules in this worktree is a link to your checkout's — a full install / ci / prune here rewrites the real one"
    if linked & {".venv", "venv"} and _PY_WIPE.search(c):
        return "the virtualenv in this worktree is a link to your checkout's — reinstalling / syncing here changes the real one"
    return ""


def apply(main: Path, wt: Path) -> list[str]:
    """Provision the worktree. Returns one line per thing done or suggested (for the run log)."""
    main, wt = Path(main), Path(wt)
    if main.resolve() == wt.resolve():
        return []
    s = settings(main)
    if s["mode"] == "off":
        return []
    notes: list[str] = []
    if s["mode"] == "suggest":
        m = missing(main, wt)
        key = (str(wt.resolve()), tuple(m["files"]), tuple(m["dirs"]))
        if (m["files"] or m["dirs"]) and key not in _SUGGESTED:   # once per worktree per daemon
            _SUGGESTED.add(key)
            notes.append("this worktree lacks local setup your checkout has: " + ", ".join(m["files"] + [d + "/" for d in m["dirs"]])
                         + " — list them under worktree.provision (copy / link) to give runs the same setup")
        return notes
    for pat in s["copy"]:
        if pat.startswith(".agentickit") or "secrets.env" in pat:
            continue
        for src in main.glob(pat):
            if not src.is_file():
                continue
            rel = src.relative_to(main)
            dst = wt / rel
            if not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                notes.append(f"copied {rel.as_posix()}")
    for d in s["link"]:
        src, dst = main / d, wt / d
        if src.is_dir() and not dst.exists() and _link(src, dst):
            notes.append(f"linked {d}/")
    if s["run"]:
        st_p = _state_path(main)
        try:
            state = json.loads(st_p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        key, lh = str(wt.resolve()), _lock_hash(wt)
        if state.get(key) != lh:
            ok = True
            for cmd in s["run"]:
                why = shared_install(cmd, wt)
                if why:
                    notes.append(f"skipped `{cmd}`: {why} (copy the folder instead of linking it to run it per worktree)")
                    continue
                try:
                    r = subprocess.run(cmd, shell=True, cwd=str(wt), capture_output=True, text=True, timeout=RUN_TIMEOUT,
                                       encoding="utf-8", errors="replace")
                    notes.append(f"ran `{cmd}` → exit {r.returncode}")
                    ok = ok and r.returncode == 0
                except subprocess.TimeoutExpired:
                    notes.append(f"ran `{cmd}` → timed out after {RUN_TIMEOUT // 60} min"); ok = False
            if ok:
                state[key] = lh
                st_p.parent.mkdir(parents=True, exist_ok=True)
                st_p.write_text(json.dumps(state, indent=1), encoding="utf-8")
    return notes
