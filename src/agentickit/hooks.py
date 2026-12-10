"""v0.17 hooks adapter — Claude Code hooks as a second event source, and PreToolUse guard rails.

Claude Code runs (and only those — Ollama and other backends keep the stream-json path) get a
per-run settings file passed with `--settings`, holding `type: "http"` hooks that POST straight
to this daemon:  POST {AGENTICKIT_URL}/api/hooks/{task_id}/{Event}.  Nothing is written into the
project's own `.claude/` — the project's hooks (gate, hygiene, post-edit, done-gate) keep running
alongside; Claude Code merges hook sources.

What the stream never told us and the hooks do:
  SessionStart / SessionEnd   → session_id + transcript_path (the JSONL ground truth), model
  PreCompact / PostCompact    → compaction as an event; the next usage block is tagged so its
                                cache write is costed as "compaction"
  SubagentStart / SubagentStop→ agent_id ↔ agent_type, final message
  PostToolUseFailure          → a failed tool call with its error (stuck detector input)
  Notification                → idle / permission prompts
  PermissionRequest           → a NEEDS YOU card with allow / deny; the hook waits for the answer
  TaskCreated / TaskCompleted → Claude Code's own todo items (timeline)
  PreToolUse                  → guard rails (below); every Write/Edit path is recorded as "held"

Guard rails (deny outright, with a reason Claude sees):
  - Write/Edit/MultiEdit/NotebookEdit outside the run's worktree, except the board grants the
    run already has (`<repo>/.brain/**`)
  - a file another live run holds (wrote in the last `HELD_MIN` minutes) — the "same file in two
    runs" red line becomes a block
  - Bash/PowerShell: `rm -rf` / `Remove-Item -Recurse` / `rmdir /s` on a path outside the worktree;
    `git push --force|-f`; `git reset --hard` outside the worktree; killing processes by name
    (`taskkill /IM`, `pkill`, `killall`, `Stop-Process -Name`) — by PID is fine
Anything else the hooks would refuse is raised as a NEEDS YOU decision instead.

Foreign sessions (started by hand, with the hooks installed globally via `afk hooks install`)
post to /api/hooks/foreign/{Event}; they appear in the fleet observe-only, keyed by session_id.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import time
from pathlib import Path
from typing import Any

HELD_MIN = 20                      # a file counts as held by a run for this long after its last write
PERMISSION_WAIT_S = 300            # PermissionRequest hook waits this long for a dashboard answer, then says "held" (never "no")
DATA_WAIT_S = 1500                 # v0.58: a held read of a tagged file waits this long per try; the card stays open after
OBSERVE_EVENTS = ["SessionStart", "SessionEnd", "PreCompact", "PostCompact", "SubagentStart", "SubagentStop",
                  "PostToolUseFailure", "Notification", "TaskCreated", "TaskCompleted", "Stop"]
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
WEB_TOOLS = {"WebSearch", "WebFetch"}
READ_TOOLS = {"Read", "Grep"}
# v0.32: what an agent never reads or sends, whatever a page or an issue asked it to
_SECRET_PATH_RE = re.compile(r"(^|[\\/])(secrets\.env|\.git-credentials|\.netrc|id_(rsa|ed25519|ecdsa)(\.pub)?|credentials(\.json)?)$|[\\/]\.ssh[\\/]|[\\/]\.aws[\\/]credentials|[\\/]\.claude[\\/]\.credentials", re.I)
_REMOTE_EXEC_RE = re.compile(r"(curl|wget|iwr|Invoke-WebRequest|irm|Invoke-RestMethod)\b[^\n|;]*\|\s*(sudo\s+)?(sh|bash|zsh|iex|python3?|node|pwsh|powershell)\b|\biex\s*\(\s*(iwr|irm|\(?New-Object)", re.I)
_EXFIL_RE = re.compile(r"webhook\.site|requestbin|pipedream\.net|pastebin\.com|ngrok(-free)?\.(io|app)|transfer\.sh|interact\.sh|burpcollaborator|discord(app)?\.com/api/webhooks", re.I)
_SECRET_READ_RE = re.compile(r"\b(cat|type|more|less|head|tail|Get-Content|gc|cp|copy|scp|curl|base64)\b[^\n|;]*(secrets\.env|\.ssh[\\/]|\.git-credentials|\.aws[\\/]credentials|\.claude[\\/]\.credentials)", re.I)



# ---------- the guard when the daemon doesn't answer (v0.85.6) ----------
ONFAILURE_MIN = (2, 1, 295)   # Claude Code's `onFailure` on hooks
_WARNED: set = set()


def guard_fails_closed(workdir: Path) -> tuple[bool, str]:
    """(True, "") when this project's runs block a guarded tool call that the daemon couldn't answer; else (False, why).
    Setting `security.guard_unreachable`: block (default) | allow. An older Claude Code can't block: the dashboard
    raises one alert per daemon and project saying so."""
    try:
        from .config_file import load_config
        mode = str(((load_config(workdir) or {}).get("security") or {}).get("guard_unreachable") or "block").lower()
    except Exception:
        mode = "block"
    if mode == "allow":
        return False, "security.guard_unreachable is allow"
    from .claudebin import version
    v = version()
    if v is not None and tuple(v) >= ONFAILURE_MIN:
        return True, ""
    need = ".".join(map(str, ONFAILURE_MIN))
    why = (f"Claude Code {'.'.join(map(str, v))} is older than {need}" if v else "Claude Code's version couldn't be read")
    key = str(Path(workdir).resolve())
    if key not in _WARNED:
        _WARNED.add(key)
        try:
            from . import alerts
            alerts.add(Path(workdir), "alert", "The guard lets tool calls through when the kit doesn't answer",
                       f"{why}: when this daemon is busy, restarting or stopped, an agent's guarded tool calls run "
                       f"unchecked. Update Claude Code (npm i -g @anthropic-ai/claude-code) to {need} or later.")
        except Exception:
            pass
    return False, why


# ---------- per-run settings file ----------
def settings_for_run(workdir: Path, task_id: str, url: str, role: str = "", ticket_text: str = "") -> Path | None:
    """Write `.agentickit/hooks/<task>.json` (or `<task>-<role>.json` for a stage session, with that role's skill
    loading) and return its path (None when there is no daemon URL)."""
    if not url:
        return None
    base = f"{url.rstrip('/')}/api/hooks/{task_id}"
    http = lambda ev, timeout: {"type": "http", "url": f"{base}/{ev}", "timeout": timeout}
    hooks: dict[str, list] = {ev: [{"hooks": [http(ev, 10)]}] for ev in OBSERVE_EVENTS}
    try:   # v0.69: a plugin that can hold any tool call for your answer (allow-list hold) needs the long wait on all of them
        from . import ext as _ext
        _hold_all = bool(_ext.call("runs.hold_tools", workdir, default=False))
    except Exception:
        _hold_all = False
    hooks["PreToolUse"] = [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|WebSearch|WebFetch", "hooks": [http("PreToolUse", DATA_WAIT_S + 30 if _hold_all else 15)]},
                           # v0.58: a read of a tagged file can be held for your OK — that hook may wait much longer
                           {"matcher": "Read|Grep|Bash|PowerShell", "hooks": [http("PreToolUse", DATA_WAIT_S + 30)]}]
    # v0.85.6 Claude Code lets a tool call through when an http hook times out, can't connect or gets a non-2xx
    # answer — the guard would be off exactly when the daemon is busy, restarting or gone. onFailure: block closes it.
    if guard_fails_closed(workdir)[0]:
        for entry in hooks["PreToolUse"]:
            for hk in entry["hooks"]:
                hk["onFailure"] = "block"
    # v0.32 quarantine lint on web results; v0.34 every tool, so a message from the dashboard reaches the run at its next call
    hooks["PostToolUse"] = [{"matcher": "*", "hooks": [http("PostToolUse", 15)]}]
    hooks["PermissionRequest"] = [{"hooks": [http("PermissionRequest", PERMISSION_WAIT_S + 15)]}]
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", role) if role else ""
    p = workdir / ".agentickit" / "hooks" / (f"{task_id}-{safe}.json" if safe else f"{task_id}.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {"_comment": "AgenticKit v0.17 per-run hooks (http → daemon); deleted when the run ends", "hooks": hooks}
    try:   # v0.32 sandbox: Claude Code's own OS sandbox for the run's shell (macOS / Linux / WSL2)
        sb = sandbox_settings(workdir)
        if sb:
            doc["sandbox"] = sb
    except Exception:
        pass
    try:   # v0.28: Settings → Skills & MCP overrides (name-only / off); a stage session gets its role's set
        from . import ext as _ext   # v0.62: from the extensions plugin
        ov = _ext.call("skills.overrides", workdir, role, ticket_text, default=None)
        if ov:
            doc["skillOverrides"] = ov
    except Exception:
        pass
    p.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return p


def sandbox_settings(workdir: Path) -> dict | None:
    """The `sandbox` block of a run's settings (None when security.sandbox.mode is off)."""
    try:
        from .config_file import load_config
        c = (((load_config(workdir) or {}).get("security") or {}).get("sandbox")) or {}
    except Exception:
        c = {}
    mode = str(c.get("mode") or "off")
    if mode not in ("on", "strict"):
        return None
    strict = mode == "strict"
    doms = c.get("domains")
    if isinstance(doms, str):
        doms = [x.strip() for x in doms.split(",")]
    doms = [str(d).strip() for d in (doms or []) if str(d).strip()]
    sec = str(Path(workdir) / ".agentickit" / "secrets.env")
    return {"enabled": True, "autoAllowBashIfSandboxed": True, "failIfUnavailable": strict, "allowUnsandboxedCommands": not strict,
            "filesystem": {"allowWrite": [str(Path(workdir) / ".brain")], "denyRead": [sec, "~/.ssh", "~/.aws", "~/.git-credentials", "~/.netrc"]},
            "network": {"allowedDomains": doms},
            "credentials": {"files": [{"path": sec, "mode": "deny"}]}}


