"""Shared helpers for the stdlib unittest suite (tests/unit).

Everything runs in temp dirs with throwaway git repos and fakes; nothing here talks to a
running daemon. Run with:  .venv\\Scripts\\python.exe -m unittest discover -s tests/unit -v
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

OLD_DATE = "2026-01-01T00:00:00+00:00"     # for commits that predate a run's start


def git(cwd, *args, env=None, check=True) -> str:
    e = dict(os.environ)
    e["GIT_OPTIONAL_LOCKS"] = "0"
    for k, v in (("GIT_AUTHOR_NAME", "kit-test"), ("GIT_AUTHOR_EMAIL", "kit-test@example.invalid"),
                 ("GIT_COMMITTER_NAME", "kit-test"), ("GIT_COMMITTER_EMAIL", "kit-test@example.invalid")):
        e.setdefault(k, v)   # v0.85.4 a CI machine has no git identity; a commit in a test must not need one
    e.update(env or {})
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=e)
    if check and r.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def init_repo(path: Path, branch: str = "dev") -> Path:
    """A repo with one seed commit on `branch`; isolated from the user's hooks / signing."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", branch)
    for k, v in (("user.email", "unit@example.invalid"), ("user.name", "AgenticKit Unit"),
                 ("commit.gpgsign", "false"), ("core.autocrlf", "false"),
                 ("core.hooksPath", str(path / ".git" / "no-hooks"))):
        git(path, "config", k, v)
    (path / "README.md").write_text("seed\n", encoding="utf-8")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "seed", env={"GIT_AUTHOR_DATE": OLD_DATE,
                                                  "GIT_COMMITTER_DATE": OLD_DATE})
    return path


def commit(path: Path, msg: str, files: dict | None = None, date: str | None = None) -> str:
    """Write `files` (default: one file named from the message), commit them, return the sha."""
    files = files or {f"work/{abs(hash(msg)) % 10**8}.txt": msg + "\n"}
    for rel, text in files.items():
        p = Path(path) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        git(path, "add", rel)
    env = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None
    git(path, "commit", "-q", "-m", msg, env=env)
    return git(path, "rev-parse", "HEAD")


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def backlog(workdir: Path, rows: list[tuple]) -> Path:
    """BACKLOG.md with (id, status, module) rows under one epic."""
    lines = ["# Backlog", "", "## E9 — Unit epic"]
    for tid, status, module in rows:
        lines.append(f"- {tid} | {status} | P1 | {tid} title | deps: -")
        lines.append(f"  module: {module}")
    return write(Path(workdir) / "BACKLOG.md", "\n".join(lines) + "\n")


def board_status(workdir: Path, ticket: str) -> str:
    from agentickit.backlog import load_backlog
    t = load_backlog(Path(workdir) / "BACKLOG.md").get(ticket)
    return t.status if t else ""


class FakeLog:
    """Stands in for EventLog where only append() is used."""

    def __init__(self):
        self.events = []

    def append(self, e):
        self.events.append(e)
        return e


def tempdir() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="af-unit-", ignore_cleanup_errors=True)


KIT_CONFIG = """git:
  integration_branch: dev
  merge_mode: kit
  auto_merge: {auto_merge}
  manual_pass_seconds: 60
security_globs:
  - "backend/internal/handler/**"
{extra}"""


class KitRepo:
    """A main checkout on `dev` in kit merge mode, a ticket worktree on AgenticKit/<ticket>, and
    a NativeRunner wired to a real MergeCoordinator / GateStore / ChecksRunner (as the daemon
    does), with the auto-stage agent runner replaced by a fake that records its calls."""

    def __init__(self, root: Path, ticket: str = "E9-T1", auto_merge: bool = True, extra: str = ""):
        from agentickit.checks import ChecksRunner
        from agentickit.events import EventLog
        from agentickit.merges import MergeCoordinator
        from agentickit.native import FleetState, GateStore, NativeRunner
        self.ticket = ticket
        self.repo = init_repo(Path(root) / "repo", "dev")
        write(self.repo / ".agentickit" / "config.yaml",
              KIT_CONFIG.format(auto_merge="true" if auto_merge else "false", extra=extra))
        backlog(self.repo, [(ticket, "in_progress", "backend")])
        self.branch = f"afk/{ticket}"
        self.wt = Path(root) / "wt"
        git(self.repo, "worktree", "add", "-q", "-b", self.branch, str(self.wt), "dev")
        self.log = EventLog(Path(root) / "events.db")
        self.fleet = FleetState()
        self.gates = GateStore(self.log)
        self.merges = MergeCoordinator(self.log, self.repo, self.gates, self.fleet)
        self.runner = NativeRunner(self.log, self.repo, self.fleet)
        self.runner.merges = self.merges
        self.runner.checks = ChecksRunner(self.log, self.repo, self.fleet)
        self.merges.set_on_kit_merge(self.runner.kit_merge_landed)
        self.calls: list[dict] = []
        self.verdicts: dict = {"reviewer": "No blockers.\nFINAL: ACCEPTED",
                               "security-auditor": "Nothing found.\nFINAL: PASS"}

        async def fake_stage_runner(task_id, ticket_id, agent, prompt, cwd):
            self.calls.append({"task_id": task_id, "ticket": ticket_id, "agent": agent,
                               "prompt": prompt, "cwd": str(cwd)})
            v = self.verdicts[agent]
            if isinstance(v, BaseException):
                raise v
            return v
        self.runner.stage_runner = fake_stage_runner

    def close(self):
        self.log.close()   # through the lock: a background outcome-record thread may be reading (bare _conn.close() segfaulted)

    def work(self, files: dict, ledger: list[str]) -> str:
        """Commit `files` on the ticket branch (in the worktree) and write the run ledger;
        `{sha}` in a ledger line is replaced by the branch head's short sha."""
        self.sha = commit(self.wt, f"{self.ticket}: the ticket's work", files)
        write(self.ledger_path(), "\n".join(l.replace("{sha}", self.sha[:7]) for l in ledger) + "\n")
        return self.sha

    def ledger_path(self) -> Path:
        return self.repo / ".brain" / "runs" / f"{self.ticket}.md"

    def ledger(self) -> str:
        return self.ledger_path().read_text(encoding="utf-8")

    def complete(self):
        """End a run with a valid RESULT: COMPLETE and drive the kit's post-run outcome, the way
        NativeRunner.run() does (and persist the task row afterwards, as run() does)."""
        import asyncio
        from agentickit.models import Task, TaskStatus
        task = Task(title=f"{self.ticket}: the ticket", initial_agent="manager",
                    initial_prompt="p", module="backend")
        task.status = TaskStatus.running
        self.log.upsert_task(task)
        out = (f"Done.\n\nRESULT: COMPLETE\nTICKET: {self.ticket}\nBRANCH: {self.branch}\n"
               f"COMMIT: {self.sha}\nSUMMARY: unit")
        task.status = TaskStatus.completed
        asyncio.run(self.runner._ticket_outcome(task, self.ticket, self.wt, out, "", False, 0))
        self.log.upsert_task(task)
        return task

    def merged(self) -> bool:
        r = subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", self.sha, "dev"],
                           capture_output=True)
        return r.returncode == 0


DASH = Path(__file__).resolve().parents[2] / "src" / "agentickit" / "dashboard"


def pages(*names: str) -> tuple:
    """v0.84.1 the dashboard pages this build has (the share build has no reactor.html); names may carry 'dashboard/'."""
    root = DASH.parents[0]
    return tuple(n for n in names if "reactor.html" not in n or (DASH / n).exists() or (root / n).exists())
