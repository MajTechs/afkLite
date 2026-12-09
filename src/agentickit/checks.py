"""Pre-merge checks pipeline (UPGRADES §49).

After a valid COMPLETE in `git.merge_mode: kit`, the KIT runs the configured build/test
suite + gates in parallel (no model, zero tokens) inside the ticket worktree, then merges
when green. `run_one` is the single smoke check the done-gate (§43) can run inside the Stop
hook.
"""
from __future__ import annotations
from .sessions import kill_tree as _kill_tree

import asyncio
import re
import time
from pathlib import Path

from .models import Event, EventType
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard


# v0.80.43 (issue #1 #8) log lines that say the MACHINE failed, not the code — any stack. A red check whose log matches
# one (or whose `probe` fails) is an environment failure: not rerun, not sent back to a coder, parked for the owner.
ENV_PATTERNS = [
    r"\bC1902\b", r"Program database manager mismatch", r"\bLNK11(?:04|68)\b", r"CMakeTestC(?:XX)?Compiler",
    r"vcvars(?:all|64)?\.bat.*(?:not|fail)", r"being used by another process", r"cannot access the file",
    r"No space left on device|\bENOSPC\b", r"Text file busy|\bETXTBSY\b", r"\bEADDRINUSE\b|address already in use",
    r"Cannot allocate memory|\bENOMEM\b|Out of memory|\bKilled\b\s*$", r"Too many open files|\bEMFILE\b",
    r"Could not resolve host|Temporary failure in name resolution|\bETIMEDOUT\b|\bECONNRESET\b",
    r"certificate verify failed|SSL certificate problem|unable to get local issuer certificate",
    r"Permission denied.*\.(?:lock|pdb|pid)\b", r"is not recognized as an internal or external command",
    r"command not found$", r"BUILD LOCK BUSY",
]
# The lines worth putting in front of the next agent and the owner (#12): first matches, not a 300 KB log.
ERROR_REGEX = (r"(?i)(?:\bfatal error\b|\berror [A-Z]+\d+|\berror(?:\[E\d+\])?:|\bCMake Error\b|\bLNK\d{4}\b|\bFAILED\b|"
               r"^FAIL\b|^--- FAIL|\bTraceback \(most recent|^E\s{2,}|\bAssertionError\b|\bpanic:|npm ERR!|\bException\b:)")


def error_lines(text: str, regex: str = "", n: int = 10) -> list[str]:
    try:
        rx = re.compile(regex or ERROR_REGEX, re.M)
    except re.error:
        rx = re.compile(ERROR_REGEX, re.M)
    out = []
    for ln in (text or "").splitlines():
        if rx.search(ln):
            ln = ln.strip()[:300]
            if ln and ln not in out:
                out.append(ln)
                if len(out) >= n:
                    break
    return out


def env_match(text: str, extra: list | None = None) -> str:
    """The environment signature in a check's log ('' when none)."""
    for pat in list(extra or []) + ENV_PATTERNS:
        try:
            m = re.search(pat, text or "", re.I | re.M)
        except re.error:
            continue
        if m:
            return m.group(0).strip()[:120]
    return ""


def env_hold_message(ticket: str, res: dict) -> str:
    """v0.80.43 (#13) the NEEDS YOU text for checks that failed because of the machine: what failed, why the kit thinks
    it is the machine, the first error lines — and that no coder is sent to "fix" it."""
    env = [i for i in res.get("items") or [] if not i.get("ok") and i.get("class") == "environment"]
    parts = [f"{ticket}: HOST FIX NEEDED — the pre-merge checks failed because of this machine, not the ticket's code, so "
             "no coder was sent back to it."]
    for i in env[:4]:
        parts.append(f"{i['name']}: {i.get('env_reason') or i.get('summary') or 'environment'}"
                     + (f" — first lines: {' | '.join(i.get('errors')[:3])}" if i.get("errors") else ""))
    parts.append("Fix the machine (or add the fix to checks.before so the kit runs it before every check), then set the "
                 "ticket back to todo: the checks run again on the same commit.")
    return " ".join(parts)[:1800]


def _fill(s: str, ctx: dict) -> str:
    out = s
    for k, v in ctx.items():
        out = out.replace("{" + k + "}", str(v))
    return out


# v0.80.59 (preview issue #4) one compile per commit -------------------------------------------------------------------
VERIFIED = "verified.json"       # under checks.log_dir: the kit's own green runs, by worktree + commit + check commands
_KIT_PATHS = (".brain/", ".agentickit", "?.brain/", "?.agentickit")


def dur(seconds) -> str:
    """42 s · 3 min · 1 h 05 min — never "0 min" for a short run."""
    s = max(0, round(float(seconds or 0)))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{round(s / 60)} min"
    return f"{s // 3600} h {round(s % 3600 / 60):02d} min"


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(s or "")).strip("-.")[:60] or "x"


