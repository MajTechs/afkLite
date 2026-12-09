"""RESULT block parser + validation (UPGRADES §44; robust commit resolution §54).

The manager's LAST assistant message ends with a RESULT block:

    RESULT: COMPLETE | HANDOFF | BLOCKED
    TICKET: WEB-130.2
    BRANCH: web-130.2
    COMMIT: 4563f8d
    SUMMARY: <one or more lines>
    NEXT: <for HANDOFF — what the next run should do>
    NEEDS HUMAN: <question>        (repeatable)

parse() tolerates ``` fences, **bold**, and `- `/`* ` bullets; the LAST block in the
message wins; prose that merely mentions "the RESULT: block format" is ignored (a block
must carry at least an outcome keyword on the RESULT line).
"""
from __future__ import annotations

import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
from pathlib import Path

OUTCOMES = ("COMPLETE", "HANDOFF", "BLOCKED")
_FIELD_RE = re.compile(r"^\s*(?:[-*]\s*)?\*{0,2}([A-Z][A-Z _]+?)\*{0,2}\s*:\s*(.*)$")
_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}


def _clean(line: str) -> str:
    return line.replace("```", "").replace("**", "").rstrip()


def parse(text: str) -> dict | None:
    """Return the LAST RESULT block as a dict, or None. Keys: outcome, ticket, branch,
    commit, summary, next, needs_human[] (and raw)."""
    if not text:
        return None
    lines = text.splitlines()
    # find every line that starts a block: "RESULT: <OUTCOME>"
    starts = []
    for i, ln in enumerate(lines):
        m = _FIELD_RE.match(_clean(ln))
        if m and m.group(1).strip() == "RESULT":
            val = re.sub(r"[^A-Z]+", " ", m.group(2).strip().upper()).strip()
            # tolerate "COMPLETE — all done"; the first word must be an outcome keyword
            tok = val.split()[0] if val else ""
            if tok in OUTCOMES:
                starts.append((i, tok))
    if not starts:
        return None
    start_i, outcome = starts[-1]
    block = {"outcome": outcome, "ticket": "", "branch": "", "commit": "",
             "summary": "", "next": "", "needs_human": [], "raw": ""}
    summary_parts: list[str] = []
    raw_lines = [lines[start_i]]
    key = None
    for ln in lines[start_i + 1:]:
        c = _clean(ln)
        m = _FIELD_RE.match(c)
        field = m.group(1).strip() if m else None
        if field == "RESULT":
            break  # a second block below (shouldn't happen — last wins already)
        raw_lines.append(ln)
        if field == "TICKET":
            block["ticket"] = m.group(2).strip(); key = "ticket"
        elif field == "BRANCH":
            block["branch"] = m.group(2).strip(); key = "branch"
        elif field == "COMMIT":
            block["commit"] = m.group(2).strip().split()[0] if m.group(2).strip() else ""; key = "commit"
        elif field == "NEXT":
            block["next"] = m.group(2).strip(); key = "next"
        elif field == "SUMMARY":
            summary_parts.append(m.group(2).strip()); key = "summary"
        elif field in ("NEEDS HUMAN", "NEEDS_HUMAN"):
            q = m.group(2).strip()
            if q:
                block["needs_human"].append(q)
            key = None
        elif field:
            key = None  # an unknown FIELD: line ends the current multi-line value
        else:
            # continuation line (no FIELD: prefix)
            s = c.strip()
            if key == "summary" and s:
                summary_parts.append(s)
            elif key == "next" and s:
                block["next"] = (block["next"] + " " + s).strip()
    block["summary"] = "\n".join(p for p in summary_parts if p).strip()
    block["raw"] = "\n".join(raw_lines).strip()
    return block


