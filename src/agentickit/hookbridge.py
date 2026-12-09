"""v0.80.27 one kit guard behind every tool's own hooks (single-provider mode, roadmap S).

Claude Code calls the daemon's hook routes over HTTP itself. Other tools run a command: this one. It reads the tool's
hook payload on stdin, turns it into the Claude Code shape the daemon's guard already understands (tool_name +
tool_input), asks the daemon (`POST {AGENTICKIT_URL}/api/hooks/{AGENTICKIT_TASK_ID}/{event}`), and answers in the
tool's own format. Standard library only — it runs as `python -m agentickit.hookbridge <tool> <event>`.

Fails closed: in a kit run (AGENTICKIT_TASK_ID set) a daemon that can't be reached, or a reply that can't be read,
denies the call. Outside a kit run it allows (no output), so the hook never gets in the way of your own sessions.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

TIMEOUT_S = 25   # stay well under every tool's hook timeout (Copilot lets a call through when its hook times out)
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.M)
CANARY_ENV = "AGENTICKIT_GUARD_CANARY"   # the self-test: a command carrying this word is refused here, no daemon needed


def _patch_files(patch: str) -> list[tuple[str, str]]:
    """[(file, added text)] for a Codex patch — the added lines go to the guard's secret scan."""
    out, cur, body = [], None, []
    for line in patch.splitlines():
        m = _PATCH_FILE.match(line)
        if m or line.startswith("*** End Patch"):
            if cur is not None:
                out.append((cur, "\n".join(body)))
            cur, body = (m.group(1).strip() if m else None), []
            continue
        if cur is not None and line.startswith("+"):
            body.append(line[1:])
    if cur is not None:
        out.append((cur, "\n".join(body)))
    return out


# v0.80.39 opencode's tool names and arguments → Claude Code's, which the kit's watch and guard read. opencode 2 renamed
# bash → shell, task → subagent, and filePath → path; without these the "partly guarded" watch never saw a shell command.
OC_TOOLS = {"bash": "Bash", "shell": "Bash", "read": "Read", "write": "Write", "edit": "Edit", "multiedit": "Edit",
            "patch": "Write", "apply_patch": "Write", "glob": "Glob", "grep": "Grep", "list": "LS", "webfetch": "WebFetch",
            "websearch": "WebSearch", "task": "Task", "subagent": "Task", "todowrite": "TodoWrite", "todoread": "TodoRead"}


def opencode_tool(name: str, inp: dict) -> tuple[str, dict]:
    nm = OC_TOOLS.get(str(name or "").lower(), str(name or "tool"))
    inp = dict(inp or {})
    for a, b in (("filePath", "file_path"), ("path", "file_path"), ("oldString", "old_string"), ("newString", "new_string"),
                 ("replaceAll", "replace_all")):
        if a in inp and b not in inp and not (a == "path" and nm in ("Glob", "Grep", "LS")):
            inp[b] = inp.pop(a)
    return nm, inp


def normalise(tool: str, event: str, p: dict) -> list[dict]:
    """The tool's payload → one or more Claude-Code-shaped payloads (a Codex patch touching three files is three checks)."""
    wr = p.get("workspace_roots")
    cwd = str(p.get("cwd") or (wr[0] if isinstance(wr, list) and wr else ""))
    base = {"hook_event_name": event, "session_id": str(p.get("session_id") or p.get("conversation_id") or p.get("sessionId") or ""),
            "cwd": cwd, "source_tool": tool}
    name = str(p.get("tool_name") or p.get("toolName") or "")
    inp = p.get("tool_input")
    if inp is None:
        inp = p.get("toolArgs") or p.get("tool_args") or {}
    if isinstance(inp, str):
        try:
            inp = json.loads(inp)
        except ValueError:
            inp = {"command": inp}
    if not isinstance(inp, dict):
        inp = {}
    if tool == "cursor":
        if event == "beforeShellExecution" or p.get("command") and not name:
            return [dict(base, tool_name="Bash", tool_input={"command": str(p.get("command") or "")})]
        if event == "beforeReadFile":
            return [dict(base, tool_name="Read", tool_input={"file_path": str(p.get("file_path") or "")})]
        if event == "beforeMCPExecution":
            return [dict(base, tool_name=f"mcp__{p.get('server', '')}__{p.get('tool_name', '')}", tool_input=inp)]
        name = {"Shell": "Bash", "Write": "Write", "Read": "Read", "StrReplace": "Edit", "Delete": "Write"}.get(name, name)
    if tool == "copilot":
        name = {"shell": "Bash", "bash": "Bash", "powershell": "Bash", "edit": "Edit", "create": "Write", "write": "Write",
                "view": "Read", "read": "Read"}.get(name.lower(), name)
        if name == "Bash" and "command" not in inp:
            inp = {"command": str(inp.get("cmd") or inp.get("script") or "")}
        if name in ("Edit", "Write", "Read") and "file_path" not in inp:
            inp = dict(inp, file_path=str(inp.get("path") or inp.get("file") or ""))
    if tool == "opencode":   # v0.80.39 the kit's plugin sends {tool_name, tool_input} as opencode names them
        if name.lower() in ("patch", "apply_patch"):
            files = _patch_files(str(inp.get("patchText") or inp.get("patch") or inp.get("input") or ""))
            return [dict(base, tool_name="Write", tool_input={"file_path": f, "content": c}) for f, c in files] or \
                [dict(base, tool_name="Edit", tool_input={"file_path": ""})]
        name, inp = opencode_tool(name, inp)
        return [dict(base, tool_name=name or "unknown", tool_input=inp)]
    if tool == "codex":
        if name in ("apply_patch", "Edit", "Write"):   # one check per file the patch touches, with what it adds
            files = _patch_files(str(inp.get("command") or inp.get("patch") or inp.get("input") or ""))
            return [dict(base, tool_name="Write", tool_input={"file_path": f, "content": c}) for f, c in files] or \
                [dict(base, tool_name="Edit", tool_input={"file_path": ""})]
        if name in ("exec_command", "shell", "local_shell"):
            name = "Bash"
        if name == "Bash" and isinstance(inp.get("command"), list):
            inp = dict(inp, command=" ".join(str(x) for x in inp["command"]))
    return [dict(base, tool_name=name or "unknown", tool_input=inp)]