def uses_build_dir(entries: list) -> bool:
    return any("{build_dir}" in "".join(str(e.get(k) or "") for k in ("cmd", "cwd", "rerun_cmd", "probe")) for e in entries or [])


def build_dir(workdir: Path, cfg: dict, worktree: str, ticket: str, name: str) -> Path:
    """The folder {build_dir} means for one check: <build_root>/<worktree folder>/<ticket>/<check>. Outside the worktree
    (git never sees it), new for each ticket (the first build in it is a fresh one)."""
    root = Path(cfg.get("build_root") or ".agentickit/build")
    root = root if root.is_absolute() else Path(workdir) / root
    if cfg.get("warm_builds"):   # v0.80.62 one folder per worktree and check, kept from ticket to ticket
        return root / _safe(Path(str(worktree)).name) / WARM / _safe(name)
    return root / _safe(Path(str(worktree)).name) / _safe(ticket or "run") / _safe(name)


WARM = "_warm"


def warm_prepare(workdir: Path, cfg: dict, worktree: str, ticket: str) -> str:
    """v0.80.62 before a ticket first uses a worktree's warm build folders: every `warm_fresh_every` tickets they are
    emptied, so a stale build state can't live for long. Once per ticket (idempotent). Returns what happened, or ""."""
    import json
    import shutil
    if not cfg.get("warm_builds"):
        return ""
    d = build_dir(workdir, cfg, worktree, ticket, "x").parent
    d.mkdir(parents=True, exist_ok=True)
    sp = d / ".afk-state.json"
    try:
        st = json.loads(sp.read_text(encoding="utf-8"))
    except Exception:
        st = {"tickets": [], "fresh": 0}
    if ticket in st.get("tickets", []):
        return ""
    n = max(1, int(cfg.get("warm_fresh_every") or 10))
    did = ""
    if len(st.get("tickets", [])) >= n:
        for c in d.iterdir():
            if c.is_dir():
                shutil.rmtree(c, ignore_errors=True)
        did = f"emptied the warm build folders of {Path(str(worktree)).name} (a fresh build every {n} tickets)"
        st = {"tickets": [], "fresh": int(st.get("fresh") or 0) + 1}
    st["tickets"] = list(st.get("tickets", [])) + [ticket]
    st["last"] = ticket
    try:
        sp.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass
    return did


def warm_state(workdir: Path, cfg: dict, worktree: str) -> dict:
    import json
    try:
        return json.loads((build_dir(workdir, {**cfg, "warm_builds": True}, worktree, "", "x").parent / ".afk-state.json")
                          .read_text(encoding="utf-8"))
    except Exception:
        return {}


def checks_key(entries: list, cfg: dict) -> str:
    """What the checks are: a change to any command, folder, verdict rule or the set of checks → a new key."""
    import hashlib
    import json
    body = [[e.get(k) for k in ("name", "cmd", "cwd", "pass_regex", "rerun_cmd", "env")] for e in entries or []]
    body.append(list(cfg.get("before") or []))
    return hashlib.sha1(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]


def prune_builds(workdir: Path, cfg: dict, keep: set | None = None, now: float | None = None) -> list[str]:
    """Delete <build_root>/<worktree>/<ticket> folders of done tickets and ones unused for build_keep_hours (the
    `.afk-used` stamp). `keep`: ticket folders in use right now."""
    import shutil
    root = Path(cfg.get("build_root") or ".agentickit/build")
    root = root if root.is_absolute() else Path(workdir) / root
    if not root.is_dir():
        return []
    now = now or time.time()
    limit = float(cfg.get("build_keep_hours") or 48) * 3600
    done: set = set()
    try:
        from .backlog import load_backlog
        done = {_safe(t.id) for t in load_backlog(Path(workdir) / "BACKLOG.md").tickets if t.status == "done"}
    except Exception:
        pass
    gone = []
    for wt in root.iterdir():
        if not wt.is_dir():
            continue
        for tk in wt.iterdir():
            if not tk.is_dir() or (keep and tk.name in keep):
                continue
            stamp = tk / ".afk-used"
            try:
                used = stamp.stat().st_mtime if stamp.exists() else tk.stat().st_mtime
            except OSError:
                continue
            if tk.name == WARM:   # v0.80.62 kept from ticket to ticket; only a long unused one goes
                if now - used > float(cfg.get("warm_keep_hours") or 168) * 3600:
                    shutil.rmtree(tk, ignore_errors=True)
                    if not tk.exists():
                        gone.append(f"{wt.name}/{tk.name}")
                continue
            if tk.name in done or now - used > limit:
                shutil.rmtree(tk, ignore_errors=True)
                if not tk.exists():
                    gone.append(f"{wt.name}/{tk.name}")
    return gone


def forget_verified(workdir: Path, ticket: str = "") -> int:
    """`afk checks --fresh`: forget the recorded green runs (all, or one ticket's), so the next run is a full one."""
    import json
    from .config_file import checks_settings
    p = Path(workdir) / checks_settings(workdir)["log_dir"] / VERIFIED
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return 0
    keep = {k: v for k, v in d.items() if ticket and v.get("ticket") != ticket}
    p.write_text(json.dumps(keep, indent=1), encoding="utf-8")
    return len(d) - len(keep)


