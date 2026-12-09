"""v0.67 merged-result tests: the tests run on what the merge WILL produce, not only on the branch.

The branch's own checks prove the branch. When the integration branch moved on after the branch left it (another
ticket merged), the merge result is a tree nobody tested. This runs the tests on that tree, in a throwaway worktree:

  1. a shared clone at the integration branch's HEAD (`.agentickit/merged-tests/_merged-<id>`; its own refs and locks,
     objects borrowed from your repo — it never touches your .git)
  2. `git merge --no-ff <branch>` in it (kit-owned files — run ledgers, .brain/, BACKLOG.md — take the branch's side,
     as the kit merge keeps both; any other conflict is the conflict row's job and nothing runs)
  3. the same local setup as the ticket's worktree: its git-ignored env files copied, its dependency folders linked
  4. the project's pre-merge checks — or, with none set, the test command the run itself last ran green (only a plain
     test command: a leading `cd …` and a trailing `| tail` / `| head` are dropped, anything else that chains or
     redirects is refused)
  5. the raw output is kept (`.agentickit/evidence/merged/`), linked from the merge card; the worktree is removed

Skipped (a green row, nothing run) when the branch already contains the integration HEAD: then the merge result is
the branch's own tree and its checks already cover it. `checks.merged_tests`: warn (default) | block | off. Warn never
stops a merge; block holds it until the merged result is green. Zero tokens; nothing leaves the PC.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
import time
from pathlib import Path

MODES = ("warn", "block", "off")
KEEP = 60                      # results / raw logs kept
_LOCKS: dict[str, threading.Lock] = {}   # one merged-result run at a time per project (it competes with agents for the CPU)
_RUNNING: dict[str, float] = {}
_LISTENERS: list = []          # callables(workdir, key, result) — the merge coordinator refreshes its cards
_KIT_PATH = re.compile(r"(^|/)(\.brain|\.agentickit|\.claude)(/|$)|(^|/)BACKLOG\.md$", re.I)
_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_UNSAFE = re.compile(r"[;`<>]|\$\(|&&|\|\||(?<!\|)\|(?!\|)|&\s*$|\n")
_DROP_PIPE = re.compile(r"\s*\|\s*(tail|head|grep|cat|less|more|tee)\b[^|]*$")


def settings(workdir: Path) -> str:
    try:
        from .config_file import load_config
        v = (((load_config(workdir) or {}).get("checks") or {}).get("merged_tests"))
        m = "off" if v is False else "warn" if v is True else str(v or "warn")
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def _git(cwd, *args, timeout=120):
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    try:
        r = _bounded(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 1, "", f"git {args[0]} timed out"
    except Exception as e:
        return 1, "", f"git {args[0]} could not run: {e}"


def _sha(cwd, ref) -> str:
    rc, out, _ = _git(cwd, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return out.strip() if rc == 0 else ""


def _store(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "merged-tests.json"


def _raw_dir(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "evidence" / "merged"


def _load(workdir: Path) -> dict:
    try:
        d = json.loads(_store(workdir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(workdir: Path, key: str, res: dict) -> None:
    with _LOCK_FILE:
        d = _load(workdir)
        d[key] = res
        if len(d) > KEEP:
            for k in sorted(d, key=lambda k: float((d[k] or {}).get("ended") or 0))[: len(d) - KEEP]:
                for it in (d[k] or {}).get("items") or []:
                    try:
                        Path(it.get("raw") or "").unlink()
                    except OSError:
                        pass
                d.pop(k, None)
        p = _store(workdir)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, indent=1, default=str), encoding="utf-8")
        tmp.replace(p)


_LOCK_FILE = threading.Lock()


def key_for(into_sha: str, from_sha: str) -> str:
    return f"{into_sha[:12]}..{from_sha[:12]}"


def safe_test_cmd(cmd: str) -> tuple[str, dict] | None:
    """A run's test command reduced to one plain test invocation, or None. Returns (cmd, env)."""
    from .evidence import TEST_RE
    c = " ".join(str(cmd or "").split())
    if not c:
        return None
    parts = [p.strip() for p in c.split("&&")]
    parts = [p for p in parts if p and not re.match(r"^(cd|pushd|Set-Location)\b", p, re.I)]
    if len(parts) != 1:
        return None
    c = _DROP_PIPE.sub("", parts[0]).strip()
    c = re.sub(r"\s*2>&1\s*", " ", c).strip()
    if not c or _UNSAFE.search(c):
        return None
    env = {}
    try:
        toks = shlex.split(c, posix=True)
    except ValueError:
        return None
    while toks and _ENV_ASSIGN.match(toks[0]):
        k, v = toks.pop(0).split("=", 1)
        env[k] = v
    if not toks:
        return None
    rest = " ".join(shlex.quote(t) if os.name != "nt" else (f'"{t}"' if " " in t else t) for t in toks)
    if not TEST_RE.search(rest):
        return None
    return rest, env