def _git(args: list[str], cwd: Path, attempts: int = 1) -> subprocess.CompletedProcess | None:
    """Run a git command; retry with back-off (§54: a busy/loaded repo can fail a
    rev-parse transiently). Returns None on an exception after the last attempt."""
    import os
    env = {**os.environ, **_GIT_ENV}
    last = None
    for n in range(max(1, attempts)):
        try:
            last = _bounded(["git", "-C", str(cwd)] + args, capture_output=True,
                                  text=True, timeout=15, env=env)
            if last.returncode == 0:
                return last
        except Exception:
            last = None
        if n + 1 < attempts:
            time.sleep(0.4 * (n + 1))
    return last


def resolve_commit(workdir: Path, commit: str, worktree: Path | None = None) -> dict:
    """Look the sha up in the worktree, then the main checkout (shared objects), with
    retries. {ok, full, error}: ok True = found, False = genuinely unknown, None = git
    error (fail open — neither the done-gate nor validate() treats None as a failure)."""
    commit = (commit or "").strip()
    if not commit:
        return {"ok": False, "full": "", "error": "no COMMIT given"}
    for root in [p for p in (worktree, workdir) if p]:
        r = _git(["rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"], root, attempts=3)
        if r is None:
            return {"ok": None, "full": "", "error": f"git error while checking COMMIT {commit}"}
        if r.returncode == 0 and r.stdout.strip():
            return {"ok": True, "full": r.stdout.strip(), "error": ""}
        # returncode != 0 with --quiet means "not found" in THIS root; try the next
    return {"ok": False, "full": "", "error": f"COMMIT {commit} does not exist in the worktree"}


def _branch_head(root: Path, branch: str) -> dict:
    r = _git(["rev-parse", "--verify", "--quiet", f"{branch}^{{commit}}"], root, attempts=3)
    if r is None:
        return {"ok": None}
    if r.returncode == 0 and r.stdout.strip():
        return {"ok": True, "full": r.stdout.strip()}
    return {"ok": False}


def commit_checks(workdir: Path, worktree: Path | None, result: dict,
                  integration: str | None = None) -> list[dict]:
    """[{id, ok, detail}] for: ticket match (caller supplies expected), COMMIT exists,
    COMMIT == BRANCH HEAD / behind / not on branch. ok None = fail-open (git error)."""
    checks: list[dict] = []
    root = worktree or workdir
    commit = result.get("commit") or ""
    rc = resolve_commit(workdir, commit, worktree)
    checks.append({"id": "commit_exists", "ok": rc["ok"],
                   "detail": rc["error"] or f"COMMIT {commit} resolved {rc['full'][:12]}"})
    if rc["ok"] is not True:
        return checks  # can't check the branch relationship without a resolved commit
    branch = result.get("branch") or ""
    if branch:
        head = _branch_head(root, branch)
        if head.get("ok") is None:
            checks.append({"id": "branch_head", "ok": None, "detail": "git error reading BRANCH HEAD"})
        elif head.get("ok") is False:
            checks.append({"id": "branch_head", "ok": False, "detail": f"unknown branch {branch}"})
        else:
            if head["full"] == rc["full"]:
                checks.append({"id": "branch_head", "ok": True, "detail": f"COMMIT is {branch} HEAD"})
            else:
                anc = _git(["merge-base", "--is-ancestor", rc["full"], head["full"]], root, attempts=2)
                if anc is not None and anc.returncode == 0:
                    checks.append({"id": "branch_head", "ok": False,
                                   "detail": f"COMMIT is behind {branch} HEAD"})
                elif anc is not None and anc.returncode == 1:
                    checks.append({"id": "branch_head", "ok": False,
                                   "detail": f"COMMIT is not on {branch}"})
                else:
                    checks.append({"id": "branch_head", "ok": None,
                                   "detail": "git error comparing COMMIT to BRANCH HEAD"})
    return checks


# Kit-owned files the daemon copies into every worktree (native._prep_worktree) so subagents
# and hooks run there. In repos that COMMIT .claude/ they show up as modified tracked files;
# they are never the ticket's work, so the clean-tree checks ignore them (v0.11.1 field fix:
# Field report — "COMPLETE rejected: worktree has 11 uncommitted file(s): .claude/agents/…").
KIT_OWNED_PREFIXES = (".claude/agents/", ".claude/hooks/", ".claude/skills/", ".claude/commands/",
                      ".agentickit/", ".brain/runs/",     # v0.25: kit state + run ledgers (the kit writes them mid-run)
                      ".brain/.obsidian/", ".brain/shared")  # v0.26: Obsidian UI state, the shared-brain submodule