def _ask(url: str, task: str, event: str, payload: dict) -> dict:
    req = urllib.request.Request(f"{url.rstrip('/')}/api/hooks/{task}/{event}", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        body = r.read().decode("utf-8") or "{}"
    d = json.loads(body)
    if not isinstance(d, dict):
        raise ValueError("reply is not an object")
    return d


def decide(tool: str, event: str, p: dict, env=None, ask=None) -> tuple[str, str, str]:
    """(allow|deny, reason, extra context for the agent). Fails closed inside a kit run."""
    env = os.environ if env is None else env
    task, url = env.get("AGENTICKIT_TASK_ID", ""), env.get("AGENTICKIT_URL", "")
    canary = env.get(CANARY_ENV, "")
    if canary and canary in json.dumps(p):
        return "deny", f"AgenticKit guard self-test: {canary} refused (the guard is active)", ""
    if not task:
        return "allow", "", ""
    if not url:
        return "deny", "AgenticKit guard: the kit's address is missing, so this call can't be checked", ""
    ask = ask or _ask
    ctx = []
    for q in normalise(tool, event, p):
        try:
            d = ask(url, task, "PreToolUse", q)
        except Exception as ex:
            return "deny", f"AgenticKit guard unreachable ({type(ex).__name__}) — the call is held", ""
        hso = d.get("hookSpecificOutput") or {}
        dec = str(hso.get("permissionDecision") or d.get("decision") or "").lower()
        if dec in ("deny", "block"):
            return "deny", str(hso.get("permissionDecisionReason") or d.get("reason") or "blocked by the AgenticKit guard"), ""
        if hso.get("additionalContext"):
            ctx.append(str(hso["additionalContext"]))
    return "allow", "", "\n".join(ctx)


def reply(tool: str, event: str, verdict: str, reason: str, context: str) -> tuple[str, int]:
    """(stdout, exit code) in the tool's own format."""
    if tool == "cursor":
        if verdict == "deny":
            return json.dumps({"permission": "deny", "user_message": reason, "agent_message": reason}), 0
        return json.dumps({"permission": "allow", **({"agent_message": context} if context else {})}), 0
    if tool == "copilot":
        if verdict == "deny":
            return json.dumps({"permissionDecision": "deny", "permissionDecisionReason": reason}), 0
        return "", 0
    if tool == "opencode":   # the kit's plugin reads this and throws (refuses the call) on deny
        return json.dumps({"decision": "deny" if verdict == "deny" else "allow", "reason": reason,
                           **({"context": context} if context else {})}), 0
    # codex (and Claude-compatible tools: Qwen, Kimi Code)
    if verdict == "deny":
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}}), 0
    return "", 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    tool = (argv[0] if argv else "codex").lower()
    event = argv[1] if len(argv) > 1 else "PreToolUse"
    try:
        raw = sys.stdin.read()
        p = json.loads(raw) if raw.strip() else {}
        if not isinstance(p, dict):
            p = {}
    except Exception:
        p = {}
    try:
        verdict, reason, ctx = decide(tool, event, p)
    except Exception as ex:   # never crash open inside a run
        verdict, reason, ctx = ("deny", f"AgenticKit guard error ({type(ex).__name__})", "") if os.environ.get("AGENTICKIT_TASK_ID") else ("allow", "", "")
    out, code = reply(tool, event, verdict, reason, ctx)
    if out:
        sys.stdout.write(out)
    if verdict == "deny":
        sys.stderr.write(reason + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