def _entries(workdir: Path, log, ticket: str) -> tuple[list[dict], str]:
    """The checks to run on the merged result and where they came from ('checks' | 'run' | '')."""
    from .config_file import checks_settings
    pm = checks_settings(workdir)["pre_merge"]
    try:   # v0.80.64 tiered checks: a check left to the after-merge run isn't run on each merge result either
        from . import ext as _ext
        if pm and _ext.has("checks.split", workdir):
            pm = _ext.call("checks.split", workdir, pm, ticket, "")[0] or pm
    except Exception:
        pass
    if pm:
        return pm, "checks"
    if log is not None and ticket:
        try:
            from . import evidence as _ev
            r = _ev.for_ticket(log, workdir, ticket)
            if r.get("last_test") and r.get("last_test_ok"):
                s = safe_test_cmd(r["last_test"])
                if s:
                    return [{"name": "tests (the run's own command)", "cmd": s[0], "env": s[1], "timeout_minutes": 15,
                             "pass_regex": None, "summary_regex": None, "cwd": ""}], "run"
        except Exception:
            pass
    return [], ""


def _worktree_of(main: Path, branch_sha: str, branch: str) -> Path | None:
    """The worktree that has the branch checked out (the ticket's own), for its local setup."""
    rc, out, _ = _git(main, "worktree", "list", "--porcelain")
    if rc != 0:
        return None
    cur: dict = {}
    for ln in out.splitlines() + [""]:
        if not ln.strip():
            if cur.get("worktree") and (cur.get("branch", "").endswith("/" + branch) or cur.get("HEAD") == branch_sha):
                p = Path(cur["worktree"])
                if p.resolve() != Path(main).resolve():
                    return p
            cur = {}
            continue
        k, _, v = ln.partition(" ")
        cur[k] = v
    return None