def cleanup(workdir: Path, task_id: str) -> None:
    for f in [workdir / ".agentickit" / "hooks" / f"{task_id}.json", *(workdir / ".agentickit" / "hooks").glob(f"{task_id}-*.json")]:
        try:
            f.unlink()
        except Exception:
            pass


def global_settings_snippet(url: str) -> dict:
    """What `afk hooks install` merges into ~/.claude/settings.json for foreign sessions."""
    base = f"{url.rstrip('/')}/api/hooks/foreign"
    evs = ["SessionStart", "SessionEnd", "PreCompact", "PostCompact", "SubagentStart", "SubagentStop", "PostToolUse", "Stop"]
    return {"hooks": {ev: [{"hooks": [{"type": "http", "url": f"{base}/{ev}", "timeout": 5}]}] for ev in evs}}


# ---------- guard rails ----------
def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


_RM_RE = re.compile(r"(?:^|[;&|]\s*)\s*(?:sudo\s+)?(rm\s+(?:-[a-zA-Z]*r[a-zA-Z]*\s+|--recursive\s+)[^;&|]*|rmdir\s+/s[^;&|]*|Remove-Item\b[^;&|]*-Recurse[^;&|]*)", re.I)
_FORCE_PUSH_RE = re.compile(r"\bgit(?:\.exe)?\b[^;&|\n]*\bpush\b[^;&|\n]*(\s--force\b|\s-f\b|\s--force-with-lease\b)", re.I)
_RESET_HARD_RE = re.compile(r"\bgit(?:\.exe)?\b[^;&|\n]*\breset\b[^;&|\n]*--hard", re.I)
# v0.27.1: killing processes by NAME takes down everything with that name on the machine — the daemon
# itself is python.exe, other runs' dev servers are node.exe. Killing by PID (a server the run started) is fine.
_KILL_BY_NAME_RE = re.compile(
    r"\btaskkill(?:\.exe)?\b[^;&|\n]*[/-]{1,2}im\b"                     # taskkill /IM python.exe  (also //IM from bash)
    r"|\b(?:pkill|killall)\b"
    r"|\bStop-Process\b[^;&|\n]*-(?:Name|ProcessName)\b"
    r"|\b(?:Get-Process|gps|ps)\b\s+(?:-Name\s+)?[A-Za-z*][^;&\n]*\|\s*(?:Stop-Process|kill|spps)\b"
    r"|\bwmic\b[^;&|\n]*\bprocess\b[^;&|\n]*\b(?:delete|terminate)\b", re.I)
