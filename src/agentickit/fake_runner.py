#!/usr/bin/env python3
"""Fake native runner (UPGRADES §39H test seam, extended for §44/§46).

Stands in for `claude -p` when AGENTICKIT_FAKE_RUNNER=1 so the redesign (done-gate, stuck,
handoff, kit merge, auto-continue) can be tested without Claude Code. Everything else in a
native run stays real (worktree, board sync, events, outcome handling).

Usage: fake_runner.py <task_id> <ticket> <cwd> <workdir>

It emits a couple of stream-json lines (always ACTING so the §46 monologue rule never trips),
then waits for a command file at <workdir>/.agentickit/fake_runner/<task_id>.cmd (or
<ticket>.cmd). The first word is the action; the rest is free text.

Actions:
  complete / complete-slice  commit `<ticket>: fake work` in the MAIN checkout, emit a RESULT:
                             COMPLETE block (TICKET/BRANCH/COMMIT), exit 0
  complete-dirty             commit, then leave an uncommitted file, RESULT: COMPLETE (dirty)
  handoff                    RESULT: HANDOFF + NEXT, exit 0
  blocked                    RESULT: BLOCKED + NEEDS HUMAN lines, exit 0
  noblock / nomerge          no RESULT block, exit 0
  needs-human                append a NEEDS HUMAN line to the ledger, RESULT: COMPLETE
  fail                       exit 3
  loop                       repeat one identical Bash tool call many times (trips §46)
Without a command file it waits AGENTICKIT_FAKE_WAIT seconds (default 30) then acts like noblock.
Never set AGENTICKIT_FAKE_RUNNER on a production daemon.
"""
import json
import os
import subprocess
import sys
import time


def _model(role: str = "") -> str:
    """Demo labels (AGENTICKIT_FAKE_MODEL=routed): the model a real run would route the role to."""
    if os.environ.get("AGENTICKIT_FAKE_MODEL") != "routed":
        return "claude-fake"
    return "claude-opus-5-5" if role in ("coder", "reviewer", "manager") else "claude-sonnet-5-5"


def _emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _assistant(text, tool=None, tin=None, tid="u1"):
    content = [{"type": "text", "text": text}]
    if tool:
        content.append({"type": "tool_use", "id": tid, "name": tool, "input": tin or {}})
    _emit({"type": "assistant", "message": {"id": f"m-{tid}", "model": _model(os.environ.get("AGENTICKIT_FAKE_STAGE", "manager")),
           "content": content, "usage": {"input_tokens": 10, "output_tokens": 5}}})


def _git(workdir, *args):
    env = dict(os.environ); env["GIT_OPTIONAL_LOCKS"] = "0"
    return subprocess.run(["git", "-C", workdir, *args], capture_output=True, text=True, env=env)


def _commit(workdir, ticket):
    for _ in range(10):
        r = _git(workdir, "commit", "--allow-empty", "-m", f"{ticket}: fake work")
        if r.returncode == 0:
            break
        time.sleep(0.3)
    return _git(workdir, "rev-parse", "HEAD").stdout.strip()


