"""v0.74 one-click kit update (free).

  kit_update:
    source: <git URL>        # where new versions come from (git; your gh login); default: edition.UPDATE_SOURCE
    check: daily                                                 # daily | off

The dashboard shows a badge when the source has a newer version, with the changelog since yours. **update** then:
  1. waits until every kit dashboard on this PC is idle (no live run, no merge gate, no merge running);
  2. backs up the installed kit (a zip of the package, in ~/.agentickit/kit-backups/);
  3. saves your local edits to the kit's code (if any) as a patch in ~/.agentickit/kit-patches/ — they are replaced:
     the kit's code is changed through a pull request, not in place;
  4. installs the new version (pipx, or pip into the same environment);
  5. syncs each project's agents and skills — **keep** (your edited files stay, the new version is written beside
     them as *.agentickit-new) or **replace** (the new version goes in, yours is kept as *.agentickit-old);
  6. restarts the dashboards and checks each comes back on the new version — if one doesn't, the backup goes back
     and they restart on the old one.

A development install (a git checkout or `pip install -e`) is never updated this way: use git.
The steps after (3) run in a small helper outside the kit (kitupdate_helper.py, standard library only), because the
kit's own files are replaced while it is stopped.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

PKG = Path(__file__).resolve().parent
from .edition import UPDATE_SOURCE as DEFAULT_SOURCE   # v0.84.1 the share build has its own repo
CHECK_EVERY_S = 86400


def home() -> Path:
    d = os.environ.get("AGENTICKIT_HOME")
    p = Path(d) if d else Path.home() / ".agentickit"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _trust_file() -> Path:
    env = os.environ.get("AGENTICKIT_UPDATE_SOURCES")
    return Path(env) if env else Path.home() / ".agentickit" / "update_sources"


def trusted_sources() -> set:
    try:
        return {x.strip() for x in _trust_file().read_text(encoding="utf-8").splitlines() if x.strip()}
    except Exception:
        return set()


def trust_source(src: str) -> None:
    """Record (on this computer, outside any project) that updates may come from `src`. Called when YOU set it in Settings."""
    src = str(src or "").strip()
    if not src or src == DEFAULT_SOURCE or not re.match(r"^(https://|git@|ssh://)[\w.@:/~+-]+$", src):
        return
    p = _trust_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(sorted(trusted_sources() | {src})) + "\n", encoding="utf-8")


def settings(w=None) -> dict:
    c = {}
    if w is not None:
        try:
            from .config_file import load_config
            c = (load_config(Path(w)) or {}).get("kit_update") or {}
        except Exception:
            c = {}
    src = str((c.get("source") if isinstance(c, dict) else "") or DEFAULT_SOURCE).strip()
    if not re.match(r"^(https://|git@|ssh://)[\w.@:/~+-]+$", src):
        src = DEFAULT_SOURCE
    ignored = ""
    if src != DEFAULT_SOURCE and src not in trusted_sources():
        # v0.80: the project's config.yaml travels with the repo (a branch, a pull request, an agent can change it).
        # Where the kit installs code from is your choice on this computer: set it in Settings, which records it here.
        ignored, src = src, DEFAULT_SOURCE
    return {"source": src, **({"ignored_source": ignored} if ignored else {}), "check": "off" if isinstance(c, dict) and (c.get("check") is False or str(c.get("check")) == "off") else "daily"}


def vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:4]) or (0,)


def installed_version() -> str:
    from . import __version__
    return __version__


# ---------- what kind of install this is ----------
def _dist_meta() -> dict:
    try:
        from importlib.metadata import distribution
        d = distribution("agentickit")
        raw = d.read_text("direct_url.json")
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def install_kind(pkg: Path = PKG) -> dict:
    """{kind: dev | pipx | pip, why, url, commit}. dev = a git checkout or an editable install (update with git)."""
    du = _dist_meta()
    if (du.get("dir_info") or {}).get("editable"):
        return {"kind": "dev", "why": "an editable install (pip install -e)", "url": du.get("url", ""), "commit": ""}
    for p in (pkg, *pkg.parents[:3]):
        if (p / ".git").exists() or (p / "pyproject.toml").is_file() and (p / "src" / "agentickit").is_dir():
            return {"kind": "dev", "why": f"a source checkout ({p})", "url": "", "commit": ""}
    vcs = du.get("vcs_info") or {}
    prefix = Path(sys.prefix).as_posix().lower()
    kind = "pipx" if "/pipx/venvs/" in prefix or "/pipx/" in prefix and "venvs" in prefix else "pip"
    return {"kind": kind, "why": "", "url": du.get("url", ""), "commit": vcs.get("commit_id", "")}


# ---------- what the source has ----------
def _git(*a, cwd=None, timeout=90) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def fetch_latest(source: str) -> dict:
    """{version, commit, changelog} at the source's HEAD (a blob-less shallow clone: a few KB)."""
    if not shutil.which("git"):
        raise RuntimeError("git is not installed")
    tmp = Path(tempfile.mkdtemp(prefix="afk-upd-"))
    try:
        r = _git("clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout", source, str(tmp / "r"))
        if r.returncode:
            raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1][:200] if (r.stderr or r.stdout).strip() else "git clone failed")
        repo = tmp / "r"
        init = _git("show", "HEAD:src/agentickit/__init__.py", cwd=repo).stdout
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)', init)
        if not m:
            raise RuntimeError("the source has no src/agentickit/__init__.py version")
        log = _git("show", "HEAD:CHANGELOG.md", cwd=repo).stdout
        head = _git("rev-parse", "HEAD", cwd=repo).stdout.strip()
        return {"version": m.group(1), "commit": head, "changelog": log}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def changelog_since(text: str, have: str, limit_chars: int = 12000) -> list[dict]:
    """The CHANGELOG entries newer than `have`: [{version, title, body}] newest first."""
    out = []
    parts = re.split(r"(?m)^## +v?(\d+(?:\.\d+)+)\s*(?:[—-]+\s*(.*))?$", text or "")
    hv = vtuple(have)
    used = 0
    for i in range(1, len(parts) - 1, 3):
        v, title, body = parts[i], (parts[i + 1] or "").strip(), parts[i + 2].strip()
        if vtuple(v) <= hv:
            continue
        body = body[: max(0, limit_chars - used)]
        used += len(body)
        out.append({"version": v, "title": title, "body": body})
    return out