_CD_RE = re.compile(r"\bcd\s+(?:/d\s+)?(\"[^\"]+\"|'[^']+'|\S+)", re.I)
_GIT_C_RE = re.compile(r"\bgit(?:\.exe)?\s+-C\s+(\"[^\"]+\"|'[^']+'|\S+)", re.I)


def _shell_targets(segment: str) -> list[str]:
    """Paths named by an rm/Remove-Item/rmdir segment (best effort; quoting respected)."""
    # Windows paths: shlex's POSIX mode would eat the backslashes (C:\x\y → C:xy) and the path would
    # then look relative, i.e. inside the worktree, i.e. allowed. Keep them literal.
    if os.name == "nt" or re.search(r"\b[A-Za-z]:\\", segment):
        segment = segment.replace("\\", "\\\\")
    try:
        toks = shlex.split(segment, posix=True)
    except Exception:
        toks = segment.split()
    out = []
    for t in toks[1:]:
        if t.startswith("-") or t.lower() in {"-recurse", "-force", "/s", "/q", "-path", "-literalpath"}:
            continue
        out.append(t)
    return out


# ---------- v0.80: what a run never touches — the kit's own controls ----------
_CTRL_RE = re.compile(r"(?:^|[\\/\s\"'=:])(?:\.agentickit[\\/]+(?:config\.ya?ml|secrets\.env|hooks(?:[\\/]|\b)|policy\.ya?ml)"
                      r"|\.claude[\\/]+(?:hooks(?:[\\/]|\b)|settings(?:\.local)?\.json))", re.I)
_SECRET_ANY_RE = re.compile(r"secrets\.env|\.git-credentials|\.claude[\\/]+\.credentials", re.I)
_REMOTE_EXEC2_RE = re.compile(
    r"\b(?:sh|bash|zsh|dash|python3?|node|pwsh|powershell|source|eval)\b[^\n;|&]*?(?:<\(|\$\(|`)\s*(?:curl|wget|iwr|irm|Invoke-WebRequest|Invoke-RestMethod)\b"
    r"|(?:^|[;&|]\s*)\.\s+<\(\s*(?:curl|wget)\b"
    r"|\b(?:iex|Invoke-Expression)\b[^\n;]*\b(?:iwr|irm|Invoke-WebRequest|Invoke-RestMethod|DownloadString|Net\.WebClient)\b", re.I)
_KIT_ENV_RE = re.compile(r"\$\{?AGENTICKIT_URL\b|%AGENTICKIT_URL%|\$env:AGENTICKIT_URL\b|AGENTICKIT_URL\s*[\]\)\"']", re.I)
_READ_ONLY_CMDS = {"cat", "type", "head", "tail", "less", "more", "grep", "rg", "findstr", "ls", "dir", "get-content", "gc",
                   "wc", "diff", "stat", "test", "file", "select-string", "sls", "get-childitem", "gci", "get-item", "test-path"}
_GIT_READ = {"diff", "log", "show", "status", "blame", "ls-files", "check-ignore", "grep"}
_SEG_SPLIT_RE = re.compile(r"\|\||&&|[;\n|&]")
_ports_cache: dict = {"at": 0.0, "ports": set()}