KIT_OWNED_FILES = (".claude/settings.json", ".claude/settings.local.json",
                   "BACKLOG.md", ".brain/wiki/learnings.md", ".brain/HOME.md")                         # v0.25: the board — the kit syncs its rows; agents can't edit it


def is_kit_owned(path: str) -> bool:
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p in KIT_OWNED_FILES or p.startswith(KIT_OWNED_PREFIXES)


# v0.58.2: notes a run writes about itself (run ledger, epic follow-ups, stage reports). A commit touching only these
# changes no code or data, so it does not move the commit a review / security PASS was given for. Deliberately NOT
# every kit-owned path: .claude/settings.json, hooks, agents and skills change how agents run, so a commit to them
# after a PASS needs a new verdict.
NOTES_ONLY_GLOBS = (".brain/runs/*", ".brain/reports/*", ".brain/wiki/epics/*/followups.md")


def is_notes_only(path: str) -> bool:
    import fnmatch
    p = path.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return any(fnmatch.fnmatch(p, g) for g in NOTES_ONLY_GLOBS)


def reviewed_commits(root: Path, commit: str, limit: int = 50) -> list[str]:
    """`commit` and every commit below it on the first-parent line that a PASS for it still covers: walking down
    from `commit`, each commit that touches only kit-owned / notes paths (`is_notes_only`) passes the PASS through
    to its parent. The walk stops at the first commit that changes anything else, and at merges. So a PASS for the
    reviewed commit counts for a HEAD that only added ledger lines on top (seen live: recording the PASS on the
    branch moved HEAD, which voided the PASS, three times over), while code or data after it needs a new verdict.
    Full shas, newest first; [commit] when git can't tell."""
    if not commit:
        return []
    r = _git(["log", "--first-parent", "--no-renames", "--name-only", "--format=%x00%H %P", "-n", str(limit),
              commit], root, attempts=2)
    if r is None or r.returncode != 0:
        return [commit]
    out: list[str] = []
    for rec in r.stdout.split("\0")[1:]:
        lines = [ln.strip() for ln in rec.splitlines() if ln.strip()]
        if not lines:
            break
        shas = lines[0].split()
        if not out:
            out.append(shas[0])
        if len(shas) != 2 or not all(is_notes_only(f) for f in lines[1:]):
            break                       # a merge, a root commit, or a commit that changes code / data
        out.append(shas[1])
    return out or [commit]


def dirty_files(worktree: Path, allowed_dirty: list[str] | None = None) -> list[str]:
    """Uncommitted tracked changes, minus `git.allowed_dirty` names (basename or path) and
    minus kit-owned files (see KIT_OWNED_*). `git status --porcelain=v1 -z --untracked-files=no`."""
    allowed = set(allowed_dirty or [])
    r = _git(["status", "--porcelain=v1", "-z", "--untracked-files=no"], worktree, attempts=2)
    if r is None or r.returncode != 0:
        return []  # fail open — a git error is not a dirty tree
    out = []
    recs = r.stdout.split("\0")
    skip = False
    for rec in recs:
        if skip:          # v0.22: with -z a rename/copy record is followed by its ORIGINAL path — not a dirty file
            skip = False
            continue
        if not rec.strip():
            continue
        if rec[:1] in ("R", "C") or rec[1:2] in ("R", "C"):
            skip = True
        path = rec[3:] if len(rec) > 3 else rec
        path = path.strip()
        if not path:
            continue
        base = path.replace("\\", "/").rsplit("/", 1)[-1]
        if path in allowed or base in allowed or is_kit_owned(path):
            continue
        if rec[:2] == " M":   # v0.80.10: "modified" by line endings only is not an uncommitted change
            try:
                from .worktrees import eol_only
                if eol_only(Path(worktree), path):
                    continue
            except Exception:
                pass
        out.append(path)
    return out


