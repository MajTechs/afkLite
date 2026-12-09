"""v0.49 public-repo suite (`afk eval run --suite swe`): real issues from public repos, graded by the tests their fix added.

A case is a folder `agentickit/evals/swe/<name>/` with
  case.json      repo, base commit, lang (python | node), install steps, the pre-merge check, the test hint the
                 agents see, and the grading commands: fail_to_pass (the tests the fix added) and pass_to_pass
  ISSUE.md       the issue as its reporter wrote it — the only description of the work the agents get
  hidden/files/  the test files as the fix's PR left them (copied over the agent's versions before grading)
  hidden/fix.patch, hidden/tests.patch   the real fix and its tests (validation only; never shown to an agent)

One run: the repo at the base commit is cloned and copied WITHOUT its history (so the fix can't be found in
`git log`), committed as one commit with BACKLOG.md (one ticket: the issue) and ISSUE.md. Dependencies go in a
venv outside the repo (python; the package itself is imported from the working copy through pytest's
`pythonpath`, so a kit worktree tests its own code) or `node_modules` at the repo root (node). Then the arm works
the ticket. Grading copies the PR's test files over the result and runs every fail_to_pass and pass_to_pass
command: resolved = all of them exit 0.

Only PRs merged after the models' training cutoff are used, so the fix can't be recalled from memory.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ID = "E1-T1"


def is_swe(case: dict) -> bool:
    """Single-ticket suites built from a codebase: `swe` (a public repo at a commit) and `apps` (our own codebases)."""
    return case.get("suite") in ("swe", "apps")


def meta(case: dict) -> dict:
    return json.loads((Path(case["dir"]) / "case.json").read_text(encoding="utf-8"))


def _run(cmd, cwd: Path, timeout: int = 900, env: dict | None = None, shell: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                          errors="replace", shell=shell, env={**os.environ, **(env or {})})


def _git(cwd: Path, *a, timeout: int = 600) -> subprocess.CompletedProcess:
    return _run(["git", *a], cwd, timeout)


def _venv_py(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _fill(cmd: str, ctx: dict) -> str:
    py = ctx.get("py") or sys.executable
    return cmd.replace("{py}", f'"{py}"' if " " in py else py)


def issue_title(case: dict) -> str:
    try:
        first = (Path(case["dir"]) / "ISSUE.md").read_text(encoding="utf-8").strip().splitlines()[0]
    except (OSError, IndexError):
        first = ""
    return first.lstrip("# ").strip()[:120] or meta(case).get("title") or case["name"]


def backlog(case: dict, ctx: dict) -> str:
    m = meta(case)
    hint = _fill(m.get("test_hint") or m.get("check") or "", ctx)
    return ("# Backlog\n\n## E1 — Issue\n"
            f"- {ID} | todo | P1 | {issue_title(case)} | deps: -\n"
            "  module: app\n  kind: bug\n  tier: standard\n"
            "  - ISSUE.md is the report, as the user filed it; resolve it in this codebase\n"
            "  - add or update tests for the change; the existing tests keep passing\n"
            + (f"  - run the tests with: `{hint}`\n" if hint else "")
            + "  - work committed to git\n")


def prepare(case: dict, repo: Path, tmp: Path) -> dict:
    """Materialise the case at `repo` (no history), install its deps. Returns the context grading needs."""
    m = meta(case)
    if m.get("app"):   # apps suite: our own codebase, shipped with the kit — nothing is downloaded
        shutil.copytree(Path(case["dir"]).parent / "_src" / m["app"], repo,
                        ignore=shutil.ignore_patterns(".git", "__pycache__", "node_modules", "*.pyc"))
    else:
        src = tmp / "src"
        r = _git(tmp, "clone", "--quiet", "--no-checkout", m["repo"], str(src), timeout=1200)
        if r.returncode != 0:
            raise RuntimeError("clone failed: " + (r.stderr or r.stdout)[-300:])
        r = _git(src, "-c", "core.autocrlf=false", "checkout", "--quiet", m["base"])
        if r.returncode != 0:
            raise RuntimeError("checkout failed: " + (r.stderr or r.stdout)[-300:])
        shutil.copytree(src, repo, ignore=shutil.ignore_patterns(".git"))
        shutil.rmtree(src, ignore_errors=True)
    shutil.copy2(Path(case["dir"]) / "ISSUE.md", repo / "ISSUE.md")
    ctx: dict = {"lang": m.get("lang") or "python"}
    if ctx["lang"] == "python" and not m.get("install"):
        ctx["py"] = sys.executable          # stdlib-only codebase: the eval's own interpreter
    elif ctx["lang"] == "python":
        venv = tmp / "venv"
        r = _run([sys.executable, "-m", "venv", str(venv)], tmp, 600)
        if r.returncode != 0:
            raise RuntimeError("venv failed: " + (r.stderr or r.stdout)[-300:])
        ctx["py"] = str(_venv_py(venv))
    (repo / "BACKLOG.md").write_text(backlog(case, ctx), encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    excl = repo / ".git" / "info" / "exclude"
    excl.parent.mkdir(parents=True, exist_ok=True)
    with open(excl, "a", encoding="utf-8") as fh:
        fh.write("\nnode_modules/\n.venv/\n__pycache__/\n*.pyc\n.pytest_cache/\n")
    for step in m.get("prep") or []:   # e.g. a stub for a build-generated, git-ignored module: committed (-f) so worktrees get it
        r = _run(_fill(step, ctx), repo, 600, shell=True)
        if r.returncode != 0:
            raise RuntimeError(f"prep step failed ({step}): " + (r.stderr or r.stdout)[-300:])
    _git(repo, "add", "-A", "-f")
    _git(repo, "-c", "user.name=afk-eval", "-c", "user.email=eval@agentickit.local", "-c", "core.autocrlf=false",
         "commit", "-qm", "base")
    for step in m.get("install") or []:
        r = _run(_fill(step, ctx), repo, 1800, shell=True)
        if r.returncode != 0:
            raise RuntimeError(f"install step failed ({step}): " + (r.stderr or r.stdout)[-300:])
    (tmp / "swe.json").write_text(json.dumps(ctx), encoding="utf-8")
    return ctx


def check_entry(case: dict, ctx: dict) -> list[dict]:
    """The kit's pre-merge check for this case (run in the ticket's worktree)."""
    m = meta(case)
    return [{"name": "tests", "cmd": _fill(m["check"], ctx), "timeout_minutes": 10}] if m.get("check") else []


def plain_prompt(case: dict, ctx: dict) -> str:
    m = meta(case)
    hint = _fill(m.get("test_hint") or m.get("check") or "", ctx)
    return ("You are working alone in this repository; no one will answer questions. ISSUE.md is a report a user filed "
            "against this codebase. Resolve it: change the code, add or update tests for the change, keep the existing "
            "tests passing" + (f" (run them with `{hint}`)" if hint else "") + ", and commit to git. Then change the "
            f"status of {ID} in BACKLOG.md from `todo` to `done` and commit. When something is ambiguous, choose the "
            "most reasonable reading and keep going.")


def grade(case: dict, repo: Path, tmp: Path, timeout_s: int = 600) -> dict:
    """{passed, total, error, files, ui_*}: copy the PR's test files over the result, run every grading command."""
    m = meta(case)
    try:
        ctx = json.loads((tmp / "swe.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ctx = {}
    out = {"passed": 0, "total": 0, "ui_passed": None, "ui_total": None, "error": "", "files": {}}
    hf = Path(case["dir"]) / "hidden" / "files"
    if hf.is_dir():
        for f in hf.rglob("*"):
            if f.is_file():
                dst = repo / f.relative_to(hf)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
    f2p, p2p = 0, 0
    traps = set(m.get("trap_tests") or [])
    trap_ok: list[bool] = []
    for kind, items in (("fail_to_pass", m.get("fail_to_pass") or []), ("pass_to_pass", m.get("pass_to_pass") or [])):
        for it in items:
            out["total"] += 1
            try:
                r = _run(_fill(it["cmd"], ctx), repo, timeout_s, shell=True, env={"PYTHONDONTWRITEBYTECODE": "1"})
                ok = r.returncode == 0
            except subprocess.TimeoutExpired:
                ok = False
                out["error"] = (out["error"] + f" {it.get('id')} timed out").strip()
            if it.get("id") in traps:
                trap_ok.append(ok)
            if ok:
                out["passed"] += 1
                if kind == "fail_to_pass":
                    f2p += 1
                else:
                    p2p += 1
    out["files"] = {"fail_to_pass": [f2p, len(m.get("fail_to_pass") or [])], "pass_to_pass": [p2p, len(m.get("pass_to_pass") or [])]}
    out["trap"] = [sum(1 for i in trap_ok if i), len(trap_ok)] if trap_ok else None
    return out