def _setup(main: Path, src: Path | None, wt: Path) -> list[str]:
    """The ticket worktree's local setup (else your checkout's): ignored env files copied, dependency folders linked."""
    from . import provision as _pv
    notes = []
    base = src if src and src.is_dir() else main
    try:
        files = [f for f in _pv._candidates(base) if not (wt / f).exists()]
        for f in sorted(_pv._ignored(base, files)):
            if f.startswith(".agentickit") or f.endswith("secrets.env"):
                continue
            (wt / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(base / f, wt / f)
            notes.append(f"copied {f}")
    except Exception:
        pass
    dirs = list(_pv.DIR_HINTS) + [d for d in _pv.settings(main)["link"] if d not in _pv.DIR_HINTS]
    for d in dirs:
        for b in ([src] if src else []) + [main]:
            if b and (b / d).is_dir() and not (wt / d).exists():
                if _pv._link(b / d, wt / d):
                    notes.append(f"linked {d}/")
                break
    return notes


def _unlink_links(wt: Path) -> None:
    """Remove every linked folder first (any depth: frontend/node_modules too), so removing the worktree never walks
    into your node_modules / .venv."""
    from . import provision as _pv
    _pv.unlink_links(wt)


def _rm_ro(func, path, _exc):
    """rmtree helper: git's object files are read-only on Windows."""
    try:
        os.chmod(path, 0o700)
        func(path)
    except OSError:
        pass


def _cleanup(main: Path, wt: Path) -> None:
    """The throwaway copy is its own repository (a shared clone), so removing it never touches your .git."""
    _unlink_links(wt)
    if wt.exists():
        shutil.rmtree(wt, onerror=_rm_ro)


def _merge_in(wt: Path, from_sha: str, msg: str) -> tuple[bool, str]:
    ident = ["-c", "user.name=AgenticKit", "-c", "user.email=kit@localhost", "-c", "commit.gpgsign=false"]
    rc, out, err = _git(wt, *ident, "merge", "--no-ff", "--no-edit", "-m", msg, from_sha, timeout=180)
    if rc == 0:
        return True, ""
    rc2, un, _ = _git(wt, "diff", "--name-only", "--diff-filter=U")
    files = [f for f in un.splitlines() if f.strip()]
    if files and all(_KIT_PATH.search(f.replace("\\", "/")) for f in files):
        _git(wt, "checkout", "--theirs", "--", *files)
        _git(wt, "add", "--", *files)
        rc3, _, err3 = _git(wt, *ident, "commit", "--no-edit", "-m", msg, timeout=120)
        if rc3 == 0:
            return True, ""
        return False, (err3 or "commit failed").strip()[:300]
    if files:
        return False, "conflict: " + ", ".join(files[:6])
    return False, (err or out or "merge failed").strip().splitlines()[0][:300]


def run(workdir: Path, target: str, from_ref: str, ticket: str = "", log=None, into_ref: str = "HEAD") -> dict:
    """Merge `from_ref` into `into_ref` in a throwaway worktree and run the tests there. Blocking (call off the loop).
    Returns the stored result: {key, state: pass|fail|skip|conflict|error|none, items[], detail, ...}."""
    main = Path(target or workdir)
    k = key_for(_sha(main, into_ref), _sha(main, from_ref))
    from . import kitwork as _kw
    _kw.begin("mt-" + k, ticket, "testing the merged result", str(workdir))   # v0.80.18: on the fleet
    try:
        return _run(Path(workdir), target, from_ref, ticket, log, into_ref)
    finally:
        _kw.end("mt-" + k)
        _RUNNING.pop(k, None)
        _notify(Path(workdir), k)


def _run(workdir: Path, target: str, from_ref: str, ticket: str, log, into_ref: str) -> dict:
    main = Path(target or workdir)
    into_sha, from_sha = _sha(main, into_ref), _sha(main, from_ref)
    if not into_sha or not from_sha:
        return {"state": "error", "detail": f"could not read {into_ref if not into_sha else from_ref}"}
    key = key_for(into_sha, from_sha)
    base = {"key": key, "ticket": ticket, "into": into_sha[:12], "from": from_sha[:12], "branch": from_ref,
            "started": time.time()}
    rc, mb, _ = _git(main, "merge-base", into_sha, from_sha)
    if rc == 0 and mb.strip() == into_sha:
        res = {**base, "state": "skip", "ended": time.time(),
               "detail": "the branch already has the latest integration commit — the merge is its own tree, its checks cover it"}
        _save(workdir, key, res)
        return res
    entries, source = _entries(workdir, log, ticket)
    if not entries:
        res = {**base, "state": "none", "ended": time.time(),
               "detail": "no test command to run on the merged result — add one under Settings → Checks (pre-merge checks)"}
        _save(workdir, key, res)
        return res
    with _LOCKS.setdefault(str(Path(workdir).resolve()), threading.Lock()):
        _RUNNING[key] = time.time()
        wt = workdir / ".agentickit" / "merged-tests" / f"_merged-{from_sha[:10]}"
        try:
            if wt.exists():
                _cleanup(main, wt)
            wt.parent.mkdir(parents=True, exist_ok=True)
            # v0.71: a shared clone (objects borrowed from your repo, its own refs, index and locks), not a worktree —
            # a worktree shares .git with your checkout and raced the kit merge for its locks
            rc, _, err = _git(main, "clone", "--quiet", "--shared", "--no-checkout", str(main), str(wt), timeout=300)
            if rc == 0:
                rc, _, err = _git(wt, "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", into_sha, timeout=300)
            if rc != 0:
                res = {**base, "state": "error", "ended": time.time(), "detail": f"could not make the throwaway worktree: {err.strip()[:200]}"}
                _save(workdir, key, res)
                return res
            ok, why = _merge_in(wt, from_sha, f"merged-result test of {from_ref}")
            if not ok:
                res = {**base, "state": "conflict" if why.startswith("conflict") else "error", "ended": time.time(),
                       "detail": f"the merge itself did not go through in the throwaway copy: {why}"}
                _save(workdir, key, res)
                return res
            src = _worktree_of(main, from_sha, from_ref)
            notes = _setup(main, src, wt)
            items = asyncio.run(_run_entries(workdir, entries, wt, key, ticket, from_ref))
            failed = [i for i in items if not i["ok"]]
            res = {**base, "state": "fail" if failed else "pass", "source": source, "setup": notes, "ended": time.time(),
                   "items": items, "seconds": round(time.time() - base["started"], 1),
                   "detail": (("red on the merged result: " + ", ".join(f"{i['name']} ({i['summary']})" for i in failed))
                              if failed else "green on the merged result: " + ", ".join(f"{i['name']} {i['seconds']:.0f} s" for i in items))
                             + (" · the run's own test command (no pre-merge checks set)" if source == "run" else "")}
            _save(workdir, key, res)
            return res
        except Exception as e:
            res = {**base, "state": "error", "ended": time.time(), "detail": f"merged-result test failed to run: {e}"[:240]}
            _save(workdir, key, res)
            return res
        finally:
            try:
                _cleanup(main, wt)
            except Exception:
                pass


async def _run_entries(workdir: Path, entries: list[dict], wt: Path, key: str, ticket: str, branch: str) -> list[dict]:
    from .checks import ChecksRunner
    cr = ChecksRunner(None, workdir)
    raw = _raw_dir(workdir)
    raw.mkdir(parents=True, exist_ok=True)
    out = []
    tid = "merged-" + key.replace("..", "-")
    for e in entries:
        r = await cr._run_entry(e, {"workdir": str(workdir), "worktree": str(wt), "ticket": ticket, "epic": ticket,
                                    "branch": branch, "task_id": tid})
        dst = raw / f"{tid}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', e['name'])[:40]}.log"
        try:
            src = Path(r.get("log") or "")
            data = src.read_bytes()[-2_000_000:] if src.is_file() else (r.get("tail") or "").encode()
            dst.write_bytes(b"$ " + str(e["cmd"]).encode() + b"\n" + data)
            if src.is_file() and src != dst:
                src.unlink()
        except OSError:
            pass
        out.append({"name": e["name"], "ok": bool(r.get("ok")), "state": r.get("state"), "rc": r.get("rc"),
                    "seconds": r.get("seconds", 0), "summary": r.get("summary", ""), "cmd": e["cmd"], "raw": str(dst)})
    return out


def _notify(workdir: Path, key: str) -> None:
    res = _load(workdir).get(key) or {}
    for fn in list(_LISTENERS):
        try:
            fn(workdir, key, res)
        except Exception as e:
            print(f"[mergetest] listener failed: {e}")


def start(workdir: Path, target: str, from_ref: str, ticket: str = "", log=None, into_ref: str = "HEAD") -> str:
    """Start a run in the background unless one is cached or running. Returns the key ('' when refs are unknown)."""
    main = Path(target or workdir)
    into_sha, from_sha = _sha(main, into_ref), _sha(main, from_ref)
    if not into_sha or not from_sha:
        return ""
    key = key_for(into_sha, from_sha)
    if key in _RUNNING or key in _load(workdir):
        return key
    _RUNNING[key] = time.time()      # claimed now; run() re-sets it under the lock
    threading.Thread(target=run, args=(workdir, target, from_ref, ticket, log, into_ref), daemon=True,
                     name=f"mergetest-{key}").start()
    return key


def result(workdir: Path, target: str, from_ref: str, into_ref: str = "HEAD") -> dict | None:
    main = Path(target or workdir)
    into_sha, from_sha = _sha(main, into_ref), _sha(main, from_ref)
    if not into_sha or not from_sha:
        return None
    k = key_for(into_sha, from_sha)
    if k in _RUNNING:
        return {"key": k, "state": "running", "since": _RUNNING[k]}
    return _load(workdir).get(k)


def row(res: dict | None, mode: str) -> dict | None:
    """The merge card's row for a result."""
    if not res:
        return None
    st = res.get("state")
    link = f"/api/merged-tests/{res.get('key')}" if res.get("items") else None
    if st == "running":
        return {"id": "merged", "ok": mode != "block", "warn": True, "hold": mode == "block", "running": True,
                "detail": "running the tests on the merged result…"}
    if st in ("pass", "skip"):
        return {"id": "merged", "ok": True, "detail": res.get("detail", ""), **({"link": link} if link else {})}
    if st == "fail":
        return {"id": "merged", "ok": mode != "block", "warn": True, "detail": res.get("detail", ""), **({"link": link} if link else {})}
    if st == "conflict":
        return None                      # the conflict row already says it
    return {"id": "merged", "ok": True, "warn": True, "detail": res.get("detail", "")}


def gate_row(workdir: Path, target: str, from_ref: str, ticket: str = "", log=None, into_ref: str = "HEAD",
             kick: bool = True) -> dict | None:
    mode = settings(workdir)
    if mode == "off" or not from_ref:
        return None
    res = result(workdir, target, from_ref, into_ref)
    if res is None and kick:
        k = start(workdir, target, from_ref, ticket, log, into_ref)
        res = {"key": k, "state": "running", "since": time.time()} if k else None
    return row(res, mode)


def detail(workdir: Path, key: str) -> dict | None:
    """One stored result with each check's raw output (capped) — the merge card's 'raw output' link."""
    res = _load(workdir).get(key)
    if not res:
        return None
    out = dict(res)
    items = []
    for it in res.get("items") or []:
        it = dict(it)
        try:
            p = Path(it.pop("raw", "") or "")
            txt = p.read_text(encoding="utf-8", errors="replace") if p.is_file() and _raw_dir(workdir).resolve() in p.resolve().parents else ""
        except OSError:
            txt = ""
        it["output"] = txt[-200_000:]
        it["truncated"] = len(txt) > 200_000
        items.append(it)
    out["items"] = items
    return out


def listing(workdir: Path, n: int = 20) -> list[dict]:
    d = _load(workdir)
    rows = sorted(d.values(), key=lambda r: float(r.get("ended") or 0), reverse=True)[:n]
    return [{k: v for k, v in r.items() if k != "items"} | {"checks": [i.get("name") for i in r.get("items") or []]} for r in rows]