def delete_builds(workdir: Path, ticket: str) -> list[str]:
    """One ticket's build folders (every worktree), for `afk checks --fresh --ticket`."""
    import shutil
    from .config_file import checks_settings
    cfg = checks_settings(workdir)
    root = Path(cfg.get("build_root") or ".agentickit/build")
    root = root if root.is_absolute() else Path(workdir) / root
    gone = []
    for tk in (root.glob(f"*/{_safe(ticket)}") if root.is_dir() else []):
        shutil.rmtree(tk, ignore_errors=True)
        gone.append(f"{tk.parent.name}/{tk.name}")
    import json
    for wd in (root.glob(f"*/{WARM}") if root.is_dir() else []):   # the warm folders this ticket built in last
        try:
            last = json.loads((wd / ".afk-state.json").read_text(encoding="utf-8")).get("last")
        except Exception:
            last = None
        if last == ticket:
            shutil.rmtree(wd, ignore_errors=True)
            gone.append(f"{wd.parent.name}/{wd.name}")
    return gone


def list_verified(workdir: Path) -> list[dict]:
    import json
    from .config_file import checks_settings
    p = Path(workdir) / checks_settings(workdir)["log_dir"] / VERIFIED
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    return sorted(d.values(), key=lambda r: -float(r.get("at") or 0))


def worktree_of(cwd: str) -> tuple[str, str]:
    """(the worktree's top folder, its branch) for a session's cwd; ("", "") when it isn't in a git worktree."""
    if not cwd:
        return "", ""
    try:
        top = (_bounded(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=4).stdout or "").strip()
        br = (_bounded(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=4).stdout or "").strip()
        return (str(Path(top)) if top else ""), ("" if br == "HEAD" else br)
    except Exception:
        return "", ""


def qa_build_note(workdir: Path, worktree: str, ticket: str, branch: str = "") -> str:
    """For QA (the kit pipeline's QA stage, or a manager's qa subagent): the checks' build folders and commands, so its
    build is the one the checks after it find — nothing compiled twice. Empty when no check uses {build_dir}."""
    from .config_file import checks_settings
    cfg = checks_settings(workdir)
    ents = [e for e in cfg["pre_merge"] if uses_build_dir([e])]
    if not ents:
        return ""
    lines = []
    try:
        warm_prepare(workdir, cfg, worktree, ticket)
    except Exception:
        pass
    for e in ents:
        ctx = {"workdir": str(workdir), "worktree": str(worktree), "ticket": ticket, "epic": ticket, "branch": branch,
               "name": e["name"], "build_dir": str(build_dir(workdir, cfg, worktree, ticket, e["name"]))}
        lines.append(f"- {e['name']}: `{_fill(e['cmd'], ctx)}`" + (f" (in `{_fill(e['cwd'], ctx)}`)" if e.get("cwd") else ""))
    life = ("kept from ticket to ticket in this worktree, so only what changed is compiled (the kit empties them every "
            f"{max(1, int(cfg.get('warm_fresh_every') or 10))} tickets)") if cfg.get("warm_builds") else \
        "for this ticket, new when the ticket started"
    return ("\n## Build folders of the kit's checks\nAfter you, the kit runs these checks at your commit. Each has its own "
            f"build folder {life}. If you build or test one of these configurations, "
            "use its folder and command, so the checks find your build done and don't compile it again; build anything "
            "else in a folder of your own:\n" + "\n".join(lines) + "\n")


