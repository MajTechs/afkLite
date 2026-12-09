"""v0.25 optional PR / CI watcher: land a finished ticket through a GitHub pull request instead of a local merge.

Off by default (`pr.enabled: false`). When on, a ticket whose kit checks and stages are green is:
  pushed -> PR opened (or the existing one reused) -> watched every `poll_seconds` with `gh pr view` ->
    green (checks pass, mergeable, no changes requested)  -> `gh pr merge` -> board done
    CI failed / changes requested                         -> the ticket goes back (handoff) with the
                                                             failures in its brief; the next run pushes to
                                                             the same branch, the same PR picks it up
    the same failure `fail_cap` times (default 3)         -> NEEDS YOU, the watcher stops
    merged by a person                                    -> board done
    closed without merging                                -> handoff
Per ticket, a detail line overrides the project setting: `merge: pr` or `merge: quick` (local kit merge,
for when CI is too slow and you want it in now).

Needs the GitHub CLI (`gh`, logged in) and an `origin` remote. No other dependency.
State: `.agentickit/prs.json`.
"""
from __future__ import annotations

import json
import re
import time
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
from pathlib import Path

STATE = ".agentickit/prs.json"
DEFAULTS = {"enabled": False, "base": "", "poll_seconds": 45, "merge_method": "merge",
            "delete_branch": True, "fail_cap": 3, "draft": False, "require_review": False}