def _cache() -> Path:
    return home() / "kitupdate.json"


def status(w=None, refresh: bool = False, fetch=None) -> dict:
    """What the badge and the update dialog show. Checks the source at most once a day (or when refresh)."""
    s = settings(w)
    kind = install_kind()
    have = installed_version()
    try:
        c = json.loads(_cache().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        c = {}
    if c.get("source") != s["source"]:
        c = {}
    err = ""
    if refresh or (s["check"] == "daily" and time.time() - float(c.get("at") or 0) > CHECK_EVERY_S):
        try:
            got = (fetch or fetch_latest)(s["source"])
            c = {"source": s["source"], "at": time.time(), "version": got["version"], "commit": got["commit"],
                 "changelog": got["changelog"][:200000], "error": ""}
        except Exception as ex:
            err = str(ex)[:300]
            c = {**c, "source": s["source"], "at": time.time(), "error": err}
        try:
            _cache().write_text(json.dumps(c), encoding="utf-8")
        except OSError:
            pass
    latest = c.get("version") or ""
    newer = bool(latest) and vtuple(latest) > vtuple(have)
    last = last_result()
    return {"installed": have, "latest": latest, "commit": c.get("commit", ""), "checked_at": c.get("at") or 0,
            "error": err or c.get("error", "") or (f"kit_update.source in config.yaml ({s['ignored_source']}) is not used until you set it in Settings → Advanced on this computer" if s.get("ignored_source") else ""), "newer": newer, "source": s["source"], "check": s["check"],
            "install": kind, "can_update": newer and kind["kind"] != "dev",
            "changes": changelog_since(c.get("changelog") or "", have) if newer else [],
            "local_edits": local_edits(), "last": last}


def local_edits(pkg: Path = PKG) -> dict:
    """The kit's code files that differ from what was shipped (the release's kit-manifest.json; line endings ignored).
    Its own small check: the update is free and doesn't need the integrity feature."""
    import hashlib
    try:
        want = (json.loads((pkg / "kit-manifest.json").read_text(encoding="utf-8")).get("files") or {})
    except (OSError, ValueError):
        return {"changed": [], "missing": [], "extra": [], "manifest": False}
    skip = {"__pycache__", "claude_templates", "starter"}
    have = {p.relative_to(pkg).as_posix(): p for p in pkg.rglob("*")
            if p.is_file() and p.suffix.lower() in (".py", ".js", ".html", ".css") and not (set(p.relative_to(pkg).parts) & skip)}
    h = lambda p: hashlib.md5(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()   # noqa: E731
    return {"changed": sorted(r for r, x in want.items() if r in have and h(have[r]) != x),
            "missing": sorted(r for r in want if r not in have), "extra": sorted(r for r in have if r not in want), "manifest": True}


# ---------- backup, patch ----------
def backup(dest_dir: Path | None = None) -> Path:
    d = dest_dir or (home() / "kit-backups")
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"agentickit-{installed_version()}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in PKG.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, Path("agentickit") / p.relative_to(PKG))
    olds = sorted(d.glob("agentickit-*.zip"))[:-3]       # keep the last three
    for o in olds:
        try:
            o.unlink()
        except OSError:
            pass
    return out


def save_patch(edits: dict, dest_dir: Path | None = None) -> Path | None:
    """Your edits to the kit's code, kept before they are replaced: the edited files and a note on opening a PR."""
    files = list(edits.get("changed") or []) + list(edits.get("extra") or [])
    if not files and not edits.get("missing"):
        return None
    d = dest_dir or (home() / "kit-patches")
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"kit-edits-{installed_version()}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files:
            p = PKG / rel
            if p.is_file():
                z.write(p, f"src/agentickit/{rel}")
        z.writestr("README.txt",
                   f"Your local edits to AgenticKit {installed_version()}'s code, saved by the one-click update before it "
                   f"replaced them.\n\nchanged: {', '.join(edits.get('changed') or []) or '-'}\nadded: "
                   f"{', '.join(edits.get('extra') or []) or '-'}\nremoved: {', '.join(edits.get('missing') or []) or '-'}\n\n"
                   "To keep a change: clone the kit's repository, copy these files over src/agentickit/ on a branch, "
                   "check the diff against the new version (git diff), and open a pull request.\n")
    return out


# ---------- the update ----------
def dashboards(w=None) -> list[dict]:
    """The kit dashboards running on this PC. v0.80.22: from the core heartbeat registry every daemon writes (the PC-wide
    coordinator is a pro feature — with it off the update only saw, waited for and restarted its own dashboard, and
    replaced the files under the others mid-run), plus the coordinator's list when it is on."""
    out: dict[int, dict] = {}
    try:
        from . import registry as _rg
        for e in _rg.list_live(_rg.registry_path()):
            if e.get("port") and e.get("workdir"):
                out[int(e["port"])] = {"workdir": str(e["workdir"]), "port": int(e["port"]), "name": Path(str(e["workdir"])).name}
    except Exception:
        pass
    try:
        from . import ext as _ext
        for b in (list(_ext.call("runs.dashboards", w, default=[]) or []) if w is not None else []):
            if b.get("port"):
                out.setdefault(int(b["port"]), b)
    except Exception:
        pass
    return [out[k] for k in sorted(out)]


def install_cmd(kind: dict, source: str, ref: str = "") -> list[str]:
    url = f"git+{source}" + (f"@{ref}" if ref else "")
    if kind["kind"] == "pipx":
        px = shutil.which("pipx")
        return ([px] if px else [sys.executable, "-m", "pipx"]) + ["install", "--force", url]
    return [sys.executable, "-m", "pip", "install", "--upgrade", url]


def _base_python() -> str:
    """An interpreter outside the kit's environment (pipx replaces the whole venv, python.exe included)."""
    b = getattr(sys, "_base_executable", "") or ""
    if b and Path(b).exists() and Path(b).resolve() != Path(sys.executable).resolve():
        return b
    for n in ("python3", "python", "py"):
        p = shutil.which(n)
        if p and Path(p).resolve() != Path(sys.executable).resolve():
            return p
    return sys.executable


def start(w, agents: str, *, this_port: int, this_pid: int, st: dict | None = None) -> dict:
    """Write the plan and start the helper (detached). The caller has checked every dashboard is idle."""
    if agents not in ("keep", "replace"):
        raise ValueError("agents: keep or replace")
    st = st or status(w)
    if st["install"]["kind"] == "dev":
        raise RuntimeError("dev install — update with git")
    if not st["newer"]:
        raise RuntimeError("already on the newest version")
    run = home() / "kit-update"
    run.mkdir(parents=True, exist_ok=True)
    bk = backup()
    patch = save_patch(st["local_edits"])
    boards = dashboards(w)
    if not any(int(b["port"]) == int(this_port) for b in boards):
        boards.append({"workdir": str(Path(w).resolve()), "port": this_port, "name": Path(w).name})
    afk = shutil.which("afk") or ""
    try:
        cand = Path(sys.executable).parent / ("afk.exe" if os.name == "nt" else "afk")
        afk = str(cand) if cand.exists() else afk
    except Exception:
        pass
    plan = {"at": time.time(), "from": st["installed"], "to": st["latest"], "source": st["source"], "commit": st["commit"],
            "install": install_cmd(st["install"], st["source"], st.get("commit") or ""),   # v0.80: exactly the commit you were shown
            "rollback_install": install_cmd(st["install"], st["install"]["url"].removeprefix("git+") or st["source"], st["install"]["commit"]) if st["install"]["commit"] else [],
            "pkg": str(PKG), "backup": str(bk),
            "patch": str(patch) if patch else "", "agents": agents, "boards": boards, "this_pid": this_pid, "afk": afk,
            "result": str(run / "result.json"), "log": str(run / f"update-{time.strftime('%Y%m%d-%H%M%S')}.log")}
    (run / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    helper = run / "kitupdate_helper.py"
    shutil.copyfile(PKG / "kitupdate_helper.py", helper)
    try:
        (run / "result.json").unlink()
    except OSError:
        pass
    kw = {"creationflags": 0x00000008 | 0x00000200 | getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen([_base_python(), "-I", str(helper), str(run / "plan.json")], cwd=str(run), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    return {"ok": True, "plan": {k: plan[k] for k in ("from", "to", "backup", "patch", "agents", "boards", "log")}}


def last_result() -> dict:
    try:
        return json.loads((home() / "kit-update" / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
