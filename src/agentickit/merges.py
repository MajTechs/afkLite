"""Merge coordinator (UPGRADES §37).

One merge per checkout directory (a lock), an optional auto-merge that instant-approves
only when every safety check passes, rich approval cards computed at gate creation, a
persisted merge history (`.agentickit/merge_history.jsonl`), a notifications feed, and the
pass-check / gate-epoch handshake the protocol-2 hook speaks.

`GateStore` (native.py) stays the gate registry; this module owns the merge-specific
metadata keyed by gate id, the lock, the history and the release loop. Git calls run with
`GIT_OPTIONAL_LOCKS=0` (so our `git status` never takes index.lock under an agent) and a
short timeout, off the event loop.
"""
from __future__ import annotations

import asyncio
import fnmatch
from . import resultblock
from .fsutil import replace as _fsrep
import hashlib
import json
import os
import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
from datetime import datetime, timezone
from pathlib import Path

from .models import Event, EventType

_GIT_TIMEOUT = 2.5
_RELEASE_GRACE_S = 90        # after approval, release once the merge artefacts are gone or this elapses
_STALE_LOCK_S = 15 * 60      # a lock held this long is force-released
GATED_SUBS = {"merge", "pull", "push"}
_LOUD = {"waiting", "auto_approved", "auto_asked", "auto_paused", "auto_resumed",
         "busy_waiting", "passed"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _git(cwd: str, *args: str, timeout: float = _GIT_TIMEOUT) -> tuple[int, str]:
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        r = _bounded(["git", "-C", cwd, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=env)
        return r.returncode, (r.stdout or "")
    except Exception:
        return 1, ""


def _git_full(cwd: str, *args: str, timeout: float = _GIT_TIMEOUT) -> tuple[int, str, str]:
    """`_git` that keeps stderr (v0.55): a refused merge explains itself there ("untracked working tree files would
    be overwritten", index.lock), and `_git` dropped it, so failed kit merges were recorded with an empty reason."""
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        r = _bounded(["git", "-C", cwd, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=env)
        return r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 1, "", f"git {' '.join(args[:1])} timed out after {timeout:.0f} s"
    except Exception as e:
        return 1, "", f"git {' '.join(args[:1])} could not run: {e}"


_INWAY_RE = re.compile(r"(?:untracked working tree files would be (?:overwritten|removed)|local changes to the following files "
                       r"would be overwritten)[^\n]*:\n((?:\s+\S.*\n?)+)", re.I)


def in_the_way(text: str) -> list[str]:
    """v0.75.1: the files git names when it refuses a merge because of the main checkout (untracked or changed files
    in the way) — every one, not the first 800 characters."""
    out = []
    for m in _INWAY_RE.finditer(text or ""):
        out += [ln.strip() for ln in m.group(1).splitlines() if ln.strip() and not ln.strip().lower().startswith(("please", "aborting"))]
    return list(dict.fromkeys(out))


def _merge_error(out: str, err: str) -> str:
    """Why a merge failed, for the gate, the merge history and the park note: git's stderr plus stdout's
    CONFLICT lines. Never empty. v0.75.1: files in the way are listed in full (count + names) at the top."""
    raw = (err or "") + "\n" + (out or "")
    lines = [ln.rstrip() for ln in raw.splitlines() if ln.strip()]
    way = in_the_way(raw)
    head = (f"{len(way)} file(s) in the main checkout are in the way — move, commit or delete them, then retry: "
            + ", ".join(way[:60]) + (" …" if len(way) > 60 else "") + "\n") if way else ""
    return (head + "\n".join(lines))[:4000] or "git merge failed with no output"


_CONFLICT_RE = re.compile(r"^CONFLICT \(", re.M)   # "Automatic merge failed" alone also follows a lock error
# v0.72.4: git 2.5x says "unable to write .git/index" (older: "Unable to write index") — both are a held index lock
_LOCK_RE = re.compile(r"index\.lock|unable to write (?:new )?(?:\S*[/\\])?index\b|Unable to create .*\.lock", re.I)


def _conflict_names(out: str) -> list[str]:
    """The conflicting files from `git merge-tree --write-tree --name-only`: after the tree id come the file names, a
    blank line, then git's messages ("Auto-merging …", "CONFLICT (content): …"). v0.80.14: the messages were counted as
    files — one conflicting file read "3 conflicting file(s)"."""
    names = []
    for l in (out or "").splitlines()[1:]:
        if not l.strip():
            break
        if l.startswith(("Auto-merging ", "CONFLICT ", "warning:", "error:", "fatal:")):
            continue
        names.append(l.strip())
    return names[:40] or ["(conflict)"]


def conflict_error(into: str, names: list[str]) -> str:
    """The reason a ticket goes back to its branch with (reads as a conflict to merge_failure_kind)."""
    shown = ", ".join(names[:6]) + (f" (+{len(names) - 6} more)" if len(names) > 6 else "")
    return (f"CONFLICT (content): the branch conflicts with {into} in {shown}. On the ticket's branch: merge {into} into "
            f"it (`git merge {into}`), resolve those files, re-run the tests, commit, and have the resolution reviewed — "
            f"change nothing else.")


HISTORY_MAX = 2000      # merge history rows kept on disk (the oldest go)


def merge_failure_kind(error: str) -> str:
    """'conflict': the branch conflicts with the integration branch; a rework on the branch can fix that (handoff).
    'checkout': git refused because of the main checkout (files in the way, index.lock, a timeout); no rerun of
    the ticket changes the checkout, so it asks the owner once instead of handing off until the cap."""
    return "conflict" if _CONFLICT_RE.search(error or "") else "checkout"


def _toplevel(d: str) -> str | None:
    rc, out = _git(d, "rev-parse", "--show-toplevel")
    return os.path.normcase(os.path.normpath(out.strip())) if rc == 0 and out.strip() else None


def _git_dir(d: str) -> str | None:
    rc, out = _git(d, "rev-parse", "--absolute-git-dir")
    return out.strip() if rc == 0 and out.strip() else None


def _head(d: str) -> str | None:
    rc, out = _git(d, "rev-parse", "HEAD")
    return out.strip() if rc == 0 and out.strip() else None


def _rev(d: str, ref: str) -> str:
    rc, out = _git(d, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return out.strip() if rc == 0 else ""


def _branch(d: str) -> str | None:
    rc, out = _git(d, "branch", "--show-current")
    return out.strip() if rc == 0 else None


def default_branch(d: str) -> str:
    """v0.74.2: the repo's default branch (v0.77.6: the one rule lives in branches.py)."""
    from .branches import default_branch as _db
    return _db(d)


def integration_of(c: dict, d: str) -> str:
    return c.get("integration_branch") or default_branch(d)


def drop_redirects(args: list[str]) -> list[str]:
    """Strip shell redirections the hook kept as tokens (`2>&1`, `>`, `| tail`, …) so a
    `git merge --no-ff X -m "…" 2>&1 | tail -5` is not read as a 2-ref merge (§37)."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "|":          # everything after a pipe is another command
            break
        if a in (">", ">>", "<", "2>", "1>", "&>"):
            i += 2
            continue
        if a.startswith(("2>", "1>", ">", "<", "&>")):
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def classify(sub: str, args: list[str], dir_is_main: bool) -> str:
    """integration | sync | pull | push | control | multi | other | unknown."""
    if sub == "push":
        return "push"
    if sub == "pull":
        return "pull"
    if sub != "merge":
        return "other"
    clean = drop_redirects(list(args))
    if any(f in ("--abort", "--continue", "--quit") for f in clean):
        return "control"
    refs = [a for a in _after_flags(clean) ]
    if len(refs) > 1:
        return "multi"
    if not refs:
        return "unknown"
    return "integration" if dir_is_main else "sync"


def _after_flags(args: list[str]) -> list[str]:
    """Positional refs of a merge command (drop flags and their values, and -m messages)."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--":
            continue
        if a.startswith("-"):
            if a.split("=", 1)[0] in ("-m", "--message", "-S", "--gpg-sign", "--into-name"):
                skip = "=" not in a
            continue
        out.append(a)
    return out


_SELF_CHECK_RE = re.compile(r"\bself[- ]?check", re.I)   # a manager's own "review | PASS | self-check"


_PAIR_VERDICT = re.compile(r"\b(review\+security|review\+acceptance|review|security|code|tests?|qa|verify)\s+"
                           r"(pass|passed|fail|failed|blocked)\b")
_LEAN_REVIEW_RE = re.compile(r"\breview(?:\+security)?:\s*(PASS|REWORK open)\b[^\n]*\(lean")   # v0.80.75
_COLON_VERDICT = re.compile(r"(?:^|\s)[a-z][a-z+\-]*:\s*(?:pass|passed|fail|failed|blocked)\b")


_VERDICT_WORD = re.compile(r"^\W*(pass(?:ed)?|fail(?:ed|ure)?|blocked|changes(?:[ _-]requested)?|rejected?)\b", re.I)
_SHA_RE = re.compile(r"^[0-9a-f]{3,40}$", re.I)


def _line_verdict(line: str) -> str:
    """'pass' | 'fail' | '' for one ledger line, read from the verdict place only: `stage | VERDICT | commit | …` or
    `stage: VERDICT commit …`. FAIL / BLOCKED / CHANGES need no commit; a PASS without the commit it is about is nothing."""
    low = line.strip().lstrip("-*• ").strip()
    word, sha = "", ""
    if "|" in low:
        cols = [c.strip() for c in low.split("|")]
        if len(cols) >= 2:
            m = _VERDICT_WORD.match(cols[1])
            word = m.group(1).lower() if m else ""
            sha = cols[2].split()[0] if len(cols) > 2 and cols[2].split() else ""
    if not word:
        m = re.search(r"(?:^|\s)[A-Za-z][A-Za-z+\-]*:\s*(.+)$", low)
        if m:
            mm = _VERDICT_WORD.match(m.group(1))
            word = mm.group(1).lower() if mm else ""
            rest = m.group(1)[mm.end():].split() if mm else []
            sha = rest[0] if rest else ""
    if not word:
        return ""
    if not word.startswith("pass"):
        return "fail"
    return "pass" if _SHA_RE.match(sha.strip("`'\"()[],.;")) else ""


def _ledger_verdicts(lines: list[str], security_required: bool = True) -> dict:
    """Per-stage ledger verdicts (§37 pipeline check): {passed{review,security,code}, open_fail,
    review_self_check}. A later PASS clears an earlier FAIL of the same stage. review_self_check
    is True when every review PASS since the last review FAIL is a manager `self-check`."""
    passed ={"review": False, "security": not security_required, "code": False}
    open_fail = set()
    review_passes: list[bool] = []          # self-check? for each review PASS since the last FAIL
    for l in lines:
        low = l.lower()
        # v0.27.1: free-form manager lines — `review PASS abc; qa PASS abc (41/41); ux CHANGES` — one verdict per
        # stage word, read pair by pair (the manager does not always keep the `stage | PASS | sha` table form).
        pairs = _PAIR_VERDICT.findall(low)
        if pairs and "|" not in low and not _COLON_VERDICT.search(low):
            for st, v in pairs:
                ss = {"review", "security"} if st == "review+security" else \
                     {"review"} if st in ("review", "review+acceptance") else {"security"} if st == "security" else {"code"}
                if v.startswith("pass"):
                    for x in ss:
                        passed[x] = True
                        open_fail.discard(x)
                    if "review" in ss:
                        review_passes.append(bool(_SELF_CHECK_RE.search(low)))
                else:
                    for x in ss:
                        open_fail.add(x)
                        passed[x] = False
                    if "review" in ss:
                        review_passes = []
            continue
        # `stage | PASS | sha` (manager runs, auto-stages) or `- <date> stage: PASS sha (kit pipeline)`
        if "|" not in low and not _COLON_VERDICT.search(low):
            continue
        # v0.80.3 strict: the verdict is the word in the verdict place (`stage | VERDICT | sha`, or `stage: VERDICT sha`),
        # not any "pass" in the line — "code | FAIL | abc | 3 passed, 1 failed" read as a PASS before. FAIL / BLOCKED /
        # CHANGES win, and a PASS counts only with the commit it is about.
        v = _line_verdict(l)
        is_pass, is_fail = v == "pass", v == "fail"
        stages = set()
        if re.search(r"\breview\b", low):
            stages.add("review")
        if re.search(r"\bsecurity\b", low) or "review+security" in low or "review+acceptance" in low:
            stages.add("security" if "security" in low else "review")
            if "review+security" in low:
                stages |= {"review", "security"}
        if re.search(r"\b(code|tests?|qa|verify)\b", low):
            stages.add("code")
        if is_pass:
            for s in stages:
                passed[s] = True
                open_fail.discard(s)
            if "review" in stages:
                review_passes.append(bool(_SELF_CHECK_RE.search(low)))
        elif is_fail:
            for s in stages:
                open_fail.add(s)
                passed[s] = False
            if "review" in stages:
                review_passes = []
    return {"passed": passed, "open_fail": open_fail,
            "review_self_check": bool(review_passes) and all(review_passes)}


def history_landed(workdir: Path, ticket: str, since_iso: str = "", integration: str = "") -> dict | None:
    """The kit's own merge record for `ticket` (§37 merge_history.jsonl, written for hook and kit
    gates alike): an integration merge that moved HEAD, decided at/after `since_iso`, whose commit
    is still an ancestor of `integration`. Returns the history row or None."""
    p = Path(workdir) / ".agentickit" / "merge_history.jsonl"
    try:
        rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    except Exception:
        return None
    since = _parse_iso(since_iso)
    want = (ticket or "").lower()
    for r in sorted(rows, key=lambda r: r.get("time") or "", reverse=True):
        res = r.get("result") or {}
        if (r.get("ticket") or "").lower() != want or r.get("kind") != "integration":
            continue
        if not (res.get("moved") and res.get("commit")):
            continue
        if integration and integration != "HEAD" and r.get("into") and r.get("into") != integration:
            continue
        at = _parse_iso(r.get("finished") or r.get("decided") or r.get("time") or "")
        if since and (at is None or at < since):
            continue
        rc, _out = _git(str(workdir), "merge-base", "--is-ancestor", str(res["commit"]),
                        integration or "HEAD", timeout=15)
        if rc == 0:
            return r
    return None


def _parse_iso(s: str):
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


class MergeCoordinator:
    def __init__(self, log, workdir: Path, gates, fleet, backlog_path: Path | None = None):
        import threading as _th
        # v0.22: kit_merge now runs in a worker thread; tick() (event loop, every 2 s) skips a beat
        # instead of racing it on the same locks / main checkout.
        self._mlock = _th.RLock()
        self.log = log
        self.workdir = Path(workdir)
        self.gates = gates
        self.fleet = fleet
        self.backlog_path = backlog_path or (self.workdir / "BACKLOG.md")
        self.meta: dict[str, dict] = {}          # gid -> merge metadata
        self.locks: dict[str, str] = {}          # toplevel dir -> gid currently merging
        self.epoch = f"{int(time.time())}"       # restarts every daemon start
        self._feed: list[dict] = []
        self._feed_n = 0
        self.state_path = self.workdir / ".agentickit" / "merge_state.json"
        self.history_path = self.workdir / ".agentickit" / "merge_history.jsonl"
        self.state = self._load_state()
        self.kit_gates_path = self.workdir / ".agentickit" / "kit_gates.json"
        self._kit_load()
        try:   # v0.67: a merged-result test finished → its pending cards show the result (and a kit gate re-checks now)
            from . import mergetest as _mt
            _mt._LISTENERS.append(self._on_merged_test)
        except Exception:
            pass

    def _on_merged_test(self, workdir, key: str, res: dict) -> None:
        if Path(workdir).resolve() != self.workdir.resolve():
            return
        from_sha = key.split("..")[-1]
        for gid, m in list(self.meta.items()):
            g = self.gates.get(gid)
            if not g or g.get("status") != "pending" or m.get("sub") != "merge" or m.get("kind") != "integration":
                continue
            sha = _git(m["dir"], "rev-parse", "--verify", "--quiet", m["from"])[1].strip()
            if not sha.startswith(from_sha):
                continue
            if m.get("kit"):
                m["recheck_at"] = 0              # the kit gate loop re-checks it on its next pass, under the merge lock
                continue
            # an agent's (hook) gate: refresh its card now — on a copy of its details, under the merge lock, and only
            # while it is still pending, so a merge running at the same moment never has its card rewritten under it
            if not self._mlock.acquire(timeout=5):
                continue
            try:
                head = _head(m["dir"])
                checks = self._checks(m["kind"], m["dir"], m["from"], m.get("ticket", ""), dict(m["details"]))
                if (self.gates.get(gid) or {}).get("status") == "pending" and _head(m["dir"]) == head:
                    m["checks"] = checks
            except Exception as e:
                print(f"[merges] merged-test refresh failed: {e}")
            finally:
                self._mlock.release()

    # ---------- v0.27: pending kit gates survive a daemon restart ----------
    def _kit_save(self) -> None:
        """Pending kit merge gates (and the id counter) to disk; a restart restores them."""
        try:
            out = {"n": getattr(self.gates, "_n", 0), "gates": {}}
            for gid, m in self.meta.items():
                g = self.gates.get(gid)
                if m.get("kit") and g and g.get("status") == "pending":
                    out["gates"][gid] = {"gate": g, "meta": {k: v for k, v in m.items() if k != "result"}}
            self.kit_gates_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.kit_gates_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(out, default=str), encoding="utf-8")
            tmp.replace(self.kit_gates_path)
        except Exception as e:
            print(f"[merges] kit gate save failed: {e}")

    def _kit_load(self) -> None:
        try:
            d = json.loads(self.kit_gates_path.read_text(encoding="utf-8"))
        except Exception:
            return
        n = int(d.get("n") or 0)
        for gid, e in (d.get("gates") or {}).items():
            g, m = e.get("gate") or {}, e.get("meta") or {}
            if not g or not m or g.get("status") != "pending":
                continue
            m["recheck_at"] = 0                    # re-run its checks on the first pass
            self.gates._gates[gid] = g
            self.meta[gid] = m
            try:
                n = max(n, int(gid.lstrip("g")))
            except ValueError:
                pass
        self.gates._n = max(getattr(self.gates, "_n", 0), n)   # ids never restart below a restored gate

    def recover_interrupted(self) -> str:
        """v0.80.4: the daemon died in the middle of a kit merge. The main checkout is left with MERGE_HEAD and the kit's
        own files (ledger, follow-ups) moved aside. At start: abort that merge and put the files back. '' or what was done.
        Only when the aside folder shows it was a kit merge — a merge you started yourself is never touched."""
        target = _toplevel(self.workdir.as_posix()) or self.workdir.as_posix()
        aside = Path(target) / ".agentickit" / "merge-aside"
        gd = _git_dir(target)
        merging = bool(gd) and (Path(gd) / "MERGE_HEAD").exists()
        kept = [p for p in aside.rglob("*") if p.is_file()] if aside.is_dir() else []
        if not kept and not merging:
            return ""
        if not kept:
            return ""                    # a merge in progress with no kit files aside: yours — left alone
        did = []
        if merging and not (Path(gd) / "index.lock").exists():
            rc, out = _git(target, "merge", "--abort")
            did.append("aborted the half-done merge" if rc == 0 else f"could not abort the half-done merge ({out.strip()[:80]})")
        n = 0
        for src in kept:
            rel = src.relative_to(aside).parts[1:]          # merge-aside/<gate>/<path…>
            if not rel:
                continue
            dst = Path(target).joinpath(*rel)
            if dst.exists() and not merging:
                continue                 # the merge finished and wrote its own copy: never put an older one over it
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
                src.unlink()
                n += 1
            except OSError as e:
                print(f"[merges] could not restore {dst}: {e}")
        try:
            import shutil
            shutil.rmtree(aside, ignore_errors=True)
        except Exception:
            pass
        if n:
            did.append(f"put back {n} kit file(s) that were moved aside for it")
        return ("a kit merge was interrupted by the last shutdown: " + "; ".join(did)) if did else ""

    def recheck_kit_gates(self, every_s: float = 60.0) -> list[dict]:
        """v0.27: a pending kit gate re-runs its checks every minute. When something blocking it was
        fixed meanwhile (a dirty checkout committed, a ledger PASS written) and auto-merge is on, it
        merges now instead of waiting for a click that may never come. Call off the event loop."""
        done = []
        if not self._mlock.acquire(blocking=False):
            return done
        try:
            c = self._cfg()
            now = time.time()
            for gid, m in list(self.meta.items()):
                g = self.gates.get(gid)
                if not (m.get("kit") and g and g.get("status") == "pending"):
                    continue
                if now < float(m.get("recheck_at") or 0):
                    continue
                m["recheck_at"] = now + every_s
                target, branch, ticket = m["dir"], m["from"], m.get("ticket", "")
                if _git(target, "rev-parse", "--verify", "--quiet", branch)[0] != 0:
                    continue                       # branch gone: leave it to the person
                m["sha"] = _rev(target, branch)
                m["details"] = self._details("integration", target, branch, ticket)
                m["checks"] = self._checks("integration", target, branch, ticket, m["details"])
                ok, _why = self._auto_eligible("integration", m["checks"])
                busy = self.locks.get(target)
                if ok and c["auto_merge"] and not (busy and busy != gid):
                    self._approve(gid, how="auto", message="kit auto-merge: checks passed on re-check")
                    self._emit(EventType.merge_auto_approved, {"gate": gid, "ticket": ticket, "kind": "integration", "recheck": True})
                    done.append(self._run_kit_merge(gid))
            self._kit_save()
        finally:
            self._mlock.release()
        return done

    # ---------- settings / state ----------
    def _cfg(self) -> dict:
        from .config_file import merge_settings
        return merge_settings(self.workdir)

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {"auto_paused": False, "paused_reason": "", "last_verify": None}

    def _save_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except Exception:
            pass

    def settings(self) -> dict:
        c = self._cfg()
        return {"auto_merge": c["auto_merge"], "auto_paused": self.state.get("auto_paused", False),
                "paused_reason": self.state.get("paused_reason", ""),
                "allowed_dirty": c["allowed_dirty"], "manual_pass_seconds": c["manual_pass_seconds"],
                "design_docs_glob": c["design_docs_glob"], "ledger_path": c["ledger_path"],
                "integration_branch": c["integration_branch"]}

    def set_auto_merge(self, on: bool) -> dict:
        from .config_file import set_git_option
        set_git_option(self.workdir, "auto_merge", bool(on))
        self._emit(EventType.merge_settings, {"auto_merge": bool(on)})
        self._notice("settings", f"auto-merge {'on' if on else 'off'}", loud=False)
        return self.settings()

    # ---------- feed / events / history ----------
    def _emit(self, etype: EventType, data: dict) -> None:
        self.log.append(Event(task_id="gate", type=etype, data=data))

    def _notice(self, kind: str, text: str, loud: bool | None = None, **extra) -> None:
        self._feed_n += 1
        n = {"seq": self._feed_n, "epoch": self.epoch, "kind": kind, "text": text,
             "loud": bool(loud if loud is not None else (kind in _LOUD)),
             "at": _now()}
        n.update(extra)
        self._feed.append(n)
        if len(self._feed) > 500:
            self._feed = self._feed[-500:]

    def feed(self, since: int = 0, epoch: str = "") -> dict:
        if epoch and epoch != self.epoch:
            since = 0           # daemon restarted — client's cursor is stale
        items = [n for n in self._feed if n["seq"] > since]
        return {"epoch": self.epoch, "notices": items,
                "last": self._feed_n}

    def _history_write(self) -> None:
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.history_path.with_suffix(".jsonl.tmp")
            rows = [m["history"] for m in self.meta.values() if m.get("history")]
            # keep any previously persisted rows for gids no longer in memory
            rows_by_id = {r["id"]: r for r in self._history_rows_on_disk()}
            for r in rows:
                rows_by_id[r["id"]] = r
            ordered = sorted(rows_by_id.values(), key=lambda r: r.get("time", ""))[-HISTORY_MAX:]   # v0.80.21 bounded
            tmp.write_text("\n".join(json.dumps(r) for r in ordered) + "\n", encoding="utf-8")
            _fsrep(tmp, self.history_path)   # v0.80.21 Windows: a reader holding the file no longer loses the write
        except Exception:
            pass

    def _history_rows_on_disk(self) -> list[dict]:
        try:
            return [json.loads(l) for l in self.history_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        except Exception:
            return []

    def history(self, kind: str = "merges", limit: int = 100, offset: int = 0) -> list[dict]:
        rows = self._history_rows_on_disk()
        if kind == "integration":
            rows = [r for r in rows if r.get("kind") == "integration"]
        rows = sorted(rows, key=lambda r: r.get("time", ""), reverse=True)[max(0, offset):max(0, offset) + limit]
        # list view omits the heavy fields
        light = []
        for r in rows:
            light.append({k: r.get(k) for k in ("id", "gate", "time", "decided", "finished",
                          "ticket", "title", "kind", "from", "into", "how", "result", "stat", "verify",
                          "source", "task_id")})
        return light

    def history_get(self, hid: str) -> dict | None:
        for r in self._history_rows_on_disk():
            if r.get("id") == hid:
                return r
        return None

    # ---------- ticket / ledger helpers ----------
    def _ticket_of(self, branch: str, args: list[str]) -> str:
        from .native import _extract_ticket_id
        raw = ""
        for cand in ([branch] + [a for a in args if not str(a).startswith("-")]):
            t = _extract_ticket_id(cand or "")
            if t:
                raw = t
                break
        if not raw:
            return ""
        # resolve to the board's canonical id (branches are often lower-cased from it)
        try:
            from .backlog import load_backlog
            for t in load_backlog(self.backlog_path).tickets:
                if t.id.lower() == raw.lower():
                    return t.id
        except Exception:
            pass
        return raw

    def _board_title(self, ticket: str) -> str:
        try:
            from .backlog import load_backlog
            t = load_backlog(self.backlog_path).get(ticket)
            return t.title if t else ""
        except Exception:
            return ""

    def _ledger_path(self, ticket: str) -> Path:
        tpl = self._cfg()["ledger_path"]
        return self.workdir / tpl.replace("{ticket}", ticket)

    def _ledger_tail(self, ticket: str, n: int = 8) -> list[str]:
        try:
            from .fsutil import read_lenient
            lines = read_lenient(self._ledger_path(ticket)).splitlines()
            return [l for l in lines if l.strip()][-n:]
        except Exception:
            return []

    def pipeline_check(self, ticket: str, security_required: bool = True) -> tuple[bool, str]:
        """Ledger must show review + security + a code/test PASS, with no unresolved FAIL (§37).
        §51: when security_required is False (branch diff matches no security glob) the security
        PASS is waived. §50: `review+acceptance` counts as a review PASS."""
        lines = [l.strip() for l in self._ledger_tail(ticket, 200)]
        if not lines:
            return False, "no ledger" + self._ledger_hint(ticket)
        v = _ledger_verdicts(lines, security_required)
        if self._lean(ticket):   # v0.49 lean mode (v0.52: or a ticket mode auto routed lean): the checks are the review; a security PASS only where security_globs match
            # v0.80.75 lean's one review: findings still open after its one rework round hold the merge for you
            last = [m.group(1) for m in (_LEAN_REVIEW_RE.search(l) for l in lines) if m]
            if last and last[-1].startswith("REWORK"):
                return False, "the lean review still has open findings after one rework round — read them in the ledger" + self._ledger_hint(ticket)
            v["passed"]["review"] = True
            v["open_fail"].discard("review")
        if v["open_fail"]:
            return False, "unresolved " + "/".join(sorted(v["open_fail"])) + " FAIL/BLOCKED in ledger"
        missing = [s for s, ok in v["passed"].items() if not ok]
        if missing:
            return False, "ledger missing PASS for " + "/".join(missing) + self._ledger_hint(ticket, tuple(missing))
        return True, ""

    def _ledger_hint(self, ticket: str, stages: tuple = ("review", "security")) -> str:
        """v0.80.42 (BUGS-T10) the file the merge read, and PASS lines sitting in another file for the ticket."""
        try:
            from .donegate import stray_ledgers
            rel = self._cfg()["ledger_path"].replace("{ticket}", ticket)
            st = [x for x in stages if x in ("review", "security", "code", "qa")]
            others = stray_ledgers([self.workdir], rel, ticket, tuple(st) or ("review", "security"))
            return (f" (read `{rel}`" + (f"; PASS lines are in {', '.join('`' + o + '`' for o in others)}, which nothing reads"
                                          if others else "") + ")")
        except Exception:
            return ""

    def _lean(self, ticket: str = "") -> bool:
        try:
            from .pipeline import lean_routed as _lr
            return _lr(self.workdir, ticket)
        except Exception:
            return False

    def auto_stage_needs(self, ticket: str, security_required: bool = True) -> list[str]:
        """The stages the kit runs itself before a kit merge (checks.auto_stages): `review` when
        the ledger has no review PASS (or only a self-check one) and `security` when required
        without a PASS. The code stage stays the pre-merge checks' job."""
        ok, _why = self.pipeline_check(ticket, security_required)
        v = _ledger_verdicts([l.strip() for l in self._ledger_tail(ticket, 200)], security_required)
        if ok and not v["review_self_check"]:
            return []
        need = []
        if not v["passed"]["review"] or v["review_self_check"]:
            need.append("review")
        if security_required and not v["passed"]["security"]:
            need.append("security")
        return need

    def append_ledger(self, ticket: str, line: str) -> None:
        """Append one line to the ticket's run ledger (the kit's own stage verdicts)."""
        p = self._ledger_path(ticket)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")

    # ---------- card details + safety checks ----------
    def _details(self, kind: str, target: str, from_ref: str, ticket: str) -> dict:
        c = self._cfg()
        d: dict = {"commits": [], "commits_total": 0, "files": [], "files_total": 0,
                   "added": 0, "deleted": 0, "conflicts": [], "dirty": [],
                   "ledger_tail": self._ledger_tail(ticket), "checks": [], "design_doc": None}
        head = _head(target)
        # commits HEAD..from
        rc, out = _git(target, "log", f"HEAD..{from_ref}", "--format=%h%x09%s", "-n", "60")
        if rc == 0:
            rows = [x.split("\t", 1) for x in out.splitlines() if "\t" in x]
            d["commits_total"] = len(rows)
            d["commits"] = [{"hash": h, "subject": s} for h, s in rows[:30]]
        # files + churn HEAD...from
        rc, out = _git(target, "diff", "--numstat", f"HEAD...{from_ref}")
        if rc == 0:
            files = []
            for ln in out.splitlines():
                cols = ln.split("\t")
                if len(cols) != 3:
                    continue
                a = int(cols[0]) if cols[0].isdigit() else 0
                de = int(cols[1]) if cols[1].isdigit() else 0
                d["added"] += a
                d["deleted"] += de
                files.append({"path": cols[2], "added": a, "deleted": de})
            d["files_total"] = len(files)
            d["files"] = sorted(files, key=lambda f: f["added"] + f["deleted"], reverse=True)[:40]
        # conflict dry run (git 2.55: --write-tree; fall back to a plain merge-tree)
        rc, out = _git(target, "merge-tree", "--write-tree", "--name-only", "HEAD", from_ref)
        if rc != 0:
            d["conflicts"] = _conflict_names(out)
        # dirty tracked files (minus allowed_dirty)
        rc, out = _git(target, "status", "--porcelain", "--untracked-files=no")
        if rc == 0:
            dirty = []
            kit_files = self._kit_file_globs()   # v0.55: ledger / follow-ups: moved aside for the merge, not in its way
            for ln in out.splitlines():
                p = ln[3:].strip()
                if p and not any(fnmatch.fnmatch(p, g) for g in c["allowed_dirty"]) \
                        and not resultblock.is_kit_owned(p) and not any(fnmatch.fnmatch(p, g) for g in kit_files):
                    if ln[:2] == " M":   # v0.80.10: line endings only — not in the merge's way
                        try:
                            from .worktrees import eol_only as _eol
                            if _eol(Path(target), p.strip('"')):
                                continue
                        except Exception:
                            pass
                    dirty.append(p)
            # v0.80.15: a loose file the merge does not touch is not in its way (git merges past it). Only files the
            # merge also changes hold it. Before, one rewritten .meta in the main folder held every merge.
            touched = None
            if kind == "integration" and dirty and from_ref:
                rc2, out2 = _git(target, "diff", "--name-only", f"HEAD...{from_ref}")
                if rc2 == 0:
                    touched = {x.strip() for x in out2.splitlines() if x.strip()}
            if touched is not None:
                d["loose"] = [x for x in dirty if x.strip('"') not in touched][:40]
                dirty = [x for x in dirty if x.strip('"') in touched]
            d["dirty"] = dirty[:40]
        # design doc
        glob = c["design_docs_glob"]
        if glob and ticket:
            rel = glob.replace("{ticket}", ticket)
            rc, out = _git(target, "ls-files", rel)
            hits = [l for l in out.splitlines() if l.strip()] if rc == 0 else []
            if not hits:
                rc2, out2 = _git(self.workdir.as_posix(), "ls-files", rel)
                hits = [l for l in out2.splitlines() if l.strip()] if rc2 == 0 else []
            if hits:
                d["design_doc"] = hits[0]
        d["head"] = head
        return d

    def _checks(self, kind: str, target: str, from_ref: str, ticket: str, details: dict) -> list[dict]:
        c = self._cfg()
        checks = []
        # 1. verify not red
        red = self.state.get("auto_paused", False)
        checks.append({"id": "verify", "ok": not red,
                       "detail": self.state.get("paused_reason", "") if red else "no red verify"})
        # 2. pipeline clean (integration only)
        if kind == "integration":
            sec_req, sec_detail = self._security_required(target, from_ref, c)
            ok, why = self.pipeline_check(ticket, security_required=sec_req)
            detail = why or ("review+code PASS" + ("" if sec_req else f"; {sec_detail}")
                             if not sec_req else "review+security+code PASS")
            checks.append({"id": "pipeline", "ok": ok, "detail": detail})
        # 3. checkout clean
        br = _branch(target)
        want = integration_of(c, target) if kind == "integration" else None   # v0.74.2: the default branch when unset
        branch_ok = True
        detail = f"on {br}"
        if kind == "integration" and want and br != want:
            branch_ok = False
            detail = f"on {br}, expected {want}"
        if kind == "sync" and ticket and br and ticket not in br:
            branch_ok = False
            detail = f"on {br}, expected a {ticket} branch"
        gd = _git_dir(target)
        has_lock = bool(gd) and (Path(gd) / "index.lock").exists()
        has_merge = bool(gd) and (Path(gd) / "MERGE_HEAD").exists()
        clean = branch_ok and not has_lock and not has_merge and not details["dirty"]
        if has_lock:
            detail += ", index.lock present"
        if has_merge:
            detail += ", MERGE_HEAD present"
        if details["dirty"]:
            shown = ", ".join(details["dirty"][:3]) + (f" +{len(details['dirty']) - 3}" if len(details["dirty"]) > 3 else "")
            detail += (f" — {len(details['dirty'])} file(s) in the main folder have uncommitted changes that this merge also "
                       f"changes: {shown}. Commit or discard them there, then approve (the ticket itself is fine)")
        elif details.get("loose"):
            detail += f", {len(details['loose'])} loose file(s) in the main folder, not touched by this merge"
        checks.append({"id": "checkout", "ok": clean, "detail": detail})
        # 4. conflict-free
        checks.append({"id": "conflict", "ok": not details["conflicts"],
                       "detail": "conflict-free" if not details["conflicts"]
                                 else f"{len(details['conflicts'])} conflicting file(s)"})
        # 4b. v0.46 policy: changes to human_merge paths always wait for the owner
        if kind == "integration":
            try:
                from .policy import merge_holds as _mh
                held = _mh(self.workdir, target, from_ref)
                if held:
                    checks.append({"id": "policy", "ok": False, "detail": "policy: needs your merge — " + ", ".join(held[:4])
                                   + (f" +{len(held) - 4}" if len(held) > 4 else "")})
            except Exception as e:   # v0.80.3: a rule that can't be read holds — it never lets the merge through unread
                checks.append({"id": "policy", "ok": False, "detail": f"policy could not be read ({type(e).__name__}: {str(e)[:80]}) — held until it can"})
        # 4b2. v0.57 autonomy: the strictest tier the change touches decides who merges it
        if kind == "integration":
            try:
                from . import ext as _ext   # v0.62: from the governance plugin (none → the default, L3)
                lv = _ext.call("merge.level", self.workdir, target, from_ref, default=None)
                if lv:
                    details["autonomy"] = lv
                if lv and lv["level"] != "L3":
                    need = "the kit never merges it — apply the branch yourself" if lv["level"] == "L0" else \
                        f"{lv['needed']} approval{'s' if lv['needed'] != 1 else ''}"
                    checks.append({"id": "autonomy", "ok": True, "warn": True, "hold": True,
                                   "detail": f"{lv['level']} · {lv['label']} ({lv['tier']}): {need}" + (f" — {lv['note']}" if lv["note"] else "")})
            except Exception as e:
                checks.append({"id": "autonomy", "ok": False, "hold": True,
                               "detail": f"the autonomy tier could not be read ({type(e).__name__}: {str(e)[:80]}) — held until it can"})
        # 4c. v0.51 warn-first evidence rows: tests run after the last change, weakened tests, new dependencies
        if kind == "integration":
            for row in self._evidence_rows(target, from_ref, ticket):
                checks.append(row)
        # 5. v0.36: the owner's diff-review comments hold the merge until resolved
        if kind == "integration" and ticket:
            try:
                from .reviews import holding as _hold
                hl = _hold(self.workdir, ticket)
            except Exception:
                hl = []
            if hl:
                sent = sum(1 for c in hl if c.get("status") == "sent")
                d = (f"{len(hl)} review comment(s) not resolved"
                     + (f" — {sent} went to the coder; check the fix, then resolve them under review card & diff" if sent
                        else " — send them to the coder or resolve them under review card & diff"))
                checks.append({"id": "review", "ok": False, "detail": d})
        return checks

    def _unread_row(self, mod: str, rid: str, e: Exception) -> dict | None:
        """v0.80.3 block means block: a check set to `block` that can't be read holds the merge (it used to vanish from
        the card and the merge went through). In warn mode it shows as a warning; off stays off."""
        try:
            import importlib
            mode = str(importlib.import_module(f".{mod}", __package__).settings(self.workdir))
        except Exception:
            mode = "warn"
        if mode == "off":
            return None
        block = mode == "block"
        return {"id": rid, "ok": not block, "warn": True, "hold": block,
                "detail": f"{rid}: could not be read ({type(e).__name__}: {str(e)[:80]})" + (" — held (mode: block)" if block else "")}

    def _evidence_rows(self, target, from_ref: str, ticket: str) -> list[dict]:
        rows = []

        def unread(mod, rid, e):
            r = self._unread_row(mod, rid, e)
            if r:
                rows.append(r)
        try:
            from . import evidence as _ev
            r = _ev.gate_row(self.log, self.workdir, ticket)
            if r:
                rows.append(r)
        except Exception as e:
            unread("evidence", "evidence", e)
        try:   # v0.80.75 proof: contract tests red before the change, mutation check on the new code (amber when weak)
            from . import ext as _ext
            r = _ext.call("proof.gate_row", self.workdir, ticket or "")
            if r:
                rows.append(r)
        except Exception:
            pass
        try:   # v0.83.0 suppression guard: new noqa / ts-ignore / "for now" comments (amber; block holds the merge)
            from . import ext as _ext
            r = _ext.call("suppress.gate_row", self.workdir, target, from_ref)
            if r:
                rows.append(r)
        except Exception:
            pass
        try:   # v0.82.0 core mode: the spec check's open items (amber)
            from . import ext as _ext
            r = _ext.call("spec.gate_row", self.workdir, ticket or "")
            if r:
                rows.append(r)
        except Exception:
            pass
        try:   # v0.53 conflict predictor: other open branches that touch the same files
            from . import conflicts as _cf
            r = _cf.gate_row(target, integration_of(self._cfg(), target) or (_branch(target) or ""), from_ref)
            if r:
                rows.append(r)
        except Exception:
            pass
        try:   # v0.67: the tests on the merge RESULT (a throwaway worktree; runs in the background, the card refreshes)
            from . import mergetest as _mt
            r = _mt.gate_row(self.workdir, target, from_ref, ticket or "", self.log)
            if r:
                rows.append(r)
        except Exception as e:
            unread("mergetest", "merged", e)
        for mod in ("testguard", "depgate", "rulechecks", "lessonchecks"):
            try:
                import importlib
                r = (importlib.import_module(f".{mod}", __package__).gate_row(self.workdir, target, from_ref, ticket=ticket or "") if mod in ("testguard", "lessonchecks")
                     else importlib.import_module(f".{mod}", __package__).gate_row(self.workdir, target, from_ref))
                if r:
                    rows.append(r)
            except Exception as e:
                if mod != "lessonchecks":
                    unread(mod, {"testguard": "tests", "depgate": "deps", "rulechecks": "rules"}[mod], e)
        return rows

    # ---------- request handling ----------
    def handle_request(self, body: dict) -> dict:
        """The protocol-2 hook POSTs here for every gated git call that passed policy."""
        cwd = body.get("cwd", "") or self.workdir.as_posix()
        started = float(body.get("started") or time.time())
        calls = body.get("merges") or []
        c = self._cfg()
        # pick the first gated call (merge/pull/push)
        gated = [m for m in calls if m.get("sub") in GATED_SUBS]
        if not calls and body.get("unparsed"):
            gated = [{"sub": "merge", "args": [], "dir": cwd}]
        if not gated:
            # nothing to gate (shouldn't happen — hook only POSTs for gated), approve
            g = self.gates.create(body.get("command", ""), cwd, body.get("session", ""), kind="other")
            self.gates.decide(g["id"], True, "nothing to gate", auto=True)
            return {"status": "approved", "id": g["id"], "epoch": self.epoch, "kind": "other"}

        call = gated[0]
        sub, args, d = call.get("sub", "merge"), call.get("args", []), call.get("dir") or cwd
        target = _toplevel(d) or os.path.normcase(os.path.normpath(d))
        main_top = _toplevel(self.workdir.as_posix())
        dir_is_main = (target == main_top)
        kind = classify(sub, args, dir_is_main)
        br = _branch(target) or ""
        from_ref = (_after_flags(drop_redirects(list(args))) or [""])[0] if sub == "merge" else ""
        ticket = self._ticket_of(from_ref or br, args)
        title = self._board_title(ticket)
        into = c["integration_branch"] if kind == "integration" else br

        # control commands (--abort/--continue/--quit), push, pull never take the lock here;
        # push/pull still gate for the human but don't block on the merge lock.
        takes_lock = kind in ("integration", "sync", "other", "multi", "unknown")

        # busy? (protocol-2 hooks can wait; protocol-1 becomes a pending gate with a note)
        proto = int(body.get("proto") or 1)
        if takes_lock and target in self.locks and proto >= 2:
            busy_gid = self.locks[target]
            bm = self.meta.get(busy_gid, {})
            self._notice("busy_waiting", f"{ticket or 'a merge'} waiting behind {bm.get('ticket','?')}",
                         ticket=ticket, dir=target)
            self._emit(EventType.merge_busy, {"ticket": ticket, "behind": bm.get("ticket"), "dir": target})
            return {"status": "busy", "epoch": self.epoch,
                    "busy_with": {"gate": busy_gid, "ticket": bm.get("ticket"), "dir": target},
                    "kind": kind, "ticket": ticket}

        details = self._details(kind, target, from_ref, ticket) if sub == "merge" else {
            "commits": [], "files": [], "conflicts": [], "dirty": [], "ledger_tail": [], "design_doc": None}
        checks = self._checks(kind, target, from_ref, ticket, details) if sub == "merge" else []

        g = self.gates.create(body.get("command", ""), cwd, body.get("session", ""),
                              kind=kind, ticket=ticket, title=title, dir=target,
                              **{"from": from_ref, "into": into})
        gid = g["id"]
        pass_at = started + c["manual_pass_seconds"]
        self.meta[gid] = {"gid": gid, "kind": kind, "ticket": ticket, "title": title,
                          "dir": target, "from": from_ref, "into": into, "sub": sub, "args": args,
                          "started": started, "pass_at": pass_at, "details": details,
                          "checks": checks, "baseline_head": None, "how": None,
                          "command": body.get("command", ""), "proto": proto}

        # v0.80.14: a merge inside a ticket's own folder (bringing the integration branch or another branch into the
        # ticket's branch, conflicts included) changes nothing but that branch — resolving a conflict there is the work.
        # It never waits for you; what reaches the integration branch still goes through its own merge card.
        if kind == "sync" and self._own_folder(target):
            self._approve(gid, how="auto", message="merge inside the ticket's own folder")
            self._emit(EventType.merge_auto_approved, {"gate": gid, "ticket": ticket, "kind": kind, "own_folder": True})
            return self._respond(gid, "approved")
        # auto-merge?
        auto_ok, reasons = self._auto_eligible(kind, checks)
        if auto_ok and c["auto_merge"]:
            self._approve(gid, how="auto", message="auto-merge: all checks passed")
            self._emit(EventType.merge_auto_approved, {"gate": gid, "ticket": ticket, "kind": kind})
            self._notice("auto_approved", f"auto-merged {ticket or kind}", ticket=ticket)
            return self._respond(gid, "approved")
        if c["auto_merge"] and kind in ("integration", "sync"):
            self._emit(EventType.merge_fallback, {"gate": gid, "ticket": ticket, "reasons": reasons})
            self._notice("auto_asked", f"auto-merge asked you on {ticket or kind}: {'; '.join(reasons)}",
                         ticket=ticket)
        else:
            self._notice("waiting", f"merge gate waiting: {ticket or kind}", ticket=ticket)
        return self._respond(gid, "pending")

    def _own_folder(self, target: str) -> bool:
        """Is this checkout one of the kit's ticket folders (.agentickit/worktrees/…), not the main checkout?"""
        try:
            from .worktrees import WT_ROOT
            root = (Path(self.workdir) / WT_ROOT).resolve()
            return root in Path(target).resolve().parents
        except Exception:
            return False

    def _auto_eligible(self, kind: str, checks: list[dict]) -> tuple[bool, list[str]]:
        if kind not in ("integration", "sync"):
            return False, [f"{kind} is never auto-merged"]
        bad = [c["detail"] for c in checks if not c["ok"] or c.get("hold")]
        return (not bad), bad

    def _respond(self, gid: str, status: str) -> dict:
        m = self.meta[gid]
        return {"status": status, "id": gid, "epoch": self.epoch, "kind": m["kind"],
                "ticket": m["ticket"], "from": m["from"], "into": m["into"],
                "details": m["details"], "checks": m["checks"], "auto": m["how"] == "auto",
                "pass_at": m["pass_at"], "pass_check": max(0, int(m["pass_at"] - time.time() - 20))}

    # ---------- approve / reject / pass ----------
    def _approve(self, gid: str, how: str, message: str = "") -> None:
        m = self.meta[gid]
        self.gates.decide(gid, True, message, auto=(how == "auto"))
        m["how"] = how
        m["decided"] = _now()
        m["baseline_head"] = _head(m["dir"])     # capture HEAD at approval, not creation
        self.locks[m["dir"]] = gid
        self._record_history(gid)

    def decide(self, gid: str, approved: bool, message: str = "", force: bool = False, who: str | None = None) -> dict:
        """v0.80.3: one decision at a time (two clicks, two tabs, the phone and the dashboard), and only on a gate that
        is still waiting — an approved gate is not approved again (it merged twice) and a merged one is not rejected."""
        with self._mlock:
            return self._decide(gid, approved, message, force, who)

    def _decide(self, gid: str, approved: bool, message: str = "", force: bool = False, who: str | None = None) -> dict:
        m = self.meta.get(gid)
        g = self.gates.get(gid)
        if not g:
            raise KeyError("gate not found")
        if g.get("status") != "pending":
            st = "merged" if (m or {}).get("result", {}).get("moved") else g.get("status")
            return {"ok": False, "status": st, "error": f"this gate is already {st}" + (" — to undo a merge, roll the ticket back" if not approved else "")}
        if not approved:
            self.gates.decide(gid, False, message)
            if m:
                m["how"] = "rejected"
                m["decided"] = _now()
                m["rejected_by"] = who or ""
                self._record_history(gid)
            self._kit_save()
            self._notice("rejected", f"rejected {m['ticket'] if m else gid}", loud=False)
            if m and m.get("kit") and m.get("ticket") and self._on_kit_merge:
                # v0.80.3 no silent end: a rejected kit gate left its ticket "in progress" for ever when auto-continue
                # wasn't watching it. The ticket is blocked with your reason on a NEEDS YOU card.
                try:
                    conf = []
                    try:   # v0.80.14: a card that conflicts and is rejected goes back to its branch to be resolved
                        conf = (self._details("integration", m["dir"], m["from"], m["ticket"]) or {}).get("conflicts") or []
                    except Exception:
                        conf = (m.get("details") or {}).get("conflicts") or []
                    if conf:
                        self._on_kit_merge(m["ticket"], "failed", None, conflict_error(m.get("into") or "the integration branch", conf)
                                           + (f" Your note: {message.strip()}" if (message or "").strip() else ""), m.get("task_id", ""))
                        return {"ok": True, "status": "rejected", "resolve": True}
                    if (message or "").strip():
                        # v0.80.15: rejected with a note = "fix this": the ticket goes back to its branch with your note
                        # (a handoff). Without a note there is nothing to fix — it is parked, as before.
                        self._on_kit_merge(m["ticket"], "rework", None, "you rejected the merge with this note — fix exactly this on "
                                           "the ticket's branch, re-test, have it reviewed again: " + message.strip(), m.get("task_id", ""))
                        return {"ok": True, "status": "rejected", "rework": True}
                    self._on_kit_merge(m["ticket"], "rejected", None, "rejected by you (no note — add one to send it back for a fix)", m.get("task_id", ""), block=True)
                except Exception as e:
                    print(f"[merges] reject callback failed: {e}")
            return {"ok": True, "status": "rejected"}
        # v0.36: open review comments hold the merge — not even `force` approves past them
        if m and m.get("ticket"):
            try:
                from .reviews import holding as _hold
                n = len(_hold(self.workdir, m["ticket"]))
            except Exception:
                n = 0
            if n:
                raise ReviewHold(f"{n} review comment(s) on {m['ticket']} are not resolved — resolve them or send them to the coder")
        # v0.57 autonomy: L0 never merges through the kit; L1 waits for a second, different person
        if m:
            lv = (m.get("details") or {}).get("autonomy") or {}
            if lv.get("level") == "L0" and not force:
                raise AutonomyHold(f"{m.get('ticket') or gid} touches an L0 tier ({lv.get('tier')}): the kit only suggests — apply the branch yourself, or force")
            need = int(lv.get("needed") or 1)
            ap = m.setdefault("approvals", [])
            name = who or ""
            if name and any(a.get("name") == name for a in ap) and need > 1 and len(ap) < need:
                raise AutonomyHold(f"{name} already approved — {lv.get('level')} needs a second, different person")
            if not (name and any(a.get("name") == name for a in ap)):
                ap.append({"name": name, "at": _now()})
            if len(ap) < need and not force:
                self._emit(EventType.merge_settings, {"gate": gid, "approval": name or "unnamed", "of": need})
                try:
                    from . import ext as _ext
                    _ext.call("audit.record", self.workdir, "approval", {"ticket": m.get("ticket"), "gate": gid, "by": name or "unnamed",
                                                   "count": len(ap), "needed": need, "level": lv.get("level")})
                except Exception:
                    pass
                self._kit_save()
                return {"ok": True, "status": "pending", "approvals": [a["name"] or "unnamed" for a in ap], "needed": need}
        # approving: refuse if another merge in this checkout is running, unless force
        if m:
            busy = self.locks.get(m["dir"])
            if busy and busy != gid and not force:
                bm = self.meta.get(busy, {})
                raise _Busy(f"{bm.get('ticket','another merge')} is still merging in this checkout")
            self._approve(gid, how="approved", message=message)
        else:
            self.gates.decide(gid, True, message)
        self._notice("approved", f"approved {m['ticket'] if m else gid}", loud=False)
        if m and m.get("kit"):   # §49: the KIT runs the merge itself after approval
            res = self._run_kit_merge(gid)
            return {"ok": True, "status": res["status"], "commit": res.get("commit"),
                    "error": res.get("error")}
        return {"ok": True, "status": "approved"}

    def pass_check(self, gid: str) -> dict:
        """Called ~20 s before the hook's timeout. Claim the lock if free, else withdraw."""
        m = self.meta.get(gid)
        g = self.gates.get(gid)
        if not g or not m:
            return {"ok": False, "status": "gone"}
        if g["status"] != "pending":
            return {"ok": True, "status": g["status"]}
        try:   # v0.36: the merge window never passes a ticket the owner is still reviewing
            from .reviews import holding as _hold
            if m.get("ticket") and _hold(self.workdir, m["ticket"]):
                m["pass_at"] = time.time() + 600
                return {"ok": True, "status": "pending", "held": "review"}
        except Exception:
            pass
        # v0.80.3: the window is a veto window for a clean gate, never a way past a hold. A policy path that needs your
        # merge, an autonomy tier that needs approvals, a pipeline without its PASS lines: these wait for you, however long.
        try:
            if m.get("kind") == "integration":
                if m.get("kit") or not m.get("checks"):
                    m["details"] = self._details("integration", m["dir"], m["from"], m.get("ticket", ""))
                    m["checks"] = self._checks("integration", m["dir"], m["from"], m.get("ticket", ""), m["details"])
            held = [c for c in (m.get("checks") or []) if c.get("id") in ("policy", "autonomy", "pipeline", "review")
                    and (not c.get("ok") or c.get("hold"))]
        except Exception as e:
            held = [{"id": "checks", "detail": f"the checks could not be read ({type(e).__name__})"}]
        if held:
            m["pass_at"] = time.time() + 600
            return {"ok": True, "status": "pending", "held": held[0].get("id"), "why": held[0].get("detail", "")}
        busy = self.locks.get(m["dir"])
        if busy and busy != gid and m.get("kit"):
            # v0.70.2: a kit gate has no hook waiting on it — it waits its turn behind the other merge instead of being
            # withdrawn (seen live: a withdrawn kit gate parked a finished ticket as "not merged")
            m["pass_at"] = time.time() + 60
            return {"ok": True, "status": "pending", "held": "busy"}
        if busy and busy != gid:
            self.withdraw(gid, how="busy-retried")
            return {"ok": False, "status": "busy",
                    "busy_with": {"ticket": self.meta.get(busy, {}).get("ticket")}}
        self._approve(gid, how="passed after 10 min")
        self._emit(EventType.merge_passed, {"gate": gid, "ticket": m["ticket"]})
        self._notice("passed", f"{m['ticket'] or gid} passed after the merge window", ticket=m["ticket"])
        if m.get("kit"):   # §49: run the kit merge now that it has passed the veto window
            res = self._run_kit_merge(gid)
            return {"ok": True, "status": res["status"], "claimed": True, "commit": res.get("commit")}
        return {"ok": True, "status": "approved", "claimed": True}

    def withdraw(self, gid: str, how: str = "busy-retried") -> dict:
        m = self.meta.get(gid)
        g = self.gates.get(gid)
        if g and g["status"] == "pending":
            g["status"] = "withdrawn"
        if m:
            m["how"] = how
            self._record_history(gid)
            if how == "busy-retried":
                self._emit(EventType.merge_busy_retried, {"gate": gid, "ticket": m["ticket"]})
        return {"ok": True}

    # ---------- release loop ----------
    def tick(self) -> None:
        """Release merge locks whose merge finished (no PostToolUse hook exists). Call ~2 s."""
        if not self._mlock.acquire(blocking=False):
            return
        try:
            self._tick()
        finally:
            self._mlock.release()

    def _prune(self, keep: int = 200, max_n: int = 300) -> int:
        """v0.80.8 housekeeping: settled gates are forgotten from memory (their rows stay in merge_history.jsonl). A long-
        running daemon kept every gate it ever made, each with its diff details."""
        if len(self.meta) <= max_n:
            return 0
        settled = []
        for gid, m in self.meta.items():
            g = self.gates.get(gid) or {}
            if g.get("status") == "pending" or self.locks.get(m.get("dir")) == gid:
                continue
            settled.append((float(m.get("started") or 0), gid))
        settled.sort()
        drop = [gid for _t, gid in settled[: max(0, len(self.meta) - keep)]]
        for gid in drop:
            self.meta.pop(gid, None)
            try:
                self.gates._gates.pop(gid, None)
            except Exception:
                pass
        return len(drop)

    def _tick(self) -> None:
        try:
            self._prune()
        except Exception as e:
            print(f"[merges] prune skipped: {e}")
        now = time.time()
        for target, gid in list(self.locks.items()):
            m = self.meta.get(gid)
            if not m:
                self.locks.pop(target, None)
                continue
            decided = m.get("decided_t") or m.setdefault("decided_t", now)
            gd = _git_dir(target)
            busy_artifacts = bool(gd) and ((Path(gd) / "index.lock").exists()
                                           or (Path(gd) / "MERGE_HEAD").exists())
            head_now = _head(target)
            moved = head_now and head_now != m.get("baseline_head")
            stale = (now - decided) > _STALE_LOCK_S
            ready = (not busy_artifacts and (moved or (now - decided) > _RELEASE_GRACE_S)) or stale
            if not ready:
                continue
            # record the result
            if moved:
                rc, subj = _git(target, "log", "-1", "--format=%s", head_now)
                m["result"] = {"commit": head_now[:12], "short": head_now[:12],
                               "moved": True, "text": subj.strip()}
            else:
                m["result"] = {"commit": None, "moved": False, "text": "no commit (aborted/failed)"}
            self.locks.pop(target, None)
            m["finished"] = _now()
            self._emit(EventType.merge_completed, {"gate": gid, "ticket": m["ticket"],
                                                   "result": m["result"]})
            if m.get("kind") == "integration":
                self._journal_merge(gid, "merged" if moved else "failed", head_now[:12] if moved else None)
            self._notice("finished", f"{m['ticket'] or gid} merge finished", loud=False,
                         ticket=m.get("ticket") or "", task_id=m.get("task_id") or "",
                         verdict=bool((m.get("result") or {}).get("moved")) and bool(m.get("ticket")))
            self._record_history(gid)
            # propagate the new HEAD baseline to pending gates of the same checkout + recompute cards
            for og, om in self.meta.items():
                if om["dir"] == target and (self.gates.get(og) or {}).get("status") == "pending":
                    om["baseline_head"] = head_now
                    om["details"] = self._details(om["kind"], target, om["from"], om["ticket"]) \
                        if om["sub"] == "merge" else om["details"]
                    om["checks"] = self._checks(om["kind"], target, om["from"], om["ticket"], om["details"]) \
                        if om["sub"] == "merge" else om["checks"]

    # ---------- verify ----------
    def verify(self, body: dict) -> dict:
        commit = str(body.get("merge_commit") or "")
        ticket = str(body.get("ticket") or "")
        verdict = str(body.get("verdict") or "")
        gate_verdict = body.get("gate_verdict")
        red = (verdict != "pass") or (gate_verdict is not None and str(gate_verdict).upper() != "PASS")
        rec = {"commit": commit, "ticket": ticket, "verdict": verdict,
               "gate_verdict": gate_verdict, "tests_passed": body.get("tests_passed"),
               "tests_total": body.get("tests_total"), "at": _now(), "red": red}
        self.state["last_verify"] = rec
        # attach to a history entry by commit prefix, else newest landed integration of the ticket
        attached = None
        for m in self.meta.values():
            r = (m.get("result") or {}).get("commit")
            if r and commit and (r.startswith(commit) or commit.startswith(r)):
                m.setdefault("history", {})["verify"] = rec
                attached = m["gid"]
                break
        if red:
            self.state["auto_paused"] = True
            self.state["paused_reason"] = f"verify red for {ticket or commit[:8]}: {verdict}" \
                + (f"/{gate_verdict}" if gate_verdict else "")
            self._emit(EventType.merge_auto_paused, {"reason": self.state["paused_reason"]})
            self._notice("auto_paused", f"auto-merge paused: {self.state['paused_reason']}")
        elif self.state.get("auto_paused"):
            self.state["auto_paused"] = False
            self.state["paused_reason"] = ""
            self._emit(EventType.merge_auto_resumed, {"ticket": ticket})
            self._notice("auto_resumed", "auto-merge resumed (verify green)")
        self._save_state()
        self._emit(EventType.merge_verify, rec)
        self._notice("verify", f"verify {'RED' if red else 'green'} for {ticket or commit[:8]}", loud=False)
        if attached:
            self._history_write()
        return {"ok": True, "red": red, "attached": attached, "auto_paused": self.state.get("auto_paused")}

    # ---------- active gates (pending + busy) with details ----------
    def active(self) -> list[dict]:
        out = []
        for g in self.gates.pending():
            m = self.meta.get(g["id"], {})
            out.append({**g, "kind": m.get("kind"), "ticket": m.get("ticket"),
                        "title": m.get("title"), "from": m.get("from"), "into": m.get("into"),
                        "details": m.get("details"), "checks": m.get("checks"),
                        "pass_at": m.get("pass_at"),
                        "approvals": [a.get("name") or "unnamed" for a in (m.get("approvals") or [])],
                        "busy": bool(self.locks.get(m.get("dir")) and self.locks.get(m.get("dir")) != g["id"])})
        return out

    def doc(self, gid: str) -> tuple[str, str] | None:
        m = self.meta.get(gid)
        if not m or not m["details"].get("design_doc"):
            return None
        rel = m["details"]["design_doc"]
        for base in (m["dir"], self.workdir.as_posix()):
            p = Path(base) / rel
            try:
                return rel, p.read_text(encoding="utf-8")
            except Exception:
                continue
        return None

    # ---------- history row ----------
    def _journal_merge(self, gid: str, status: str, commit) -> None:
        """v0.57: one journal entry per merge that an auditor can use on its own — what changed (diff hash, files),
        which agents and models built it, what was checked (every gate row), who approved it, at which autonomy level —
        signed with the install's key over exactly that record."""
        m = self.meta.get(gid) or {}
        try:
            from . import ext as _ext   # v0.62: signed and recorded by the governance plugin (nothing when it is absent)
            if not _ext.has("audit.merge", self.workdir):
                return
            d = m.get("details") or {}
            target, branch = m.get("dir") or "", m.get("from") or ""
            base = m.get("baseline_head") or "HEAD"
            rc, diff = _git(target, "diff", f"{base}...{branch}") if target and branch else (1, "")
            models, roles = set(), set()
            try:
                tid = m.get("task_id") or ""
                if tid and self.log is not None:
                    for e in self.log.events_for_task(tid, ["agent.turn", "agent.started"]):
                        dd = e.data or {}
                        if dd.get("model"):
                            models.add(str(dd["model"]))
                        if e.agent:
                            roles.add(str(e.agent))
            except Exception:
                pass
            lv = d.get("autonomy") or {}
            rec = {"ticket": m.get("ticket"), "gate": gid, "task_id": m.get("task_id", ""), "branch": branch,
                   "into": m.get("into"), "commit": commit, "status": status, "how": m.get("how"),
                   "error": ((m.get("result") or {}).get("error") or "")[:300],
                   "level": lv.get("level", "L3"), "tier": lv.get("tier", "default"),
                   "approvers": [a.get("name") or "unnamed" for a in (m.get("approvals") or [])] or
                                (["auto"] if m.get("how") == "auto" else ["unnamed"]),
                   "diff_sha256": hashlib.sha256((diff or "").encode("utf-8", "replace")).hexdigest() if rc == 0 else None,
                   "files": int(d.get("files_total", 0) or 0), "added": int(d.get("added", 0) or 0),
                   "deleted": int(d.get("deleted", 0) or 0),
                   "models": sorted(models), "roles": sorted(roles),
                   "checks": [{"id": c.get("id"), "ok": bool(c.get("ok")), "warn": bool(c.get("warn"))} for c in (m.get("checks") or [])]}
            _ext.call("audit.merge", self.workdir, rec, [a["name"] for a in (m.get("approvals") or []) if a.get("name")])
        except Exception as e:
            print(f"[journal] merge not recorded: {e}")

    def _record_history(self, gid: str) -> None:
        m = self.meta.get(gid)
        if not m:
            return
        g = self.gates.get(gid) or {}
        d = m["details"]
        row = {"id": f"h_{gid}_{self.epoch}", "gate": gid,
               "time": g.get("created", _now()), "decided": m.get("decided"),
               "finished": m.get("finished"), "ticket": m.get("ticket"), "title": m.get("title"),
               "kind": m.get("kind"), "from": m.get("from"), "into": m.get("into"),
               "source": m.get("source", "hook"), "task_id": m.get("task_id", ""),
               "dir": m.get("dir"), "command": m.get("command"), "how": m.get("how"),
               "message": g.get("message", ""), "result": m.get("result"),
               "stat": {"files": d.get("files_total", 0), "added": d.get("added", 0),
                        "deleted": d.get("deleted", 0), "commits": d.get("commits_total", 0)},
               "commits": d.get("commits", []), "files": d.get("files", []),
               "ledger_tail": d.get("ledger_tail", []), "checks": m.get("checks", []),
               "conflicts": d.get("conflicts", []), "design_doc": d.get("design_doc"),
               "verify": m.get("history", {}).get("verify")}
        m["history"] = row
        self._history_write()


    # ---------- security relaxation (§51) ----------
    def _security_required(self, target: str, from_ref: str, c: dict) -> tuple[bool, str]:
        """Is a security PASS required for this branch merge? With security_globs configured,
        waived when the branch diff matches no glob."""
        scan = False
        try:
            from .config_file import security_settings
            _ss = security_settings(self.workdir)
            globs, scan = _ss["security_globs"], bool(_ss.get("code_scan"))
        except Exception:
            globs = []
        if not globs:
            return True, ""
        try:
            from . import security as _sec
            into = c.get("integration_branch") or "HEAD"
            req, matched = _sec.required(Path(target), into, globs, from_ref or "HEAD")
            if req:
                return True, f"security required ({', '.join(matched[:4])})"
            if scan:   # v0.80.73 the same code scan the pipeline uses: the gate and the stages agree
                signs = _sec.code_signs(Path(target), into, from_ref or "HEAD")
                if signs:
                    return True, f"security required (code: {'; '.join(signs[:3])})"
            return False, "security skipped (no matching paths or risky code)"
        except Exception:
            return True, ""

    def security_required(self, branch: str) -> tuple[bool, str]:
        """The §51 decision kit_merge's pipeline check makes for `branch` (main checkout)."""
        target = _toplevel(self.workdir.as_posix()) or self.workdir.as_posix()
        return self._security_required(target, branch, self._cfg())

    # ---------- kit merge (§49) ----------
    def kit_merge(self, ticket: str, branch: str, title: str, task_id: str) -> dict:
        with self._mlock:
            return self._kit_merge(ticket, branch, title, task_id)

    def _kit_merge(self, ticket: str, branch: str, title: str, task_id: str) -> dict:
        """The KIT merges `branch` into the integration branch itself (merge_mode: kit), through
        the SAME gate registry as a hook gate (kind=integration, source=kit). Returns
        {status: merged|failed|pending|busy, ...}."""
        c = self._cfg()
        main_top = _toplevel(self.workdir.as_posix()) or self.workdir.as_posix()
        target = main_top
        into = integration_of(c, target) or _branch(target) or "HEAD"   # v0.74.2: never "whatever is checked out" when it can be told
        # busy? another merge already holds this checkout
        if target in self.locks and self.locks[target]:
            busy = self.meta.get(self.locks[target], {})
            self._emit(EventType.merge_busy, {"ticket": ticket, "behind": busy.get("ticket"), "dir": target})
            return {"status": "busy", "busy_with": {"ticket": busy.get("ticket")}}
        details = self._details("integration", target, branch, ticket)
        checks = self._checks("integration", target, branch, ticket, details)
        if details.get("conflicts"):
            # v0.80.14: a merge the dry run already shows conflicting is not put in front of you — approving it could
            # only fail, rejecting it parked the ticket. It goes back to its branch to be resolved (a handoff; the cap
            # stops a loop).
            error = conflict_error(into, details["conflicts"])
            self._emit(EventType.merge_kit, {"gate_id": "", "ticket": ticket, "branch": branch, "into": into, "commit": None,
                                             "status": "failed", "error": error, "how": "predicted", "task_id": task_id})
            self._notice("finished", f"{ticket}: conflicts with {into} — sent back to its branch to resolve", loud=False,
                         ticket=ticket, task_id=task_id)
            return {"status": "failed", "error": error, "predicted": True, "checks": checks, "task_id": task_id}
        cmd = f"git merge --no-ff {branch}   # kit merge {ticket}"
        g = self.gates.create(cmd, self.workdir.as_posix(), f"kit:{task_id}",
                              kind="integration", ticket=ticket, title=title, dir=target,
                              source="kit", kit=True, task_id=task_id,
                              **{"from": branch, "into": into})
        gid = g["id"]
        self.meta[gid] = {"gid": gid, "kind": "integration", "ticket": ticket, "title": title,
                          "dir": target, "from": branch, "into": into, "sub": "merge",
                          "args": [], "started": time.time(),
                          "pass_at": time.time() + c["manual_pass_seconds"], "details": details,
                          "checks": checks, "baseline_head": None, "how": None,
                          "command": cmd, "proto": 2, "source": "kit", "kit": True, "task_id": task_id,
                          "sha": _rev(target, branch)}   # v0.80.3: what the checks looked at — that, and only that, is merged
        auto_ok, reasons = self._auto_eligible("integration", checks)
        if auto_ok and c["auto_merge"]:
            self._approve(gid, how="auto", message="kit auto-merge: all checks passed")
            self._emit(EventType.merge_auto_approved, {"gate": gid, "ticket": ticket, "kind": "integration"})
            res = self._run_kit_merge(gid)
            return {"status": res["status"], "gate": gid, "commit": res.get("commit"),
                    "error": res.get("error"), "how": "auto", "checks": checks, "task_id": task_id}
        # pending — the dashboard card / buttons drive it; manual_pass_seconds auto-pass applies
        self.meta[gid]["recheck_at"] = time.time() + 60
        self._kit_save()
        self._notice("waiting", f"kit merge gate waiting: {ticket}", ticket=ticket)
        if c["auto_merge"]:
            self._emit(EventType.merge_fallback, {"gate": gid, "ticket": ticket, "reasons": reasons})
        return {"status": "pending", "gate": gid, "checks": checks, "task_id": task_id}

    def _run_kit_merge(self, gid: str) -> dict:
        """Execute the merge in the main checkout and release the lock (§49). v0.80.18: shown on the fleet meanwhile."""
        from . import kitwork as _kw
        m = self.meta.get(gid) or {}
        _kw.begin("merge-" + gid, m.get("ticket", ""), "merging", str(self.workdir))
        try:
            return self._run_kit_merge_inner(gid)
        finally:
            _kw.end("merge-" + gid)

    def _run_kit_merge_inner(self, gid: str) -> dict:
        m = self.meta.get(gid)
        if not m:
            return {"status": "failed", "error": "gate gone"}
        target, branch, into = m["dir"], m["from"], m["into"]
        ticket, title, task_id = m.get("ticket", ""), m.get("title", ""), m.get("task_id", "")
        msg = f"Merge branch '{branch}' into {into} — {ticket}: {title}".rstrip(" :—")
        tip = _rev(target, branch)
        if m.get("sha") and tip and tip != m["sha"]:
            # v0.80.3 merge exactly what was checked: the branch moved after its checks (and maybe after your approval).
            # Nothing is merged; the gate goes back to waiting with fresh checks on the new commit.
            old = m["sha"]
            m["sha"] = tip
            m["details"] = self._details("integration", target, branch, ticket)
            m["checks"] = self._checks("integration", target, branch, ticket, m["details"])
            g = self.gates.get(gid)
            if g:
                g["status"] = "pending"
            if self.locks.get(target) == gid:
                self.locks.pop(target, None)
            m.update(how=None, decided=None, approvals=[], pass_at=time.time() + self._cfg()["manual_pass_seconds"], recheck_at=time.time() + 60)
            self._kit_save()
            self._notice("waiting", f"{ticket or gid}: its branch moved after the checks ({old[:8]} → {tip[:8]}) — checked again, "
                                    "nothing merged; approve it again", ticket=ticket)
            self._emit(EventType.merge_fallback, {"gate": gid, "ticket": ticket, "reasons": [f"branch moved after its checks ({old[:8]} → {tip[:8]})"]})
            return {"status": "pending", "gate": gid, "moved": True, "error": f"the branch moved after its checks ({old[:8]} → {tip[:8]}) — checked again; approve again"}
        on = _branch(target) or ""
        if into not in ("", "HEAD") and on != into:   # v0.74.2: checked again right before merging — the checkout may have moved
            error = (f"the main checkout is on {on or 'a detached HEAD'}, not {into} — nothing was merged. "
                     f"Switch it back (git switch {into}) or set merge.integration_branch")
            m["result"] = {"commit": None, "moved": False, "how": "kit", "text": "kit merge refused", "error": error, "failure": "checkout"}
            self.locks.pop(target, None)
            m["finished"] = _now()
            self._emit(EventType.merge_completed, {"gate": gid, "ticket": ticket, "result": m["result"]})
            self._journal_merge(gid, "failed", None)
            self._emit(EventType.merge_kit, {"gate_id": gid, "ticket": ticket, "branch": branch, "into": into, "commit": None,
                                             "status": "failed", "error": error, "how": m.get("how"), "task_id": task_id})
            self._notice("finished", f"kit merge refused for {ticket}: checkout on {on or 'detached HEAD'}", loud=True,
                         ticket=ticket, task_id=task_id, verdict=False)
            self._record_history(gid)
            self._kit_save()
            if self._on_kit_merge:
                try:
                    self._on_kit_merge(ticket, "failed", None, error, task_id)
                except Exception as e:
                    print(f"[merges] on_kit_merge callback failed: {e}")
            return {"status": "failed", "commit": None, "error": error, "gate": gid}
        aside = self._aside_kit_files(target, branch, gid)
        rc, out, err = self._git_merge(target, branch, msg, bool(aside))
        if rc == 0 and aside:
            kept = self._union_kit_files(target, aside)
            if _git(target, "rev-parse", "-q", "--verify", "MERGE_HEAD")[0] == 0:
                rc, out2, err2 = _git_full(target, "commit", "-m", msg, timeout=120)
                out, err = out + out2, err + err2
            if rc == 0 and kept:
                m["kit_files"] = kept
                self.log.append(Event(task_id=task_id or "gate", agent="kit", type=EventType.agent_thought,
                                      data={"text": f"kit merge {ticket}: the branch committed " + ", ".join(kept)
                                                    + " too; the kit's lines were kept in the merge", "kind": "merge"}))
        if rc == 0 and _git(target, "merge-base", "--is-ancestor", branch, "HEAD")[0] != 0:
            # v0.75.1: git said 0 but the branch isn't in the target — never report that as merged
            rc, err = 1, (err + "\n" if err else "") + f"the merge reported success but {branch} is not in {into} — nothing was merged"
        if rc == 0:
            head = _head(target)
            m["result"] = {"commit": head[:12] if head else None, "short": head[:12] if head else None,
                           "moved": True, "how": "kit", "text": msg}
            status, error, commit = "merged", "", (head[:12] if head else None)
        else:
            error = _merge_error(out, err)
            _git(target, "merge", "--abort")
            self._restore_kit_files(target, aside)
            m["result"] = {"commit": None, "moved": False, "how": "kit",
                           "text": "kit merge failed", "error": error, "failure": merge_failure_kind(error)}
            status, commit = "failed", None
            print(f"[merges] kit merge of {branch} into {into} failed: {error.splitlines()[0]}")
        self.locks.pop(target, None)
        m["finished"] = _now()
        self._emit(EventType.merge_completed, {"gate": gid, "ticket": ticket, "result": m["result"]})
        self._journal_merge(gid, status, commit)
        self._emit(EventType.merge_kit, {"gate_id": gid, "ticket": ticket, "branch": branch,
                                         "into": into, "commit": commit, "status": status,
                                         "error": error, "how": m.get("how"), "task_id": task_id})
        # v0.23 (Q18): a landed merge carries a one-click 👍/👎 for the run that built it
        self._notice("finished", f"kit merge {status} for {ticket}", loud=(status != "merged"),
                     ticket=ticket, task_id=task_id, verdict=(status == "merged"))
        self._record_history(gid)
        self._kit_save()
        if self._on_kit_merge:
            try:
                self._on_kit_merge(ticket, status, commit, error, task_id)
            except Exception as e:
                print(f"[merges] on_kit_merge callback failed: {e}")
        return {"status": status, "commit": commit, "error": error, "gate": gid}

    def _git_merge(self, target: str, branch: str, msg: str, no_commit: bool) -> tuple[int, str, str]:
        """`git merge --no-ff`; retried (2, 3, 5 s) while another git process holds index.lock (a 0.3 s failure seen live)."""
        args = ["merge", "--no-ff", branch, "-m", msg] + (["--no-commit"] if no_commit else [])
        before = self._branch_paths_state(target, branch)
        rc, out, err = _git_full(target, *args, timeout=120)
        first = err
        for wait in (2, 3, 5):                    # v0.72.7: up to 3 retries over ~10 s (newer git sometimes needs more than one)
            if rc == 0 or not _LOCK_RE.search(err + out):
                break
            time.sleep(wait)
            gd = _git(target, "rev-parse", "--absolute-git-dir")[1].strip()
            if gd and (Path(gd) / "MERGE_HEAD").exists() and not (Path(gd) / "index.lock").exists():
                _git(target, "merge", "--abort")  # some git versions start the merge (MERGE_HEAD) before the index write fails
            self._undo_partial_merge(target, branch, before)   # v0.72.5: newer git writes files before the index fails
            rc, out, err = _git_full(target, *args, timeout=120)
        if rc != 0 and first.strip() and first.strip() not in err:
            err = first.rstrip() + "\n" + err
        if rc != 0 and _LOCK_RE.search(err + out) and "index.lock" not in err:
            err += "\n(.git/index.lock is held — another git process is using this checkout)"
        return rc, out, err

    @staticmethod
    def _branch_paths_state(target: str, branch: str) -> dict:
        """{path: exists} for every path the branch adds or changes, and the checkout's dirty paths among them."""
        rc, out = _git(target, "-c", "core.quotepath=off", "diff", "--name-only", "--no-renames", f"HEAD...{branch}", timeout=30)
        paths = [x for x in out.splitlines() if x.strip()] if rc == 0 else []
        rc2, st = _git(target, "-c", "core.quotepath=off", "status", "--porcelain", "--untracked-files=all", "--", *paths[:400],
                       timeout=30) if paths else (0, "")
        dirty = {ln[3:].strip() for ln in st.splitlines()} if rc2 == 0 else set()
        return {"exists": {p: (Path(target) / p).exists() for p in paths[:400]}, "dirty": dirty}

    @staticmethod
    def _undo_partial_merge(target: str, branch: str, before: dict) -> list[str]:
        """A merge that failed on the index lock may already have written the branch's files into the checkout (git
        2.5x) with no MERGE_HEAD to abort. Put back only the paths that were clean before it: new files it wrote go,
        tracked files it changed return to HEAD. Paths that were dirty before are never touched."""
        done = []
        for pth, existed in (before or {}).get("exists", {}).items():
            if pth in before.get("dirty", set()):
                continue
            f = Path(target) / pth
            rc, st = _git(target, "-c", "core.quotepath=off", "status", "--porcelain", "--untracked-files=all", "--", pth, timeout=30)
            line = st.strip()
            if not line:
                continue
            if line.startswith("??") and not existed:
                try:
                    f.unlink()
                    done.append(pth)
                except OSError:
                    pass
            elif not line.startswith("??"):
                if _git(target, "checkout", "HEAD", "--", pth, timeout=30)[0] == 0:
                    done.append(pth)
        if done:
            print(f"[merges] undid a partial merge of {branch} before the retry: {', '.join(done[:8])}")
        return done

    def _kit_file_globs(self) -> list[str]:
        """Files the kit and the agents write straight into the main checkout during a run: the run ledger and the
        epic follow-ups (slices.progress_log / slices.followups / git.ledger_path, as globs)."""
        tpls = [".brain/runs/{ticket}.md", self._cfg().get("ledger_path") or "",
                ".brain/reports/*",   # v0.70.2: stage reports a run wrote in the main checkout AND committed on its branch
                ".brain/wiki/index.md", ".brain/wiki/system/*"]   # v0.71.1: the librarian's lines / pages — never "dirty"
        try:
            from .config_file import slices_settings
            s = slices_settings(self.workdir)
            tpls += [s.get("progress_log") or "", s.get("followups") or ""]
        except Exception:
            pass
        return list(dict.fromkeys(re.sub(r"\{[a-z_]+\}", "*", t) for t in tpls if t))

    def _aside_kit_files(self, target: str, branch: str, gid: str) -> list[tuple[str, Path]]:
        """v0.55: a ticket branch that commits its own run ledger / follow-ups collided with the copy the kit keeps in
        the main checkout (untracked, or tracked with local lines): `git merge` refused, and every handoff re-ran the
        same refused merge (seen live on three tickets in a row). Those copies are the kit's own, so they move aside for
        the merge and their lines are put back into the merged file (`_union_kit_files`), or restored as they were
        when the merge fails (`_restore_kit_files`). Returns [(path, saved copy)]."""
        rc, out = _git(target, "-c", "core.quotepath=off", "diff", "--name-only", "--no-renames",
                       "--diff-filter=AM", f"HEAD...{branch}", timeout=30)
        if rc != 0:
            return []
        globs = self._kit_file_globs()
        rc, st = _git(target, "-c", "core.quotepath=off", "status", "--porcelain", "--untracked-files=all",
                      "--", *[g.split("*", 1)[0] or "." for g in globs], timeout=30)
        in_the_way = {ln[3:].strip() for ln in st.splitlines() if ln[:2] == "??" or ln[1:2] == "M"} if rc == 0 else set()
        moved: list[tuple[str, Path]] = []
        for rel in (x.strip() for x in out.splitlines()):
            if not rel or rel not in in_the_way or not any(fnmatch.fnmatch(rel, g) for g in globs):
                continue
            src = Path(target) / rel
            dst = Path(target) / ".agentickit" / "merge-aside" / gid / rel
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(src.read_bytes())
                if _git(target, "ls-files", "--error-unmatch", "--", rel)[0] == 0:
                    _git(target, "checkout", "HEAD", "--", rel)      # tracked with local lines: back to HEAD
                else:
                    src.unlink()
                moved.append((rel, dst))
            except OSError as e:
                print(f"[merges] could not move {rel} aside for the merge: {e}")
        return moved

    def _union_kit_files(self, target: str, moved: list[tuple[str, Path]]) -> list[str]:
        """After the merge (before its commit): the branch's copy is in the checkout; append the kit copy's lines it
        lacks and stage it. Both files are append-only logs, so a line union keeps every verdict the merge gate and
        the next run read; keeping only the newer file would drop the other side's lines."""
        kept = []
        for rel, saved in moved:
            dst = Path(target) / rel
            if fnmatch.fnmatch(rel, ".brain/reports/*"):   # a report is a document, not a log: the branch's copy wins
                try:
                    if dst.exists():
                        saved.unlink()
                    else:
                        os.replace(saved, dst)
                    kept.append(rel)
                except OSError as e:
                    print(f"[merges] kit copy of {rel} left at {saved}: {e}")
                continue
            try:
                mine = saved.read_text(encoding="utf-8", errors="replace").splitlines()
                theirs = dst.read_text(encoding="utf-8", errors="replace") if dst.exists() else ""
                have = set(theirs.splitlines())
                extra = [ln for ln in mine if ln.strip() and ln not in have]
                if extra:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with open(dst, "a", encoding="utf-8", newline="") as fh:
                        fh.write(("\n" if theirs and not theirs.endswith("\n") else "") + "\n".join(extra) + "\n")
                    _git(target, "add", "--", rel)
                saved.unlink()
                kept.append(rel)
            except OSError as e:
                print(f"[merges] kit copy of {rel} left at {saved}: {e}")
        self._drop_aside_dir(moved)
        return kept

    def _restore_kit_files(self, target: str, moved: list[tuple[str, Path]]) -> None:
        """The merge failed and was aborted: the kit's copies go back exactly as they were."""
        for rel, saved in moved:
            try:
                dst = Path(target) / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(saved, dst)
            except OSError as e:
                print(f"[merges] kit copy of {rel} left at {saved}: {e}")
        self._drop_aside_dir(moved)

    @staticmethod
    def _drop_aside_dir(moved: list[tuple[str, Path]]) -> None:
        if not moved:
            return
        root = moved[0][1]
        while root.name and root.parent.name != "merge-aside":
            root = root.parent
        try:
            dirs = sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)) + [root]
        except OSError:
            return
        for d in dirs:
            try:
                d.rmdir()                                    # only empties: a copy that could not be put back stays
            except OSError:
                pass

    _on_kit_merge = None

    def set_on_kit_merge(self, fn) -> None:
        """Daemon wires native.kit_merge_landed here."""
        self._on_kit_merge = fn

    def on_kit_merge(self, ticket: str, status: str, commit, error, task_id: str) -> None:
        if self._on_kit_merge:
            self._on_kit_merge(ticket, status, commit, error, task_id)


class ReviewHold(Exception):
    """v0.36: approve refused while the owner's review comments are open (HTTP 423)."""
    pass


class AutonomyHold(Exception):
    """v0.57: L0 tier (never merged by the kit) or an L1 merge approved twice by the same person (HTTP 423)."""
    pass


class _Busy(Exception):
    """Raised by decide() when another merge holds the checkout lock (maps to HTTP 409)."""
    pass