class ChecksRunner:
    def __init__(self, log, workdir: Path, fleet=None):
        self.log = log
        self.workdir = Path(workdir)
        self.fleet = fleet
        self.tiers: dict[str, str] = {}   # v0.80.64 ticket → the tier its run was routed to (native sets it)

    def _cfg(self) -> dict:
        from .config_file import checks_settings
        return checks_settings(self.workdir)

    def _log_dir(self) -> Path:
        d = self.workdir / self._cfg()["log_dir"]
        d.mkdir(parents=True, exist_ok=True)
        return d

    async def _run_entry(self, entry: dict, ctx: dict) -> dict:
        """Run one check; stdout+stderr -> a log file; verdict from pass_regex (else exit 0)."""
        name = entry["name"]
        log_path = self._log_dir() / f"{ctx.get('task_id', 't')}-{name}.log"
        ctx = {**ctx, "name": name, "log": str(log_path)}
        cmd = _fill(entry["cmd"], ctx)
        cwd = _fill(entry.get("cwd") or ctx.get("worktree") or str(self.workdir), ctx)
        timeout = float(entry.get("timeout_minutes", 15) or 15) * 60
        t0 = time.time()
        proc = None
        import os
        kw = {"start_new_session": True} if os.name != "nt" else {}
        if entry.get("env"):   # v0.67: VAR=value prefixes of a run's own test command
            kw["env"] = {**os.environ, **{str(k): str(v) for k, v in entry["env"].items()}}
        try:
            with open(log_path, "wb") as fh:
                proc = await asyncio.create_subprocess_shell(
                    cmd, stdout=fh, stderr=asyncio.subprocess.STDOUT, cwd=cwd, **kw)
                try:
                    rc = await asyncio.wait_for(proc.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    self._kill_tree(proc)
                    return {"name": name, "ok": False, "state": "timeout", "rc": None,
                            "seconds": round(time.time() - t0, 1),
                            "summary": f"timed out after {timeout/60:.0f} min",
                            "tail": self._tail(log_path), "log": str(log_path)}
        except Exception as e:
            return {"name": name, "ok": False, "state": "error", "rc": None,
                    "seconds": round(time.time() - t0, 1), "summary": f"could not run: {e}",
                    "tail": self._tail(log_path), "log": str(log_path)}
        text = self._read(log_path)
        pass_regex = entry.get("pass_regex")
        if pass_regex:
            ok = bool(re.search(pass_regex, text))
        else:
            ok = rc == 0
        summary = ""
        sr = entry.get("summary_regex")
        if sr:
            m = re.search(sr, text)
            if m:
                summary = " ".join(g for g in (m.groups() or [m.group(0)]) if g)
        if not summary:
            summary = ("PASS" if ok else f"FAILED (exit {rc})")
        r = {"name": name, "ok": ok, "state": "done" if ok else "failed", "rc": rc,
             "seconds": round(time.time() - t0, 1), "summary": summary,
             "tail": self._tail(log_path), "log": str(log_path)}
        if not ok:
            r["errors"] = error_lines(text, entry.get("error_regex") or "")
            r["_text"] = text[-200000:]
        return r

    def _kill_tree(self, proc):
        import os
        import signal
        try:
            # the child was started with start_new_session=True, so its pid is its own
            # pgid — killing that group never touches the daemon.
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                _kill_tree(proc)
        except Exception:
            try:
                _kill_tree(proc)
            except Exception:
                pass

    def _read(self, p: Path) -> str:
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return ""

    def _tail(self, p: Path, n: int = 40) -> str:
        return "\n".join(self._read(p).splitlines()[-n:])

    def run_one(self, entry: dict, ctx: dict) -> dict:
        """Synchronous single-check runner (the §43 smoke check, called inside the hook)."""
        try:
            loop = asyncio.new_event_loop()
            try:
                r = loop.run_until_complete(self._run_entry(entry, ctx))
                r.pop("_text", None)
                return r
            finally:
                loop.close()
        except Exception as e:
            return {"name": entry.get("name", "smoke"), "ok": False, "state": "error",
                    "summary": f"smoke runner error: {e}", "tail": "", "rc": None, "seconds": 0.0}

    async def run_pre_merge(self, task_id: str, ticket: str, worktree: str, branch: str,
                            epic: str = "", progress=None, entries: list | None = None, split: bool = True) -> dict:
        """Run every checks.pre_merge entry (max_parallel at a time); rerun_red retries a red
        item. Returns {ok, items[], started, ended, seconds, failed}. v0.80.64: `entries` runs those instead; with
        tiered checks on, a `when: after_merge` check is left to the after-merge run (not for full-tier tickets)."""
        cfg = self._cfg()
        entries = list(cfg["pre_merge"] if entries is None else entries)
        deferred, why_split = [], ""
        if split and entries:
            try:
                from . import ext as _ext
                if _ext.has("checks.split", self.workdir):
                    entries, deferred, why_split = _ext.call("checks.split", self.workdir, entries, ticket,
                                                             self.tiers.get(ticket, ""))
            except Exception as e:
                print(f"[checks] tiered split skipped: {e}")
        ctx = {"workdir": str(self.workdir), "worktree": worktree, "ticket": ticket,
               "epic": epic or ticket, "branch": branch, "task_id": task_id}
        started = time.time()
        if not entries:
            res = {"ok": True, "items": [], "started": started, "ended": time.time(),
                   "seconds": 0.0, "failed": [], "deferred": [e["name"] for e in deferred]}
            return res
        if why_split:
            self._emit(EventType.agent_thought, {"task_id": task_id, "kind": "checks", "text": why_split})
        bd = uses_build_dir(entries)
        if bd:
            try:
                gone = prune_builds(self.workdir, cfg, keep={_safe(ticket or task_id)})
                if gone:
                    print(f"[checks] deleted {len(gone)} old build folder(s): {', '.join(gone[:5])}")
            except Exception as e:
                print(f"[checks] build folder cleanup skipped: {e}")
        ctx["_ticket_dir"] = ticket or task_id
        if bd and cfg.get("warm_builds"):
            try:
                did = warm_prepare(self.workdir, cfg, worktree, ctx["_ticket_dir"])
                if did:
                    self._emit(EventType.agent_thought, {"task_id": task_id, "kind": "checks", "text": did})
                    self._ledger(ticket, "kit checks: " + did)
                if self._fresh_worktrees():
                    self._emit(EventType.agent_thought, {"task_id": task_id, "kind": "checks", "text":
                               "checks.warm_builds is on but every ticket gets a new worktree (worktree.mode: fresh): a build "
                               "folder belongs to its worktree's path, so nothing carries over — use worktree.mode: reused"})
            except Exception as e:
                print(f"[checks] warm build folders skipped: {e}")
        sha, why = self._state(worktree)
        key = f"{Path(worktree).resolve()}|{sha}|{checks_key(entries, cfg)}" if sha and not why else ""
        if key and cfg.get("reuse", True):
            rec = self._verified(key, cfg, entries, worktree, ctx["_ticket_dir"])
            if rec:
                return self._reused(task_id, ticket, worktree, branch, entries, rec, started, progress)
        self._emit(EventType.checks_started,
                   {"task_id": task_id, "items": [e["name"] for e in entries],
                    "worktree": worktree, "branch": branch, "sha": sha,
                    "fresh_because": why or ("reuse off" if not cfg.get("reuse", True) else "no green run at this commit")})
        self._fleet_checks(task_id, "running", entries)
        from .buildlock import BuildLock, holder as _lock_holder, busy_message
        lock = BuildLock(self.workdir.name, f"pre-merge checks for {ticket or task_id}", cfg["lock_wait_minutes"] * 60) \
            if cfg["machine_lock"] else None
        if lock is not None:   # v0.80.43 (#9) one build at a time on this PC
            _h = _lock_holder()
            if _h and _h.get("pid") != __import__("os").getpid():
                self._emit(EventType.agent_thought, {"task_id": task_id, "kind": "checks",
                                                     "text": "waiting for this PC's build lock: " + busy_message(_h)})
            if not await lock.__aenter__():
                items = [{"name": e["name"], "ok": False, "state": "failed", "rc": None, "seconds": lock.waited_s,
                          "summary": "BUILD LOCK BUSY", "class": "environment",
                          "env_reason": f"another build held this PC's build lock for {lock.waited_s / 60:.0f} min",
                          "errors": [busy_message(_lock_holder() or {})], "tail": ""} for e in entries]
                ended = time.time()
                res = {"ok": False, "items": items, "started": started, "ended": ended, "seconds": round(ended - started, 1),
                       "failed": [i["name"] for i in items], "environment": [i["name"] for i in items]}
                self._emit(EventType.checks_finished, {"task_id": task_id, "ok": False, "items": items, "started": started,
                                                       "ended": ended, "seconds": res["seconds"], "failed": res["failed"]})
                self._fleet_checks(task_id, "failed", entries, items)
                return res
        try:
            res = await self._run_locked(task_id, ticket, worktree, entries, ctx, cfg, started, progress)
        finally:
            if lock is not None:
                await lock.__aexit__(None, None, None)
        if res.get("ok") and key and cfg.get("reuse", True):
            sha2, why2 = self._state(worktree)
            if f"{Path(worktree).resolve()}|{sha2}|{checks_key(entries, cfg)}" == key and not why2:   # nothing moved meanwhile
                self._remember(key, sha, worktree, ticket, task_id, res)
        return res

    def _fresh_worktrees(self) -> bool:
        try:
            from .config_file import load_config
            return str(((load_config(self.workdir).get("worktree") or {}).get("mode") or "fresh")).lower() != "reused"
        except Exception:
            return False

    # --- v0.80.59 reuse of the kit's own green run at the same commit ---
    def _state(self, worktree: str) -> tuple[str, str]:
        """(HEAD sha, why a reuse can't apply). A tree with changes outside the kit's own notes can't be keyed by a commit."""
        try:
            sha = (_bounded(["git", "-C", worktree, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30).stdout or "").strip()
        except Exception:
            sha = ""
        if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            return "", "no commit"
        dirty = sorted(x for x in self._dirty(worktree) if not x.startswith(_KIT_PATHS))
        return sha, (f"uncommitted changes ({', '.join(x.lstrip('?') for x in dirty[:3])})" if dirty else "")

    def _vpath(self) -> Path:
        return self._log_dir() / VERIFIED

    def _verified(self, key: str, cfg: dict, entries: list, worktree: str, tdir: str) -> dict | None:
        import json
        try:
            rec = json.loads(self._vpath().read_text(encoding="utf-8")).get(key)
        except Exception:
            return None
        if not rec or time.time() - float(rec.get("at") or 0) > float(cfg.get("reuse_hours") or 24) * 3600:
            return None
        for e in entries:   # a build folder someone deleted: run it (nothing to stand on)
            if uses_build_dir([e]) and not build_dir(self.workdir, cfg, worktree, tdir, e["name"]).is_dir():
                return None
        return rec

    def _remember(self, key: str, sha: str, worktree: str, ticket: str, task_id: str, res: dict) -> None:
        import json
        import os
        p = self._vpath()
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        d[key] = {"sha": sha, "worktree": str(Path(worktree).resolve()), "ticket": ticket, "task_id": task_id,
                  "at": time.time(), "seconds": res.get("seconds"),
                  "items": [{k: i.get(k) for k in ("name", "summary", "seconds", "log", "build_dir")} for i in res.get("items") or []]}
        d = dict(sorted(d.items(), key=lambda kv: -float(kv[1].get("at") or 0))[:200])
        tmp = p.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
            os.replace(tmp, p)
        except Exception as e:
            print(f"[checks] could not record the green run: {e}")
        self._ledger(ticket, f"kit checks ran: green at {sha[:12]} ({', '.join(i.get('name', '') for i in res.get('items') or [])}; "
                             f"{dur(res.get('seconds'))})")

    def _ledger(self, ticket: str, line: str) -> None:
        if not ticket:
            return
        try:
            from .pipeline import ledger_append
            ledger_append(self.workdir, ticket, [line])
        except Exception:
            pass

    def _reused(self, task_id, ticket, worktree, branch, entries, rec, started, progress) -> dict:
        when = time.strftime("%H:%M", time.localtime(float(rec.get("at") or 0)))
        src = rec.get("task_id") or "?"
        by = {i.get("name"): i for i in rec.get("items") or []}
        items = []
        for e in entries:
            o = by.get(e["name"]) or {}
            items.append({"name": e["name"], "ok": True, "state": "done", "rc": 0, "seconds": 0.0,
                          "summary": f"PASS (reused: green at {rec['sha'][:12]}, {when}, run {src})",
                          "reused": {"sha": rec["sha"], "at": rec.get("at"), "task_id": src,
                                     "seconds": o.get("seconds"), "log": o.get("log"), "build_dir": o.get("build_dir")},
                          "tail": "", "log": o.get("log") or ""})
        self._emit(EventType.checks_started, {"task_id": task_id, "items": [e["name"] for e in entries],
                                              "worktree": worktree, "branch": branch, "sha": rec["sha"], "reused": True})
        self._fleet_checks(task_id, "running", entries)
        for i in items:
            self._fleet_item(task_id, i)
            if progress:
                try:
                    progress(i)
                except Exception:
                    pass
        ended = time.time()
        res = {"ok": True, "items": items, "started": started, "ended": ended, "seconds": round(ended - started, 1),
               "failed": [], "environment": [], "reused": True}
        self._emit(EventType.checks_finished, {"task_id": task_id, "ok": True, "items": items, "started": started,
                                               "ended": ended, "seconds": res["seconds"], "failed": [], "reused": True,
                                               "saved_seconds": rec.get("seconds")})
        self._fleet_checks(task_id, "done", entries, items)
        self._ledger(ticket, f"kit checks reused: green at {rec['sha'][:12]} from run {src} at {when} "
                             f"(same worktree, commit and check commands; saved about {dur(rec.get('seconds'))})")
        return res

    async def _before(self, task_id: str, worktree: str, cmds: list[str], ctx: dict) -> None:
        """v0.80.43 (#10) your commands before every check run (e.g. clear a stale build helper). The kit runs them,
        not an agent; what they print goes to the log, and a failure never stops the checks."""
        for i, c in enumerate(cmds):
            r = await self._run_entry({"name": f"before-{i + 1}", "cmd": c, "timeout_minutes": 2}, ctx)
            self._emit(EventType.agent_thought, {"task_id": task_id, "kind": "checks",
                                                 "text": f"before the checks: `{c[:120]}` → {'ok' if r['ok'] else r['summary']}"})

    async def _classify(self, entry: dict, r: dict, ctx: dict, cfg: dict) -> None:
        """v0.80.43 (#8) environment or code? A known environment signature in the log, or a failing `probe`."""
        if r.get("ok"):
            return
        sig = env_match(r.get("_text") or r.get("tail") or "", cfg.get("env_patterns"))
        if sig:
            r["class"], r["env_reason"] = "environment", f"the log says `{sig}`"
            return
        if entry.get("probe"):
            pr = await self._run_entry({"name": f"{entry['name']}-probe", "cmd": entry["probe"], "timeout_minutes": 3,
                                        "cwd": entry.get("cwd") or ""}, ctx)
            r["probe"] = {"ok": pr["ok"], "summary": pr["summary"], "errors": pr.get("errors") or []}
            if not pr["ok"]:
                r["class"] = "environment"
                r["env_reason"] = f"the toolchain probe fails too (`{entry['probe'][:80]}`: {pr['summary']})"
                return
        r["class"] = "code"

    async def _run_locked(self, task_id, ticket, worktree, entries, ctx, cfg, started, progress) -> dict:
        if cfg.get("before"):
            await self._before(task_id, worktree, cfg["before"], ctx)
        dirty_before = self._dirty(worktree)   # v0.73.15: a check that rewrites tracked files (next build → tsconfig.json)
        sem = asyncio.Semaphore(max(1, cfg["max_parallel"]))
        rerun = cfg["rerun_red"]
        results: dict[str, dict] = {}

        async def _one(entry):
            async with sem:
                ectx = ctx
                if uses_build_dir([entry]):   # v0.80.59 the check's own folder for this worktree + ticket
                    _bd = build_dir(self.workdir, cfg, worktree, ctx.get("_ticket_dir") or ticket, entry["name"])
                    try:
                        _bd.mkdir(parents=True, exist_ok=True)
                        (_bd.parent / ".afk-used").touch()
                    except OSError:
                        pass
                    ectx = {**ctx, "build_dir": str(_bd)}
                r = await self._run_entry(entry, ectx)
                if "build_dir" in ectx:
                    r["build_dir"] = ectx["build_dir"]
                await self._classify(entry, r, ectx, cfg)
                if not r["ok"] and rerun > 0 and r.get("class") != "environment":   # the same machine fails the same way
                    if entry.get("rerun_cmd"):
                        # v0.80.43 (#11) rerun only what failed first; the full suite again only when that is green
                        t = await self._run_entry(dict(entry, name=f"{entry['name']}-rerun", cmd=entry["rerun_cmd"]), ectx)
                        if t["ok"]:
                            r2 = await self._run_entry(entry, ectx)
                            if r2["ok"]:
                                r2["reran"] = True
                            else:
                                await self._classify(entry, r2, ectx, cfg)
                            r = r2
                        else:
                            r["rerun"] = {"ok": False, "summary": t["summary"], "errors": t.get("errors") or []}
                    else:
                        for _ in range(rerun):
                            r2 = await self._run_entry(entry, ectx)
                            if r2["ok"]:
                                r2["reran"] = True
                                r = r2
                                break
                            await self._classify(entry, r2, ectx, cfg)
                            r = r2
                            if r.get("class") == "environment":
                                break
                if r.get("reran") and r.get("ok"):
                    self._record_flaky(entry["name"], ticket)   # §56.8 fail-then-pass
                r.pop("_text", None)
                results[entry["name"]] = r
                self._fleet_item(task_id, r)
                if progress:
                    try:
                        progress(r)
                    except Exception:
                        pass

        await asyncio.gather(*[_one(e) for e in entries])
        items = [results[e["name"]] for e in entries]
        restored = self._restore(worktree, dirty_before)
        if restored:
            self._emit(EventType.agent_thought, {"task_id": task_id, "text": "the checks changed tracked files; restored: "
                                                 + ", ".join(restored[:6]), "kind": "checks"})
        if all(i.get("ok") for i in items):   # v0.73.10: after green checks, warn-only plugin checks (the SEO page check)
            try:
                from . import ext as _ext
                if _ext.has("checks.after", self.workdir):
                    extra = await _ext.call("checks.after", self.workdir, worktree, self._integration())
                    for x in ([extra] if isinstance(extra, dict) else (extra or [])):
                        x["ok"] = True   # warn-first: an after-check never holds a merge
                        items.append(x)
                        self._fleet_item(task_id, x)
            except Exception as e:
                print(f"[checks] after-check skipped: {e}")
        for i in items:   # v0.40.2: the same failure in another ticket gets the same hash (outcomes.py)
            if not i.get("ok") and not i.get("fp"):
                try:
                    from .outcomes import fingerprint as _fp
                    i["fp"] = _fp(f"{i.get('name', '')}\n{i.get('tail') or i.get('summary') or ''}")
                except Exception:
                    pass
        if cfg.get("warm_builds"):   # v0.80.62 a machine failure in a warm folder (a locked PDB, a stale cache): start it over
            import shutil
            for i in items:
                if not i.get("ok") and i.get("class") == "environment" and i.get("build_dir"):
                    shutil.rmtree(i["build_dir"], ignore_errors=True)
                    i["env_reason"] = (i.get("env_reason") or "") + " — its warm build folder was emptied for the next run"
        failed = [i["name"] for i in items if not i["ok"]]
        ended = time.time()
        res = {"ok": not failed, "items": items, "started": started, "ended": ended,
               "seconds": round(ended - started, 1), "failed": failed,
               "environment": [i["name"] for i in items if not i["ok"] and i.get("class") == "environment"]}
        # checks.finished omits the heavy tails
        self._emit(EventType.checks_finished,
                   {"task_id": task_id, "ok": res["ok"],
                    "items": [{k: v for k, v in i.items() if k != "tail"} for i in items],
                    "started": started, "ended": ended, "seconds": res["seconds"],
                    "failed": failed})
        self._fleet_checks(task_id, "done" if res["ok"] else "failed", entries, items)
        return res

    @staticmethod
    def _dirty(worktree: str) -> set:
        """Changed tracked files, and new files git doesn't ignore (prefixed `?`)."""
        import subprocess
        try:
            out = _bounded(["git", "-C", worktree, "diff", "--name-only"], capture_output=True, text=True, timeout=30).stdout
            new = _bounded(["git", "-C", worktree, "ls-files", "--others", "--exclude-standard"], capture_output=True,
                                 text=True, timeout=30).stdout
            return {x.strip() for x in out.splitlines() if x.strip()} | {"?" + x.strip() for x in new.splitlines() if x.strip()}
        except Exception:
            return set()

    def _restore(self, worktree: str, before: set) -> list[str]:
        """Tracked files the checks themselves changed (e.g. `next build` rewriting tsconfig.json) go back to their
        committed content, so a check never leaves the worktree dirty for the done-gate. Files that were already
        changed before the checks are left alone."""
        import subprocess
        changed = sorted(self._dirty(worktree) - set(before or ()))
        tracked = [x for x in changed if not x.startswith("?")]
        created = [x[1:] for x in changed if x.startswith("?")]
        if tracked:
            try:
                _bounded(["git", "-C", worktree, "checkout", "--", *tracked], capture_output=True, text=True, timeout=60)
            except Exception:
                tracked = []
        for f in created:   # a file a check generated (e.g. next-env.d.ts) — not the agent's work, which was committed
            try:
                (Path(worktree) / f).unlink()
            except OSError:
                pass
        return tracked + created

    def _integration(self) -> str:
        """The branch ticket work merges into (what the change is measured against)."""
        try:
            from .config_file import merge_settings, git_policy
            br = merge_settings(self.workdir).get("integration_branch") or git_policy(self.workdir).get("integration_branch")
        except Exception:
            br = None
        if not br:   # v0.77.6 the same rule as everywhere: the repo's default branch, then the current one
            from .branches import default_branch, current_branch
            br = default_branch(self.workdir) or current_branch(self.workdir) or "main"
        return br

    def red_brief_section(self, result: dict) -> str:
        """Markdown block for the ticket brief when checks go red (§49)."""
        local = time.strftime("%Y-%m-%d %H:%M")
        lines = [f"\n## Pre-merge checks red {local} (local)"]
        for i in result.get("items", []):
            verdict = "PASS" if i["ok"] else "FAIL"
            lines.append(f"- {i['name']}: {verdict} ({i.get('summary', '')})"
                         + (f" — ENVIRONMENT, not your code: {i.get('env_reason')}" if i.get("class") == "environment" else ""))
            if not i["ok"] and i.get("errors"):   # v0.80.43 (#12) the lines that matter, before the tail
                lines.append("  first error lines:")
                lines += [f"  - `{e}`" for e in i["errors"][:10]]
            if not i["ok"] and i.get("tail"):
                lines.append("```")
                lines.append(i["tail"])
                lines.append("```")
        return "\n".join(lines) + "\n"

    # --- events / fleet ---
    def _emit(self, etype, data):
        try:
            self.log.append(Event(task_id=data.get("task_id", "checks"), type=etype, data=data))
        except Exception:
            pass

    def _fleet_checks(self, task_id, state, entries, items=None):
        if not self.fleet:
            return
        r = self.fleet.runs.get(task_id)
        if r is None:
            return
        item_states = items or [{"name": e["name"], "state": "pending", "ok": None,
                                 "seconds": 0, "summary": ""} for e in entries]
        r["checks"] = {"state": state, "started": (r.get("checks") or {}).get("started", time.time()),
                       "items": [{"name": i["name"], "state": i.get("state", "pending"),
                                  "seconds": i.get("seconds", 0), "ok": i.get("ok"),
                                  "summary": i.get("summary", "")} for i in item_states]}

    def _record_flaky(self, name, ticket):
        """§56.8: record a fail-then-pass check; a REPEAT flaky adds a NEEDS YOU card
        (a pre-written P0 bug ticket) to the ticket ledger for the user to approve. No quarantine."""
        from . import failures as _fail
        count = _fail.record_flaky(self.workdir, name, ticket)
        if count >= 2 and ticket:
            due, why = _fail.flaky_card_due(self.workdir, name, count)
            if not due:
                print(f"[checks] {name} flaked again ({count}x) — no new card: {why}")
                return
            try:
                from .config_file import load_config
                lp = (load_config(self.workdir).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
                led = self.workdir / lp.replace("{ticket}", ticket)
                led.parent.mkdir(parents=True, exist_ok=True)
                with open(led, "a", encoding="utf-8") as fh:
                    fh.write("\n" + _fail.bug_ticket_for_flaky(name, ticket, count, why) + "\n")
            except Exception:
                pass

    def _fleet_item(self, task_id, r_item):
        if not self.fleet:
            return
        run = self.fleet.runs.get(task_id)
        if run is None or "checks" not in run:
            return
        for it in run["checks"].get("items", []):
            if it["name"] == r_item["name"]:
                it.update({"state": r_item["state"], "seconds": r_item["seconds"],
                           "ok": r_item["ok"], "summary": r_item["summary"]})