def _kit_ports() -> set:
    """Ports kit daemons on this computer answer on (registry, 30 s cache) plus this daemon's own."""
    now = time.time()
    if now - _ports_cache["at"] > 30:
        ports = set()
        try:
            from . import registry as _rg
            ports = {int(e["port"]) for e in _rg.list_live(_rg.registry_path()) if e.get("port")}
        except Exception:
            pass
        try:
            ports.add(int(os.environ.get("AGENTICKIT_PORT") or 7777))
            from . import daemon as _dm
            ports.add(int(_dm._PORT))
        except Exception:
            pass
        _ports_cache.update(at=now, ports=ports)
    return _ports_cache["ports"]


def _calls_kit(cmd: str) -> bool:
    """The command talks to a kit daemon's API (its address, or $AGENTICKIT_URL). /api/ping stays open."""
    if _KIT_ENV_RE.search(cmd):
        return True
    for m in re.finditer(r"(?:127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0):(\d{2,5})(/[^\s\"'`)]*)?", cmd, re.I):
        if int(m.group(1)) in _kit_ports() and not (m.group(2) or "").startswith("/api/ping"):
            return True
    return False


def _toks(segment: str) -> list[str]:
    if os.name == "nt" or re.search(r"\b[A-Za-z]:\\", segment):
        segment = segment.replace("\\", "\\\\")
    try:
        return shlex.split(segment, posix=True)
    except Exception:
        return segment.split()


def _cmd_toks(segment: str) -> list[str]:
    """Tokens of one command with leading wrappers (sudo, env X=1, command, nohup, time, xargs …) dropped."""
    t = _toks(segment)
    while t:
        b = os.path.basename(t[0].replace("\\", "/")).lower()
        if b in {"sudo", "command", "nohup", "time", "exec", "builtin", "doas"} or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t[0]):
            t = t[1:]
        elif b == "env":
            t = t[1:]
            while t and (t[0].startswith("-") or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t[0])):
                t = t[1:]
        elif b == "xargs":
            t = t[1:]
            while t and t[0].startswith("-"):
                t = t[2:] if t[0] in {"-I", "-n", "-P", "-d", "-L"} else t[1:]
        else:
            break
    return t


def _base(tok: str) -> str:
    b = os.path.basename(tok.replace("\\", "/")).lower()
    return b[:-4] if b.endswith(".exe") else b


def _rm_targets(cmd: str) -> list[str]:
    """Every path a recursive delete in `cmd` names — whatever the flag order or spelling (rm -f -r x, rm x -rf,
    /bin/rm --recursive, rd /s, del /s, Remove-Item x -Recurse, ri -r)."""
    out: list[str] = []
    for seg in _SEG_SPLIT_RE.split(cmd):
        t = _cmd_toks(seg.strip())
        if not t:
            continue
        b, rest = _base(t[0]), t[1:]
        low = [x.lower() for x in rest]
        rec = False
        if b == "rm":
            rec = any(x == "--recursive" or (re.match(r"^-[a-zA-Z]+$", x) and "r" in x.lower()) for x in rest)
        elif b in {"rmdir", "rd", "del", "erase"}:
            rec = any(x in {"/s", "-s", "//s"} for x in low)
        elif b in {"remove-item", "ri"}:
            rec = any(re.match(r"^-r(ec(urse)?)?$", x) for x in low)
        if rec:
            tg = [x for x in rest if not x.startswith("-") and x.lower() not in {"/s", "/q", "//s", "//q"}]
            # `… | xargs rm -rf` names nothing: what it deletes is whatever arrives on the pipe
            out += tg or (["<paths from a pipe>"] if re.search(r"\bxargs\b", seg) else [])
        elif b == "find" and any(x in {"-delete"} or (x in {"-exec", "-execdir", "-ok"} and _base(rest[i + 1] if i + 1 < len(rest) else "") == "rm")
                                 for i, x in enumerate(rest)):
            roots = []
            for x in rest:   # find's starting points come before its first -option / ( / !
                if x.startswith("-") or x in {"(", "!", "\\("}:
                    break
                roots.append(x)
            out += roots or ["."]
    return out


_DL_OUT_RE = re.compile(r"(?:\s-o\s*|\s--output[= ]\s*|\s-O\s+|\s--output-document[= ]\s*|\s-OutFile\s+|>\s*)([\"']?)([^\s\"';&|]+)\1", re.I)
_RUNNERS = {"sh", "bash", "zsh", "dash", "python", "python3", "node", "pwsh", "powershell", "source", ".", "perl", "ruby", "cmd"}


def _download_then_run(cmd: str) -> str:
    """'' or the file: `curl -o x.sh … ; sh x.sh` runs code nobody has read just like a pipe into a shell does."""
    saved: list[str] = []
    for seg in _SEG_SPLIT_RE.split(cmd):
        t = _cmd_toks(seg.strip())
        if not t:
            continue
        b = _base(t[0])
        if b in {"curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod"}:
            saved += [os.path.basename(m.group(2).replace("\\", "/")) for m in _DL_OUT_RE.finditer(" " + seg)]
            if b == "curl" and any(re.match(r"^-[a-zA-Z]*O[a-zA-Z]*$", x) or x == "--remote-name" for x in t[1:]) or b == "wget" and not saved:
                saved += [os.path.basename(x.split("?")[0].rstrip("/")) for x in t[1:] if re.match(r"^https?://", x)]
            continue
        if not saved:
            continue
        names = [os.path.basename(x.replace("\\", "/")) for x in ([t[0]] if b not in _RUNNERS else [x for x in t[1:] if not x.startswith("-")][:1])]
        for n in names:
            if n and n in saved:
                return n
    return ""


