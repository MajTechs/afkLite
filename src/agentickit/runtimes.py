"""v0.28 pluggable runtimes: run a read-only review lens on another agent CLI (Codex, Gemini, OpenCode…).

Off by default. `pipeline.runtimes: {"security-auditor": "codex"}` sends that lens to the Codex CLI instead of
a Claude session — a second vendor's opinion on the same review pack. Only review roles can be moved
(reviewer, ux-reviewer, security-auditor, lang-*): they never write. The brief goes to a file in the
worktree's scratch folder and the CLI is told to read it (no command-line length or newline limits).
The reply must end with the same `FINAL:` line; the ledger notes which runtime gave the verdict.

`runtimes.<name>.cmd` overrides a command (flags drift between CLI versions); `{brief}` is the brief's path.
The kit can't see these CLIs' token use — their cost shows as 0 in the kit's spend.

v0.78: a runtime that is one of the CLI agents (codex, gemini, opencode, cursor…) with no custom `cmd` now runs as a
normal pipeline stage through cliagents (read-only mode, live stream, usage). Only custom `cmd`s still come here.
"""
from __future__ import annotations
from .sessions import communicate as _communicate
from .sessions import kill_tree as _kill_tree

import asyncio
import shutil
from pathlib import Path

DEFAULT_CMDS = {
    "codex": ["codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "{msg}"],
    "gemini": ["gemini", "--approval-mode", "default", "-p", "{msg}"],
    "opencode": ["opencode", "run", "{msg}"],
}
REVIEW_ROLES = ("reviewer", "ux-reviewer", "security-auditor")
MSG = ("Read the review brief at {brief} and do exactly what it says. You are read-only: do not edit, create or "
       "commit files. End your reply with the FINAL line the brief asks for.")


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(workdir) or {}
    except Exception:
        c = {}
    roles = dict(((c.get("pipeline") or {}).get("runtimes") or {}))
    cmds = {k: list(v.get("cmd") or []) for k, v in ((c.get("runtimes") or {}).items()) if isinstance(v, dict)}
    return {"roles": {str(k): str(v) for k, v in roles.items() if v}, "cmds": cmds}


def movable(role: str) -> bool:
    return role in REVIEW_ROLES or role.startswith("lang-")


def runtime_for(workdir: Path, role: str) -> str:
    """The runtime name for `role` ('' = Claude). Only review roles, only when the CLI is installed."""
    if not movable(role):
        return ""
    s = settings(workdir)
    name = s["roles"].get(role) or (s["roles"].get("lang-*") if role.startswith("lang-") else "")
    if not name or name == "claude":
        return ""
    if not s["cmds"].get(name):   # v0.78 a known agent tool runs as a normal stage (cliagents: read-only, live stream, cost)
        try:
            from .cliagents import PROFILES
            if name in PROFILES:
                return ""
        except Exception:
            pass
    cmd = s["cmds"].get(name) or DEFAULT_CMDS.get(name)
    if not cmd or not shutil.which(cmd[0]):
        return ""
    return name


async def run(workdir: Path, name: str, role: str, prompt: str, cwd: Path, timeout: float = 1200, which=shutil.which) -> dict:
    """{text, rc, runtime}. `which` is replaceable in tests."""
    s = settings(workdir)
    tpl = s["cmds"].get(name) or DEFAULT_CMDS.get(name)
    if not tpl:
        raise ValueError(f"unknown runtime {name}")
    exe = which(tpl[0]) or tpl[0]
    scratch = Path(cwd) / ".agentickit-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    brief = scratch / f"brief-{role}.md"
    brief.write_text(prompt, encoding="utf-8")
    msg = MSG.format(brief=brief.as_posix())
    argv = [exe] + [a.replace("{msg}", msg).replace("{brief}", brief.as_posix()) for a in tpl[1:]]
    proc = await asyncio.create_subprocess_exec(*argv, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        so, se, _timed_out = await _communicate(proc, None, timeout)   # v0.80.4: a timeout stops the whole tree
        if _timed_out:
            raise asyncio.TimeoutError()
    except asyncio.TimeoutError:
        _kill_tree(proc)
        return {"text": f"{name} timed out after {int(timeout)} s", "rc": -1, "runtime": name}
    text = so.decode("utf-8", "replace").strip() or se.decode("utf-8", "replace").strip()[-2000:]
    return {"text": text, "rc": proc.returncode, "runtime": name}