def _branch(workdir):
    return _git(workdir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


_PACE_STEPS = {
    "architect": [("Read", {"file_path": "BACKLOG.md"}), ("Glob", {"pattern": "src/**/*"}), ("Read", {"file_path": "src/index.js"})],
    "coder": [("Read", {"file_path": "src/index.js"}), ("Write", {"file_path": "src/feature.js"}), ("Edit", {"file_path": "src/index.js"}),
              ("Write", {"file_path": "tests/feature.test.js"}), ("Bash", {"command": "npm test"}), ("Bash", {"command": "git commit -am wip"})],
    "qa": [("Bash", {"command": "npm test"}), ("Read", {"file_path": "tests/feature.test.js"}), ("Bash", {"command": "node .agentickit-scratch/check.mjs"})],
    "test-writer": [("Read", {"file_path": "tests/feature.test.js"}), ("Write", {"file_path": "tests/edge.test.js"}), ("Bash", {"command": "npm test"})],
}


def _pace(role: str, ticket: str) -> None:
    """Demo pacing (AGENTICKIT_FAKE_PACE=<seconds per stage>): a few realistic tool calls spread over the stage,
    so the dashboard and reactor show agents at work. Off unless the variable is set."""
    secs = float(os.environ.get("AGENTICKIT_FAKE_PACE") or 0)
    if secs <= 0:
        return
    steps = _PACE_STEPS.get(role) or [("Bash", {"command": "git diff --stat"}), ("Read", {"file_path": "src/feature.js"}),
                                      ("Grep", {"pattern": "TODO"})]
    for i, (tool, tin) in enumerate(steps):
        time.sleep(secs / max(1, len(steps)))
        _emit({"type": "assistant", "message": {"id": f"m-{role}-p{i}", "model": _model(role),
               "content": [{"type": "text", "text": f"{role}: {tool}"}, {"type": "tool_use", "id": f"{role}p{i}", "name": tool, "input": tin}],
               "usage": {"input_tokens": 3, "cache_read_input_tokens": 18000 + 900 * i, "cache_creation_input_tokens": 1200,
                         "output_tokens": 350}}})


def stage_main(role: str, task_id: str, ticket: str, cwd: str, workdir: str) -> int:
    """v0.25 kit-pipeline stage (AGENTICKIT_FAKE_STAGE=<role>). Optional one-shot override file:
    <workdir>/.agentickit/fake_runner/<ticket>.<role>.cmd — first word: rework | blocked | needs-human | noline."""
    fdir = os.path.join(workdir, ".agentickit", "fake_runner")
    override = ""
    p = os.path.join(fdir, f"{ticket}.{role}.cmd")
    if os.path.exists(p):
        override = open(p, encoding="utf-8").read().strip().split(" ", 1)[0]
        os.remove(p)                                 # one shot
    _emit({"type": "system", "subtype": "init", "session_id": f"fake-{task_id}-{role}", "model": _model(role)})
    if float(os.environ.get("AGENTICKIT_FAKE_PACE") or 0) > 0:
        _assistant(f"Reading the {ticket} brief", tool="Read", tin={"file_path": f".brain/briefs/{ticket}.md"}, tid=f"{role}1")
    else:
        _assistant(f"{role} stage for {ticket}", tool="Bash", tin={"command": f"echo {role} {ticket}"}, tid=f"{role}1")
    _pace(role, ticket)
    if override == "noline":
        text = f"{role}: done (no final line)"
    elif override == "blocked":
        text = f"FINAL: BLOCKED fake {role} blocked"
    elif override == "needs-human":
        text = f"NEEDS HUMAN: [DECISION] fake question from {role} | OPTIONS: a | b\nFINAL: BLOCKED needs a decision"
    elif role == "coder":
        with open(os.path.join(cwd, f"fake-{ticket or 'work'}.txt"), "a", encoding="utf-8") as fh:
            fh.write(f"{task_id}\n")
        _git(cwd, "add", f"fake-{ticket or 'work'}.txt")
        sha = _commit(cwd, ticket)
        text = f"built\nFINAL: BUILT {sha[:12]}"
    elif role in ("reviewer", "ux-reviewer"):
        text = ("BLOCKER: fake finding (a.py:1)\nSPEC: OK\nFINAL: REWORK 1 blocker, 0 major" if override == "rework"
                else "SPEC: OK\nFINAL: ACCEPTED")
    elif role == "security-auditor":
        text = "FINAL: BLOCK fake issue" if override == "rework" else "FINAL: PASS"
    elif role == "qa":
        text = "FINAL: FAILED fake test red" if override == "rework" else "FINAL: PASSED"
    elif role == "architect":
        text = "approach: fake\nFINAL: DESIGNED"
    elif role == "researcher":
        text = "answer: fake\nCONFIDENCE: high\nFINAL: DONE"
    else:
        text = "FINAL: DONE"
    _assistant(text, tid=f"{role}2")
    _emit({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.01,
           "usage": {"input_tokens": 100, "output_tokens": 20}})
    return 0


def main() -> int:
    task_id = sys.argv[1] if len(sys.argv) > 1 else "t"
    ticket = sys.argv[2] if len(sys.argv) > 2 else ""
    cwd = sys.argv[3] if len(sys.argv) > 3 else os.getcwd()
    workdir = sys.argv[4] if len(sys.argv) > 4 else cwd
    if os.environ.get("AGENTICKIT_FAKE_STAGE"):
        return stage_main(os.environ["AGENTICKIT_FAKE_STAGE"], task_id, ticket, cwd, workdir)
    fdir = os.path.join(workdir, ".agentickit", "fake_runner")

    _assistant(f"fake runner for {ticket or task_id}; acting first",
               tool="Bash", tin={"command": f"echo working on {ticket}"}, tid="act1")

    deadline = time.time() + int(os.environ.get("AGENTICKIT_FAKE_WAIT", "30"))
    action, rest = "noblock", ""
    while time.time() < deadline:
        found = False
        for name in (f"{task_id}.cmd", f"{ticket}.cmd"):
            p = os.path.join(fdir, name)
            if os.path.exists(p):
                try:
                    txt = open(p, encoding="utf-8").read().strip().split(None, 1)
                    action = txt[0].lower() if txt else "noblock"
                    rest = txt[1] if len(txt) > 1 else ""
                except Exception:
                    action = "noblock"
                try:
                    os.remove(p)
                except Exception:
                    pass
                found = True
                break
        if found:
            break
        time.sleep(0.3)

    if action == "fail":
        _emit({"type": "result", "subtype": "error", "is_error": True})
        sys.stderr.write("fake runner: forced failure\n")
        return 3

    if action == "loop":
        for i in range(10):
            _assistant("looping", tool="Bash", tin={"command": "grep -r foo ."}, tid=f"loop{i}")
            time.sleep(0.05)
        _emit({"type": "result", "subtype": "success", "is_error": False})
        return 0

    branch = _branch(workdir)
    commit = ""

    if action in ("complete", "complete-slice", "complete-dirty", "needs-human"):
        commit = _commit(workdir, ticket)
    if action == "needs-human":
        try:
            led = os.path.join(workdir, ".brain", "runs", f"{ticket}.md")
            os.makedirs(os.path.dirname(led), exist_ok=True)
            with open(led, "a", encoding="utf-8") as fh:
                fh.write(f"\nNEEDS HUMAN: {rest or 'a question from the fake run'}\n")
        except Exception:
            pass
    if action == "complete-dirty":
        try:
            # a tracked file made dirty (write into an existing tracked path)
            tracked = _git(workdir, "ls-files").stdout.split("\n")[0]
            if tracked:
                with open(os.path.join(workdir, tracked), "a", encoding="utf-8") as fh:
                    fh.write("\ndirty-from-fake\n")
        except Exception:
            pass

    # build the final RESULT block
    if action in ("complete", "complete-slice", "complete-dirty", "needs-human"):
        block = (f"Done.\n\nRESULT: COMPLETE\nTICKET: {ticket}\nBRANCH: {branch}\n"
                 f"COMMIT: {commit}\nSUMMARY: fake work for {ticket}")
        _assistant(block, tool="Edit", tin={"file_path": "/w/final.txt"}, tid="final")
    elif action == "handoff":
        block = (f"Ran out of time.\n\nRESULT: HANDOFF\nTICKET: {ticket}\nBRANCH: {branch}\n"
                 f"SUMMARY: partial\nNEXT: {rest or 'finish the slice'}")
        _assistant(block, tool="Edit", tin={"file_path": "/w/x"}, tid="final")
    elif action == "blocked":
        block = (f"Blocked.\n\nRESULT: BLOCKED\nTICKET: {ticket}\nSUMMARY: need a decision\n"
                 f"NEEDS HUMAN: {rest or 'which API should we use?'}")
        _assistant(block, tool="Edit", tin={"file_path": "/w/x"}, tid="final")
    else:  # noblock / nomerge / unknown
        _assistant("All done, no structured result.", tool="Edit",
                   tin={"file_path": "/w/x"}, tid="final")

    _emit({"type": "result", "subtype": "success", "is_error": False,
           "usage": {"input_tokens": 10, "output_tokens": 5}, "total_cost_usd": 0.0})
    return 0


if __name__ == "__main__":
    sys.exit(main())