def merged_already(workdir: Path, commit: str, integration: str, ticket: str = "") -> dict:
    """UPGRADES §54.1: is the RESULT commit (the ticket branch HEAD) already landed on the
    integration branch, whichever run merged it? True when `git merge-base --is-ancestor
    <commit> <integration>` holds in the MAIN checkout. §19 protection: a commit that sits
    on the integration branch itself counts only when its message names the ticket (a
    fast-forward / squash), so an agent reporting the integration tip with nothing merged
    does not read as done. {landed, commit, into}."""
    commit = (commit or "").strip()
    if not (commit and integration):
        return {"landed": False, "commit": commit, "into": integration}
    rc = resolve_commit(workdir, commit)
    if rc["ok"] is not True:
        return {"landed": False, "commit": commit, "into": integration}
    full = rc["full"]
    anc = _git(["merge-base", "--is-ancestor", full, integration], workdir, attempts=2)
    if anc is None or anc.returncode not in (0, 1):
        return {"landed": False, "commit": commit, "into": integration}
    if anc.returncode != 0:
        return {"landed": False, "commit": commit, "into": integration}
    # It is an ancestor of the integration branch. §19: if the commit is ON the integration
    # branch's own first-parent line, require its subject to name the ticket.
    fp = _git(["rev-list", "--first-parent", integration], workdir, attempts=2)
    on_first_parent = fp is not None and fp.returncode == 0 and full in fp.stdout.split()
    if on_first_parent and ticket:
        subj = _git(["log", "-1", "--format=%s", full], workdir, attempts=2)
        # v0.22: exact id match (substring made E5-T1 match a commit for E5-T10)
        from .native import _subject_names_ticket
        names = subj is not None and subj.returncode == 0 and _subject_names_ticket(subj.stdout, ticket)
        if not names:
            return {"landed": False, "commit": commit, "into": integration}
    return {"landed": True, "commit": full[:12], "full": full, "into": integration}


def validate(workdir: Path, worktree: Path | None, result: dict | None,
             expected_ticket: str = "", require_task_json: bool = False,
             task_path: Path | None = None, expect_sealed: str | None = None,
             allowed_dirty: list[str] | None = None) -> dict:
    """{ok, problems[]} for a COMPLETE result against a real worktree.
    Problems: no block; TICKET mismatch; COMMIT missing/not-in-worktree/behind-HEAD/not-on-branch;
    dirty worktree (names files); task list invalid or not all green."""
    problems: list[str] = []
    if not result:
        return {"ok": False, "problems": ["no RESULT block"]}
    root = worktree or workdir
    if expected_ticket and result.get("ticket") and result["ticket"] != expected_ticket:
        problems.append(f"TICKET mismatch: RESULT says {result['ticket']}, task is {expected_ticket}")
    # commit checks (fail-open on git errors)
    for c in commit_checks(workdir, worktree, result):
        if c["ok"] is False:
            problems.append(c["detail"])
    # dirty worktree
    dirty = dirty_files(root, allowed_dirty)
    if dirty:
        shown = ", ".join(dirty[:6]) + (" …" if len(dirty) > 6 else "")
        problems.append(f"worktree has {len(dirty)} uncommitted file(s): {shown}")
    # task JSON
    if task_path is not None and (require_task_json or Path(task_path).exists()):
        from . import taskjson as _tj
        v = _tj.validate(task_path, expect_sealed)
        if not v["ok"]:
            problems.append("task list invalid: " + "; ".join(v["problems"]))
        elif v["items_total"] == 0 or v["items_passed"] != v["items_total"]:
            problems.append(f"task list not all green ({v['items_passed']}/{v['items_total']})")
    elif require_task_json and task_path is None:
        problems.append("task JSON required but no path configured")
    return {"ok": not problems, "problems": problems}
