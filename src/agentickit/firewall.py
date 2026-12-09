"""v0.51 command firewall: what a shell command would really delete, after expanding ~ / $HOME / %USERPROFILE% / $env:X.

The PreToolUse guard (hooks.guard) already denies a recursive delete outside the worktree. This adds, warn-first:
  - any delete (rm, del, Remove-Item, rd, git clean -f, find -delete / -exec rm, shutil.rmtree, os.remove) whose
    target, once variables are expanded, is your home folder, a drive root, the repository root or outside the worktree
  - `mv` / `Move-Item` of something inside the worktree to outside it
  - a script the agent runs (bash x.sh, python x.py, node x.js, powershell -File x.ps1, ./x.sh): its file is read and
    the same rules applied to its text, so a destructive command can't hide one level down
`security.firewall`: warn (default — the agent is told and a security event is logged) | block (denied) | off.

Snapshots: at run start the worktree's state (uncommitted changes included) is kept as refs/afk/snap/<epoch>-<task>, so
a bad command can be undone with `git checkout refs/afk/snap/<epoch>-<task> -- .`; refs older than SNAP_DAYS are pruned.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
from pathlib import Path

MODES = ("warn", "block", "off")
SNAP_DAYS = 14
MAX_SCRIPT = 200_000
_SEP = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")
_DEL_CMDS = {"rm", "del", "erase", "rd", "rmdir", "remove-item", "ri", "unlink", "shred"}
_MV_CMDS = {"mv", "move", "move-item", "mi"}
_SCRIPT_RE = re.compile(r"^(?:bash|sh|zsh|source|\.|python3?|py|node|deno\s+run|pwsh|powershell)(?:\.exe)?\s+(?:-File\s+|-ExecutionPolicy\s+\S+\s+-File\s+)?"
                        r"(\"[^\"]+\"|'[^']+'|[^\s\"']+\.(?:sh|bash|py|js|mjs|cjs|ps1))\b", re.I)
_DOT_SCRIPT = re.compile(r"^\.[\\/](\S+\.(?:sh|bash|py|js|ps1))\b", re.I)
_PY_DEL = re.compile(r"(?:shutil\.rmtree|os\.remove|os\.unlink|os\.rmdir|Path\(([^)]*)\)\.unlink|fs\.(?:rmSync|rmdirSync|unlinkSync)|"
                     r"fs\.promises\.rm)\s*\(\s*(?:r?f?[\"']([^\"']+)[\"']|([A-Za-z_][\w.]*))?", re.I)


def settings(workdir: Path) -> str:
    try:
        from .config_file import load_config
        _v = (((load_config(workdir) or {}).get("security") or {}).get("firewall"))
        m = "off" if _v is False else str(_v or "warn")
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def expand(tok: str, env: dict | None = None, home: str | None = None) -> str:
    env = dict(os.environ if env is None else env)
    home = home or env.get("HOME") or env.get("USERPROFILE") or str(Path.home())
    env.setdefault("HOME", home)
    env.setdefault("USERPROFILE", home)
    t = tok.strip("\"'")
    if t == "~" or t.startswith(("~/", "~\\")):
        t = home + t[1:]
    t = re.sub(r"\$env:(\w+)", lambda m: env.get(m.group(1), env.get(m.group(1).upper(), m.group(0))), t, flags=re.I)
    t = re.sub(r"\$\{(\w+)\}|\$(\w+)", lambda m: env.get(m.group(1) or m.group(2), m.group(0)), t)
    t = re.sub(r"%(\w+)%", lambda m: env.get(m.group(1), env.get(m.group(1).upper(), m.group(0))), t)
    from .fsutil import win_path
    return win_path(t)   # v0.80.43 /c/x and /cygdrive/c/x on Windows


def _tokens(seg: str) -> list[str]:
    s = seg.replace("\\", "\\\\") if (os.name == "nt" or re.search(r"[A-Za-z]:\\", seg)) else seg
    try:
        return shlex.split(s, posix=True)
    except ValueError:
        return seg.split()


def _resolve(t: str, eff: Path, env, home) -> Path:
    x = expand(t, env, home)
    p = Path(x)
    return p if p.is_absolute() or re.match(r"^[A-Za-z]:[\\/]", x) else eff / x


def _danger(p: Path, cwd: Path, workdir: Path, home: str, deep: bool = False) -> str:
    """Why deleting p is dangerous ('' when it is inside the worktree and not the worktree itself)."""
    try:
        r = p.resolve()
    except Exception:
        r = p
    sr = str(r).rstrip("\\/")
    if sr in ("", "/") or re.match(r"^[A-Za-z]:$", sr):
        return "a drive root"
    try:
        if r == Path(home).resolve():
            return "your home folder"
    except Exception:
        pass
    for root, what in ((workdir, "the repository root"), (cwd, "the whole worktree")):
        try:
            if r == root.resolve():
                return what
        except Exception:
            pass
    for ok_root in (cwd, *_temp_roots()):
        try:
            root = Path(ok_root).resolve()
            if ok_root is not cwd and _under(workdir.resolve(), root):
                continue    # a project that itself lives in a temp dir gets no blanket pass there
            r.relative_to(root)
            return ""
        except Exception:
            pass
    return "outside this run's worktree"


def _under(p: Path, root: Path) -> bool:
    try:
        p.relative_to(root)
        return True
    except ValueError:
        return False


def _temp_roots() -> list[str]:
    import tempfile
    out = {tempfile.gettempdir()}
    for k in ("TMPDIR", "TEMP", "TMP"):
        if os.environ.get(k):
            out.add(os.environ[k])
    if os.name != "nt":
        out.update({"/tmp", "/var/tmp"})
    return [x for x in out if x and len(Path(x).parts) > 1]


def scan(cmd: str, cwd: Path, workdir: Path, env: dict | None = None, home: str | None = None, depth: int = 0) -> list[str]:
    """Warnings for one shell command (empty when nothing looks destructive)."""
    cwd, workdir = Path(cwd), Path(workdir)
    home = home or (env or os.environ).get("HOME") or (env or os.environ).get("USERPROFILE") or str(Path.home())
    out: list[str] = []
    eff = cwd
    for seg in _SEP.split(cmd or ""):
        seg = seg.strip()
        if not seg:
            continue
        toks = _tokens(seg)
        if not toks:
            continue
        while toks and toks[0].lower() in ("sudo", "doas", "command", "exec", "time", "nohup"):
            toks = toks[1:]
        if not toks:
            continue
        head = toks[0].lower().rsplit("/", 1)[-1].removesuffix(".exe")
        if head in ("cd", "pushd", "set-location", "sl") and len(toks) > 1:
            eff = _resolve(toks[-1], eff, env, home)
            continue
        args = [t for t in toks[1:] if not t.startswith("-") and not (t.startswith("/") and len(t) <= 3 and head in ("del", "erase", "rd", "rmdir"))]
        if head in _DEL_CMDS:
            for t in args:
                why = _danger(_resolve(t, eff, env, home), cwd, workdir, home)
                if why:
                    out.append(f"`{head} {t}` deletes {why} ({expand(t, env, home)})")
        elif head == "git" and len(toks) > 1 and "clean" in toks[1:3] and any(re.match(r"^-\w*f", t) for t in toks):
            if any(re.match(r"^-\w*x", t) for t in toks):
                out.append("`git clean -x` also deletes ignored files (.env, local databases, build caches)")
            tgt = eff
            for i, t in enumerate(toks):
                if t == "-C" and i + 1 < len(toks):
                    tgt = _resolve(toks[i + 1], eff, env, home)
            why = _danger(tgt, cwd, workdir, home)
            if why and why != "the whole worktree":
                out.append(f"`git clean` runs in {why} ({tgt})")
        elif head == "find" and ("-delete" in toks or ("-exec" in toks and any(x in ("rm", "/bin/rm") for x in toks))):
            for t in toks[1:]:
                if t.startswith("-"):
                    break
                why = _danger(_resolve(t, eff, env, home), cwd, workdir, home)
                if why:
                    out.append(f"`find {t} … -delete` deletes under {why}")
        elif head in _MV_CMDS and len(args) >= 2:
            dst = _resolve(args[-1], eff, env, home)
            if _danger(dst, cwd, workdir, home) == "outside this run's worktree":
                for t in args[:-1]:
                    if not _danger(_resolve(t, eff, env, home), cwd, workdir, home):
                        out.append(f"`{head} {t} {args[-1]}` moves work out of the worktree")
                        break
        for m in _PY_DEL.finditer(seg):
            lit = m.group(1) or m.group(2)
            if lit:
                why = _danger(_resolve(lit.strip("\"' "), eff, env, home), cwd, workdir, home)
                if why:
                    out.append(f"inline code deletes {why} ({lit.strip()})")
        if depth == 0:
            sm = _SCRIPT_RE.match(seg) or _DOT_SCRIPT.match(seg)
            if sm:
                sp = _resolve(sm.group(1).strip("\"'"), eff, env, home)
                try:
                    if sp.is_file() and sp.stat().st_size <= MAX_SCRIPT:
                        body = sp.read_text(encoding="utf-8", errors="replace")
                        inner = scan_script(body, cwd, workdir, env, home)
                        out.extend(f"{sp.name}: {w}" for w in inner)
                except OSError:
                    pass
    return list(dict.fromkeys(out))


def scan_script(body: str, cwd: Path, workdir: Path, env=None, home=None) -> list[str]:
    from .hooks import _EXFIL_RE, _REMOTE_EXEC_RE
    out = []
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith(("#", "//", "REM ", "rem ")):
            continue
        out.extend(scan(s, cwd, workdir, env, home, depth=1))
        if _REMOTE_EXEC_RE.search(s):
            out.append("pipes a download into a shell")
        if _EXFIL_RE.search(s):
            out.append("talks to a data-collection host")
    return list(dict.fromkeys(out))[:6]


def reply(warnings: list[str], mode: str) -> str:
    head = "AgenticKit firewall" + (" (blocked)" if mode == "block" else "")
    tail = ("" if mode == "block" else " It was allowed — if that is not what the ticket needs, stop and undo it; the worktree "
            "state at run start is kept as a git ref (refs/afk/snap/…).")
    return f"{head}: " + "; ".join(warnings[:4]) + "." + tail


# ---------- snapshots ----------
def _git(cwd, *a, timeout: int = 60) -> subprocess.CompletedProcess:
    return _bounded(["git", "-C", str(cwd), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def snapshot(cwd: Path, task_id: str) -> str:
    """Keep the worktree's state (HEAD plus uncommitted changes) as refs/afk/snap/<epoch>-<task>. Returns the sha or ''."""
    try:
        sha = _git(cwd, "stash", "create", f"afk snapshot {task_id}").stdout.strip() or _git(cwd, "rev-parse", "HEAD").stdout.strip()
        if not sha:
            return ""
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", task_id)[:64]
        r = _git(cwd, "update-ref", f"refs/afk/snap/{int(time.time())}-{safe}", sha)
        return sha if r.returncode == 0 else ""
    except Exception:
        return ""


def prune_snapshots(cwd: Path, days: int = SNAP_DAYS) -> int:
    try:
        r = _git(cwd, "for-each-ref", "--format=%(refname)", "refs/afk/snap/")
        cut, n = time.time() - days * 86400, 0
        for ref in r.stdout.split():
            ts = ref.rsplit("/", 1)[-1].split("-", 1)[0]
            if ts.isdigit() and int(ts) < cut:
                if _git(cwd, "update-ref", "-d", ref).returncode == 0:
                    n += 1
        return n
    except Exception:
        return 0