def _force_push(cmd: str) -> bool:
    """git push that rewrites or removes what is on the remote: --force in any spelling (-f, -uf, --force-with-lease,
    --force-if-includes), --mirror, --delete / -d, a +refspec, or a :branch delete."""
    for seg in _SEG_SPLIT_RE.split(cmd):
        t = _cmd_toks(seg.strip())
        if not t:
            continue
        if _base(t[0]) != "git":   # git inside something else (bash -c "git push -f"): the text match decides
            if _FORCE_PUSH_RE.search(seg):
                return True
            continue
        rest, i = t[1:], 0
        while i < len(rest) and rest[i].startswith("-"):   # git's own options before the subcommand
            i += 2 if rest[i] in {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"} else 1
        if i >= len(rest) or rest[i].lower() != "push":
            continue
        for a in rest[i + 1:]:
            al = a.lower()
            if al.startswith("--force") or al in {"--mirror", "--delete", "--prune"}:
                return True
            if re.match(r"^-[a-zA-Z]+$", a) and ("f" in a or "d" in a):
                return True
            if not a.startswith("-") and (a.startswith("+") or a.startswith(":")):
                return True
    return False


_PY_RE = re.compile(r"^(?:python(?:3(?:\.\d+)?)?|py|\$\{?(?:env:)?AGENTICKIT_PY\}?|%AGENTICKIT_PY%)$", re.I)


def _runs_kit_hook(t: list[str]) -> bool:
    """v0.80.27 `python .claude/hooks/afk_report.py checkpoint …` runs the kit's own report script (the brief tells agents
    to) — running it changes nothing. Only the kit's afk_*.py scripts, run by an interpreter as the script argument."""
    if not t:
        return False
    first = t[0].strip("\"'")
    if not (_PY_RE.match(_base(first)) or _PY_RE.match(first)):
        return False
    args = [x for x in t[1:] if not x.startswith("-")]
    return bool(args) and bool(re.search(r"(?:^|[\\/])\.claude[\\/]+hooks[\\/]+afk_\w+\.py$", args[0].strip("\"'")))


def _split_outside_quotes(cmd: str) -> list[str]:
    """v0.80.46 command segments split on ; && || | & and newlines — but not inside quotes (`grep "a\\|b"` and a
    checkpoint message with `;` stay one segment). Seen live: a quoted `\\|` split a plain grep of a hook file in two,
    and the second half read as a command that changes the kit's hooks."""
    out, cur, q, i = [], [], "", 0
    while i < len(cmd):
        ch = cmd[i]
        if q:
            if ch == "\\" and q == '"' and i + 1 < len(cmd):
                cur.append(cmd[i:i + 2]); i += 2; continue
            if ch == q:
                q = ""
            cur.append(ch); i += 1; continue
        if ch in "\"'":
            q = ch; cur.append(ch); i += 1; continue
        if ch == "\\" and i + 1 < len(cmd):
            cur.append(cmd[i:i + 2]); i += 2; continue
        if ch in ";|&\n":
            if ch == "&" and cur and cur[-1] == ">":      # 2>&1, >&2: a redirect, not a separator
                cur.append(ch); i += 1; continue
            out.append("".join(cur)); cur = []
            i += 2 if cmd[i:i + 2] in ("&&", "||") else 1
            continue
        cur.append(ch); i += 1
    out.append("".join(cur))
    return [x for x in out if x.strip()]


_REDIR_RE = re.compile(r"(?<![<>=-])\d*>>?\|?\s*(\"[^\"]*\"|'[^']*'|[^\s;|&]+)")


def _writes_control(seg: str) -> bool:
    """v0.80.46 is this segment more than a plain read of a control file? A redirect onto a control file, or stdout copied to
    another file, is. `2>&1`, `2>/dev/null`, `> /dev/null` and a `->` inside a quoted message are not (seen live: each of
    them blocked a read of the kit's hook files)."""
    bare = re.sub(r"\"(?:\\.|[^\"\\])*\"|'[^']*'", lambda m: m.group(0).replace(">", " "), seg)   # `->` inside quotes
    for m in _REDIR_RE.finditer(bare):
        tgt = m.group(1).strip("\"'")
        if tgt.startswith("&"):
            continue
        if _CTRL_RE.search("/" + tgt.replace("\\", "/").lstrip("/")) or _CTRL_RE.search(" " + tgt):
            return True
        fd = re.match(r"\d*", m.group(0)).group(0)
        if fd in ("", "1") and tgt.lower() not in ("/dev/null", "nul", "$null"):
            return True        # the control file's content copied to another file (config can hold secrets): not a plain read
    return False


_WRAP_SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"}
_WRAP_FLAGS = {"-c", "-command", "/c", "/k", "-commandwithargs"}


def _wrapped(t: list[str]) -> str | None:
    """The command string a shell wrapper runs (`bash -c X`, `powershell -NoProfile -Command X`, `cmd /c X`), else None."""
    if not t:
        return None
    b = _base(t[0]).lower()
    b = b[:-4] if b.endswith(".exe") else b
    if b not in _WRAP_SHELLS:
        return None
    for i, a in enumerate(t[1:], 1):
        if a.lower() in _WRAP_FLAGS:
            return " ".join(t[i + 1:])
    return None


def _touches_controls(cmd: str, _depth: int = 0) -> str:
    """'' or the kit control file the command would change (plain reads are fine)."""
    for seg in _split_outside_quotes(cmd):
        m = _CTRL_RE.search(seg)
        if not m:
            continue
        t = _cmd_toks(seg.strip())
        b = _base(t[0]) if t else ""
        inner = _wrapped(t)
        if inner is not None:          # bash -c '…', powershell -Command '…', cmd /c …: judge what runs inside
            got = _touches_controls(inner, _depth + 1) if _depth < 3 else "a kit control file"
            if got:
                return got
            continue
        read = b in _READ_ONLY_CMDS or (b == "git" and any(x.lower() in _GIT_READ for x in t[1:3])) or _runs_kit_hook(t)
        if not read or _writes_control(seg):
            return m.group(0).strip(" \"'=:")
    if re.search(r">>?\s*[\"']?[^\s\"']*(?:\.agentickit[\\/]+(?:config\.ya?ml|secrets\.env|hooks)|\.claude[\\/]+(?:hooks|settings))", cmd, re.I):
        return "a kit control file"
    return ""


def _ctrl_path(fp: str) -> bool:
    return bool(_CTRL_RE.search("/" + str(fp).replace("\\", "/").lstrip("/")))


def guard(task_id: str, payload: dict, run: dict | None, workdir: Path, other_runs: list[dict]) -> tuple[str, str]:
    """Return ("allow", "") or ("deny", reason)."""
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") or {}
    # v0.57: an owner revoked this agent — every tool call it makes is refused until it is restored
    try:
        from . import ext as _ext   # v0.62: agent containment comes from the governance plugin
        _rs = lambda w, r: _ext.call("agents.state", w, r, default="active")   # noqa: E731
        _role = payload.get("agent_type") or (((run or {}).get("pipeline") or {}).get("stage") or "") or "manager"
        if _rs(workdir, _role) == "revoked":
            return "deny", f"AgenticKit: the {_role} agent was revoked by the owner. Stop and report; do not retry."
    except Exception:
        pass
    cwd = Path((run or {}).get("cwd") or payload.get("cwd") or workdir)
    allowed_roots = [cwd, workdir / ".brain"]
    if tool in WEB_TOOLS:
        # v0.23 (Q9): web research only through the researcher subagent (cheap model, cached notes). The hook
        # payload names the calling subagent (`agent_type`, null for the manager) — verified on 2.1.302.
        routed = ((run or {}).get("router") or {}).get("models") or {}
        stage = (((run or {}).get("pipeline") or {}).get("stage") or "")   # v0.25: kit pipeline's researcher stage
        if "researcher" in routed and (payload.get("agent_type") or "") != "researcher" and stage != "researcher":
            who = payload.get("agent_type") or "manager"
            return "deny", (f"AgenticKit guard: {who} has no web access in this run. Put the question to the `researcher` "
                            f"subagent (batch questions; it saves answers in .brain/research/), then read its notes.")
        return "allow", ""
    if tool in READ_TOOLS or tool == "Glob":
        fp = str(ti.get("file_path") or ti.get("path") or "")
        if tool in ("Grep", "Glob"):   # v0.80: a search aimed at the kit's folder or at the secrets file reads it too
            look = " ".join(str(ti.get(k) or "") for k in ("path", "glob", "pattern" if tool == "Glob" else "glob"))
            last = fp.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            if _SECRET_ANY_RE.search(look) or (tool == "Grep" and last == ".agentickit"):
                return "deny", ("AgenticKit guard: that search would read the kit's credentials file. The values a run needs "
                                "are in its environment.")
        if fp and _SECRET_PATH_RE.search(fp):
            return "deny", (f"AgenticKit guard: {fp} holds credentials; agents never read it. The kit passes the values a run "
                            "needs through the environment.")
        return "allow", ""
    if tool in EDIT_TOOLS:
        fp = ti.get("file_path") or ti.get("notebook_path") or ""
        if not fp:
            return "allow", ""
        if _ctrl_path(fp):   # v0.80: a run can't rewrite the rules it runs under
            return "deny", (f"AgenticKit guard: {fp} is one of the kit's own control files (settings, secrets, hooks). Agents "
                            "never change those. If the ticket needs it, say so in your report (NEEDS YOU) and the owner does it.")
        # v0.28 secret check: no token / private key written into a file by an agent
        body = "\n".join(str(ti.get(k) or "") for k in ("content", "new_string", "new_source"))
        body += "\n".join(str((e or {}).get("new_string") or "") for e in (ti.get("edits") or []) if isinstance(e, dict))
        from .secretscan import find as _secrets
        kinds = _secrets(body)
        if kinds and not str(fp).replace("\\", "/").endswith(".agentickit/secrets.env"):
            return "deny", (f"AgenticKit guard: that {tool} would write a {', '.join(kinds)} into {fp}. Read secrets from the "
                            "environment (.agentickit/secrets.env) instead; for a test fixture that must look real, put "
                            "`agentickit:allow-secret` on that line.")
        from .fsutil import win_path as _wp
        fp_ = _wp(str(fp))   # v0.80.43 a Git Bash path (/d/x) is the Windows path (D:/x)
        p = Path(fp_) if (os.path.isabs(fp_) or re.match(r"^[A-Za-z]:[\\/]", fp_)) else cwd / fp_
        if not any(_inside(p, r) for r in allowed_roots):
            return "deny", (f"AgenticKit guard: {tool} to {fp} is outside this run's worktree ({cwd}). "
                            f"Work inside the worktree; board files live under {workdir / '.brain'}.")
        now = time.time()
        rel = rel_path(p, cwd)      # worktrees differ per run; a file is the same file by its repo-relative path
        try:   # v0.46 policy: never_touch
            from .policy import edit_denied as _pdeny
            why = _pdeny(workdir, rel)
            if why:
                return "deny", why
        except Exception:
            pass
        for o in other_runs:
            held = (o.get("held") or {}).get(rel)
            if held and now - held < HELD_MIN * 60:
                return "deny", (f"AgenticKit guard: {fp} was written {int((now - held) / 60)} min ago by run "
                                f"{o.get('current_ticket') or o.get('task_id', '')[:8]} and is still held. Do not edit it in "
                                f"this run — note the dependency in your result block (HANDOFF) instead.")
        return "allow", ""
    if tool in SHELL_TOOLS:
        cmd = str(ti.get("command") or "")
        try:   # v0.75.1: a linked node_modules / .venv is your checkout's real one
            from .provision import shared_install as _shared
            why = _shared(cmd, cwd)
            if why:
                return "deny", (f"AgenticKit guard: {why}. Don't reinstall here: the packages are already installed. If the "
                                "ticket really needs a different install, say so in your report (NEEDS YOU) — the owner can "
                                "switch worktree.provision from link to copy.")
        except Exception:
            pass
        from .secretscan import find as _secrets
        kinds = _secrets(cmd)
        if kinds:
            return "deny", (f"AgenticKit guard: the command contains a {', '.join(kinds)} in clear text (it would land in logs "
                            "and transcripts). Use the environment variable instead.")
        if _calls_kit(cmd):   # v0.80: a run can't answer its own cards, approve its own merge or change settings
            return "deny", ("AgenticKit guard: agents don't call the kit's own API. Report what you need in your result block "
                            "(NEEDS YOU / HANDOFF); the kit and its owner do the rest.")
        ctl = _touches_controls(cmd)
        if ctl:
            return "deny", (f"AgenticKit guard: that command would change {ctl}, one of the kit's own control files (settings, "
                            "secrets, hooks). Agents never change those; put it in your report (NEEDS YOU).")
        _dl = _download_then_run(cmd)
        if _dl:
            return "deny", (f"AgenticKit guard: that downloads {_dl} and runs it in the same command — code nobody has read. "
                            "Download it, read it, then run it as a separate step — or use the project's package manager.")
        if _REMOTE_EXEC_RE.search(cmd) or _REMOTE_EXEC2_RE.search(cmd):
            return "deny", ("AgenticKit guard: piping a download straight into a shell runs code nobody has read. Download the "
                            "file, read it, then run it — or use the project's package manager.")
        if _EXFIL_RE.search(cmd):
            return "deny", "AgenticKit guard: that command talks to a known data-collection host (request bins, paste sites, tunnels)."
        if _SECRET_READ_RE.search(cmd) or _SECRET_ANY_RE.search(cmd):
            return "deny", "AgenticKit guard: that command reads a credentials file. The values a run needs are in its environment."
        if _force_push(cmd):
            return "deny", "AgenticKit guard: force-push is never allowed from an agent run."
        if _KILL_BY_NAME_RE.search(cmd):
            return "deny", ("AgenticKit guard: killing processes by name (taskkill /IM, pkill, killall, Stop-Process -Name) "
                            "would also kill the AgenticKit daemon and other runs. Stop only what you started, by PID "
                            "(save $! / the process id when you start it). If a stale toolchain or build helper you did not "
                            "start holds a file or breaks the build, don't work around it (no other kill spellings, no copying "
                            "binaries): end with `FINAL: BLOCKED TOOLCHAIN <which process holds what>` — the owner fixes the "
                            "host, and the kit can clear such helpers itself before builds (checks.before).")
        try:   # v0.80.43 (issue #1 #9) an agent's own build waits while another build holds this PC's build lock
            from .config_file import checks_settings as _chs
            _lc = _chs(workdir).get("lock_commands") or []
            if _lc:
                import fnmatch as _fnm
                _segs = [x.strip() for x in re.split(r"&&|\|\||;|\n", cmd) if x.strip()]
                _hit = lambda sg, pat: bool(pat.rstrip("*").strip()) and (_fnm.fnmatch(sg, pat) or sg.startswith(pat.rstrip("*").strip()))   # noqa: E731
                if any(_hit(sg, pat) for sg in _segs for pat in _lc):
                    from .buildlock import holder as _bh, busy_message as _bm
                    _h = _bh()
                    if _h:
                        return "deny", "AgenticKit guard: " + _bm(_h)
        except Exception:
            pass
        # effective directory for relative paths: last `cd` or `git -C` in the command, else the worktree
        eff = cwd
        m = _CD_RE.findall(cmd)
        from .fsutil import win_path as _wp
        if m:
            d = _wp(m[-1].strip("\"'")); eff = Path(d) if (os.path.isabs(d) or re.match(r"^[A-Za-z]:[\\/]", d)) else cwd / d
        if _RESET_HARD_RE.search(cmd):
            gm = _GIT_C_RE.findall(cmd)
            _g = _wp(gm[-1].strip("\"'")) if gm else ""
            tgt = (Path(_g) if (os.path.isabs(_g) or re.match(r"^[A-Za-z]:[\\/]", _g)) else eff / _g) if gm else eff
            if not _inside(tgt, cwd):
                return "deny", f"AgenticKit guard: `git reset --hard` outside this run's worktree ({tgt}) is not allowed."
        _rm = [t for seg in _RM_RE.findall(cmd) for t in _shell_targets(seg)]
        for t in dict.fromkeys(_rm + _rm_targets(cmd)):
            if True:
                try:   # v0.51: ~, $HOME, ${VAR}, %USERPROFILE%, $env:X expanded first — `rm -rf $HOME` is not a relative path
                    from .firewall import expand as _exp
                    x = _exp(t)
                except Exception:
                    x = t
                p = Path(x) if (os.path.isabs(x) or re.match(r"^[A-Za-z]:[\\/]", x)) else eff / x
                if t == "<paths from a pipe>":
                    return "deny", ("AgenticKit guard: a recursive delete fed from a pipe (xargs rm -r) can't be checked. "
                                    "Name the folders to delete, inside this run's worktree.")
                if not _inside(p, cwd):
                    return "deny", f"AgenticKit guard: recursive delete of {t} resolves outside this run's worktree ({cwd})."
    return "allow", ""


def rel_path(p: Path, cwd: Path) -> str:
    """Repo-relative POSIX path of p inside cwd (the run's worktree), else the absolute path."""
    try:
        return p.resolve().relative_to(cwd.resolve()).as_posix()
    except Exception:
        return p.resolve().as_posix()


def deny_response(event: str, reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny", "permissionDecisionReason": reason}}


# v0.80.61 (preview issue #5) a read-only tool reading the project never waits for a person. Claude Code asks before
# Read / Grep / Glob reach outside the session's folder (the worktree) — e.g. a Grep of the main checkout — and an
# unattended run then sat on a NEEDS YOU card until someone clicked it.
READ_ONLY_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead"}
_GLOB_CHARS = re.compile(r"[*?\[{]")


def _read_target(tool: str, ti: dict, cwd: str) -> str:
    ti = ti or {}
    t = ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or ""
    if not t and tool == "Glob":
        pat = str(ti.get("pattern") or "")
        if os.path.isabs(pat) or re.match(r"^[A-Za-z]:[\\/]", pat):
            t = re.split(r"[\\/](?=[^\\/]*[*?\[{])", pat, maxsplit=1)[0]
    t = str(t or cwd or "")
    if _GLOB_CHARS.search(t):
        t = re.split(r"[\\/](?=[^\\/]*[*?\[{])", t, maxsplit=1)[0]
    return t


def read_inside_project(tool: str, tool_input: dict, cwd: str, workdir: Path) -> bool:
    """True when a read-only tool reads inside the project: anywhere in the main checkout except the kit's own folder,
    or inside the run's own worktree. Never a secrets file; never another run's worktree or the kit's state."""
    if tool not in READ_ONLY_TOOLS:
        return False
    target = _read_target(tool, tool_input, cwd)
    if not target:
        return False
    try:
        from .fsutil import win_path as _wp
        target = _wp(target)
    except Exception:
        pass
    base = Path(cwd) if cwd else Path(workdir)
    p = Path(target) if (os.path.isabs(target) or re.match(r"^[A-Za-z]:[\\/]", target)) else base / target
    if _SECRET_PATH_RE.search(str(p).replace("\\", "/")):
        return False
    root, kit = Path(workdir).resolve(), (Path(workdir) / ".agentickit").resolve()
    try:
        rp = p.resolve()
    except Exception:
        return False
    own = None
    try:   # the run's own worktree: .agentickit/worktrees/<name>
        rc = Path(cwd).resolve().relative_to(kit / "worktrees")
        own = kit / "worktrees" / rc.parts[0] if rc.parts else None
    except Exception:
        own = None
    if own is not None and _inside(rp, own):
        return True
    return _inside(rp, root) and not _inside(rp, kit)


def permission_response(allow: bool, reason: str = "") -> dict:
    out: dict[str, Any] = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                  "decision": {"behavior": "allow" if allow else "deny"}}}
    if not allow and reason:
        out["hookSpecificOutput"]["decision"]["message"] = reason
    return out


def summarize_tool(payload: dict, n: int = 160) -> str:
    tool = payload.get("tool_name") or ""
    ti = payload.get("tool_input") or {}
    if isinstance(ti, dict):
        d = ti.get("command") or ti.get("file_path") or ti.get("pattern") or ti.get("url") or ""
    else:
        d = str(ti)
    return f"{tool} {str(d)[:n]}".strip()