_FAIL = {"FAILURE", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
_OK = {"SUCCESS", "SKIPPED", "NEUTRAL"}
_lock = threading.RLock()
_MERGE_LINE = re.compile(r"^\s*(?:[-*•]\s*)?merge\s*:\s*(pr|quick|kit)\b", re.I | re.M)   # v0.80.3: `merge: kit` = the local kit merge
CI_GRACE_S = 180   # v0.80.3: a PR with no check reported yet is not green — CI usually registers within a minute or two

# tests replace this with a fake: run_gh(workdir, args) -> (rc, stdout, stderr)
run_gh = None


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(workdir).get("pr") or {}
    except Exception:
        c = {}
    out = {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}
    out["poll_seconds"] = max(15, int(out["poll_seconds"] or 45))
    out["fail_cap"] = max(1, int(out["fail_cap"] or 3))
    if out["merge_method"] not in ("merge", "squash", "rebase"):
        out["merge_method"] = "merge"
    return out


def ticket_mode(ticket_text: str) -> str:
    """'pr' | 'quick' | '' from a `merge:` detail line in the ticket."""
    m = _MERGE_LINE.search(ticket_text or "")
    return m.group(1).lower() if m else ""


def use_pr(workdir: Path, ticket_text: str = "") -> bool:
    mode = ticket_mode(ticket_text)
    if mode in ("quick", "kit"):
        return False
    return mode == "pr" or bool(settings(workdir)["enabled"])


def _gh_cmd() -> list[str]:
    """`AGENTICKIT_GH` (a command line, e.g. a wrapper for GitHub Enterprise) or `gh` on PATH."""
    import os
    import shlex
    over = os.environ.get("AGENTICKIT_GH", "").strip()
    if over:
        return shlex.split(over, posix=(os.name != "nt"))
    exe = shutil.which("gh")
    return [exe] if exe else []


def available() -> str:
    """'' when gh can be used, else why not."""
    if run_gh is not None:
        return ""
    return "" if _gh_cmd() else "the GitHub CLI (gh) is not installed or not on PATH"


def _gh(workdir: Path, args: list[str], timeout: int = 120) -> tuple[int, str, str]:
    if run_gh is not None:
        return run_gh(Path(workdir), list(args))
    base = _gh_cmd()
    if not base:
        return 127, "", "gh not found"
    try:
        p = subprocess.run([*base, *args], cwd=str(workdir), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _git(cwd: Path, *args: str, timeout: int = 180) -> tuple[int, str]:
    try:
        p = _bounded(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


# ---------- state ----------
def load(workdir: Path) -> dict:
    try:
        d = json.loads((Path(workdir) / STATE).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(workdir: Path, d: dict) -> None:
    p = Path(workdir) / STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1), encoding="utf-8")


def watching(workdir: Path) -> list[dict]:
    return [{"ticket": t, **e} for t, e in load(workdir).items() if e.get("status") == "open"]


def update(workdir: Path, ticket: str, **kw) -> dict:
    with _lock:
        d = load(workdir)
        e = d.setdefault(ticket, {})
        e.update(kw)
        _save(workdir, d)
        return dict(e)


# ---------- open ----------
def open_pr(workdir: Path, ticket: str, branch: str, title: str, body: str, base: str,
            cwd: Path | None = None, task_id: str = "") -> dict:
    """Push the branch and open (or reuse) its PR. {ok, number, url, reused} or {ok: False, error}."""
    why = available()
    if why:
        return {"ok": False, "error": why}
    if not branch:
        return {"ok": False, "error": "the run reported no branch to open a PR from"}
    cfg = settings(workdir)
    base = cfg["base"] or base or ""
    if base in ("HEAD", ""):              # no integration branch set: the main checkout's branch
        rc, cur = _git(Path(workdir), "rev-parse", "--abbrev-ref", "HEAD")
        base = cur.strip() if rc == 0 and cur.strip() not in ("", "HEAD") else ""
    rc, out = _git(Path(cwd or workdir), "push", "-u", "origin", branch)
    if rc != 0:
        return {"ok": False, "error": f"git push failed: {out[-400:]}"}
    rc, out, err = _gh(workdir, ["pr", "view", branch, "--json", "number,url,state"])
    reused = False
    num, url = 0, ""
    if rc == 0:
        try:
            j = json.loads(out or "{}")
            if j.get("state") == "OPEN":
                num, url, reused = int(j.get("number") or 0), str(j.get("url") or ""), True
        except ValueError:
            pass
    if not num:
        bp = Path(workdir) / ".agentickit" / f"pr-body-{ticket}.md"
        bp.parent.mkdir(parents=True, exist_ok=True)
        bp.write_text(body or title, encoding="utf-8")
        args = ["pr", "create", "--head", branch, "--title", title or ticket, "--body-file", str(bp)]
        if base:
            args += ["--base", base]
        if cfg["draft"]:
            args.append("--draft")
        rc, out, err = _gh(workdir, args)
        try:
            bp.unlink()
        except OSError:
            pass
        if rc != 0:
            return {"ok": False, "error": f"gh pr create failed: {(err or out)[-400:]}"}
        url = (out or "").strip().splitlines()[-1] if (out or "").strip() else ""
        m = re.search(r"/pull/(\d+)", url)
        num = int(m.group(1)) if m else 0
        if not num:
            return {"ok": False, "error": f"gh pr create gave no PR url: {(out or err)[-200:]}"}
    prev = load(workdir).get(ticket) or {}
    update(workdir, ticket, number=num, url=url, branch=branch, base=base, task_id=task_id, status="open",
           fails=prev.get("fails") if prev.get("number") == num else {}, last="",
           opened=prev.get("opened") if prev.get("number") == num and prev.get("opened") else time.time())
    return {"ok": True, "number": num, "url": url, "reused": reused}


# ---------- poll ----------
def classify(view: dict, require_review: bool = False) -> dict:
    """{state: merged|closed|failed|changes|green|waiting, failing: [...], sig, detail} from `gh pr view --json`."""
    st = str(view.get("state") or "").upper()
    if st == "MERGED":
        return {"state": "merged", "commit": ((view.get("mergeCommit") or {}).get("oid") or "")[:12]}
    if st == "CLOSED":
        return {"state": "closed", "detail": "PR closed without merging"}
    failing, waiting = [], []
    for c in view.get("statusCheckRollup") or []:
        name = c.get("name") or c.get("context") or "check"
        concl = str(c.get("conclusion") or c.get("state") or "").upper()
        status = str(c.get("status") or "").upper()
        if concl in _FAIL:
            failing.append({"name": name, "conclusion": concl, "url": c.get("detailsUrl") or c.get("targetUrl") or ""})
        elif concl in _OK:
            continue
        elif status in ("COMPLETED",) and not concl:
            continue
        else:
            waiting.append(name)
    if failing:
        names = sorted(f["name"] for f in failing)
        return {"state": "failed", "failing": failing, "sig": "ci:" + ",".join(names),
                "detail": "CI failed: " + ", ".join(f"{f['name']} ({f['conclusion'].lower()})" for f in failing)}
    rd = str(view.get("reviewDecision") or "").upper()
    if rd == "CHANGES_REQUESTED":
        return {"state": "changes", "sig": "review:changes", "detail": "a reviewer requested changes on the PR"}
    if waiting:
        return {"state": "waiting", "detail": "checks running: " + ", ".join(waiting[:5])}
    mg = str(view.get("mergeable") or "").upper()
    if mg == "CONFLICTING":
        return {"state": "failed", "failing": [], "sig": "conflict",
                "detail": f"the PR conflicts with {view.get('baseRefName') or 'the base branch'}; rebase or merge it in"}
    if mg not in ("MERGEABLE",):
        return {"state": "waiting", "detail": f"mergeable: {mg.lower() or 'unknown'}"}
    if require_review and rd != "APPROVED":
        return {"state": "waiting", "detail": "waiting for an approving review"}
    return {"state": "green", "checks": len(view.get("statusCheckRollup") or [])}


def poll(workdir: Path, number: int) -> dict:
    rc, out, err = _gh(workdir, ["pr", "view", str(number), "--json",
                                 "state,mergeable,statusCheckRollup,reviewDecision,mergeCommit,baseRefName,url"])
    if rc != 0:
        return {"state": "error", "detail": (err or out)[-300:]}
    try:
        view = json.loads(out or "{}")
    except ValueError:
        return {"state": "error", "detail": "gh pr view returned no JSON"}
    return classify(view, bool(settings(workdir)["require_review"]))


def merge(workdir: Path, number: int) -> dict:
    cfg = settings(workdir)
    args = ["pr", "merge", str(number), f"--{cfg['merge_method']}"]
    if cfg["delete_branch"]:
        args.append("--delete-branch")
    rc, out, err = _gh(workdir, args)
    if rc != 0:
        return {"ok": False, "error": (err or out)[-400:]}
    r = poll(workdir, number)
    return {"ok": True, "commit": r.get("commit", "")}


def note_fail(workdir: Path, ticket: str, sig: str) -> int:
    """Count a failure signature for this PR; returns how many times it has now been seen."""
    with _lock:
        d = load(workdir)
        e = d.setdefault(ticket, {})
        f = e.setdefault("fails", {})
        f[sig] = int(f.get(sig) or 0) + 1
        _save(workdir, d)
        return f[sig]


def failure_brief(r: dict, entry: dict) -> str:
    lines = [f"## PR #{entry.get('number')} needs work ({entry.get('url', '')})", "", r.get("detail", "")]
    for f in r.get("failing") or []:
        lines.append(f"- {f['name']}: {f['conclusion'].lower()} {f.get('url', '')}".rstrip())
    lines += ["", f"Fix it on branch `{entry.get('branch')}` and push; the same PR picks up the new commits.",
              "Read the failing logs with `gh run view --log-failed` (or the links above) before changing code."]
    return "\n".join(lines) + "\n"


def sync_local_base(workdir: Path, base: str) -> str:
    """After a remote merge: fast-forward the local base branch when it is checked out and clean."""
    if not base:
        return "skipped"
    rc, out = _git(Path(workdir), "fetch", "origin", base)
    if rc != 0:
        return "fetch-failed"
    rc, cur = _git(Path(workdir), "rev-parse", "--abbrev-ref", "HEAD")
    if rc != 0 or cur.strip() != base:
        return "not-checked-out"
    rc, out = _git(Path(workdir), "merge", "--ff-only", f"origin/{base}")
    return "ok" if rc == 0 else "not-ff"


def step(workdir: Path, entry: dict, may_merge=None) -> dict:
    """One watcher step for one open PR. Returns an action for the daemon:
      {"do": "wait"} | {"do": "landed", commit} | {"do": "rework", reason, brief} |
      {"do": "needs_you", reason, brief} | {"do": "closed", reason}"""
    ticket = entry["ticket"]
    r = poll(workdir, int(entry.get("number") or 0))
    s = r["state"]
    if s in ("waiting", "error"):
        if r.get("detail") != entry.get("last"):
            update(workdir, ticket, last=r.get("detail", ""))
        return {"do": "wait", "detail": r.get("detail", "")}
    if s == "merged":
        update(workdir, ticket, status="merged")
        return {"do": "landed", "commit": r.get("commit", ""), "by": "someone on GitHub"}
    if s == "closed":
        update(workdir, ticket, status="closed")
        return {"do": "closed", "reason": r["detail"]}
    if s == "green":
        # v0.80.3: "no check has reported yet" used to read as green — a PR opened seconds ago merged before CI started
        if not r.get("checks") and time.time() - float(entry.get("opened") or 0) < CI_GRACE_S:
            d = "no CI check has reported yet — waiting a little for CI to register"
            if d != entry.get("last"):
                update(workdir, ticket, last=d)
            return {"do": "wait", "detail": d}
        if may_merge is not None:   # the kit's own gate (policy paths, autonomy tier, pipeline PASS lines, open review comments)
            try:
                ok, why = may_merge(ticket, entry.get("branch") or "")
            except Exception as e:
                ok, why = False, f"the merge gate could not be checked ({type(e).__name__}: {e})"
            if not ok:
                d = f"CI is green; the kit's gate holds the merge: {why}"
                first = d != entry.get("last")
                if first:
                    update(workdir, ticket, last=d)
                return {"do": "wait", "detail": d, "held": True, "first": first}
        m = merge(workdir, int(entry["number"]))
        if not m["ok"]:
            update(workdir, ticket, last=f"merge failed: {m['error']}")
            return {"do": "wait", "detail": f"merge failed: {m['error']}"}
        update(workdir, ticket, status="merged")
        return {"do": "landed", "commit": m.get("commit", ""), "by": "kit"}
    # failed / changes
    n = note_fail(workdir, ticket, r["sig"])
    brief = failure_brief(r, entry)
    cap = settings(workdir)["fail_cap"]
    if n >= cap:
        update(workdir, ticket, status="needs_you")
        return {"do": "needs_you", "reason": f"PR #{entry['number']}: the same failure {n} times — {r['detail']}",
                "brief": brief}
    update(workdir, ticket, status="rework")
    return {"do": "rework", "reason": f"PR #{entry['number']}: {r['detail']}", "brief": brief}
