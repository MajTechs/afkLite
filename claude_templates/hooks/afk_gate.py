#!/usr/bin/env python3
"""AgenticKit merge gate — Claude Code PreToolUse hook (Bash and PowerShell tools).

1. Parses the real git SUBCOMMAND of every git call in the command (incl. `sh -c` /
   `cmd /c` / `pwsh -Command` wrappers, `git -C <dir>`, and `cd <dir>` prefixes), so
   read-only look-alikes (merge-base, merge-tree, `config ...merge`, `log --merges`, a
   commit message containing "Merge") are no longer gated (UPGRADES §22).
2. Applies the project's git policy, served by the daemon (GET /api/git-policy, from
   `.agentickit/config.yaml` section `git:`), BEFORE asking a human (UPGRADES §31):
     - merge/pull while the target checkout is on a `protected_branches` entry  -> rejected
     - merge/pull in the MAIN checkout while it is not on `integration_branch`  -> rejected
     - push while `allow_push` is false                                         -> rejected
     - main-checkout guard (on when `integration_branch` is set, unless
       `guard_main_checkout: false`): in the main checkout only `checkout`/`switch` TO the
       integration branch, `stash list|show|pop|apply`, `restore --staged`, no
       `reset --hard|--merge|--keep`, no `clean -f`; repo-wide no branch deletion and no
       `worktree remove|prune`                                                  -> rejected
   No `git:` section = no policy (back-compatible behaviour).
3. merge / pull / push that pass the policy register a gate with the daemon and block
   until a human approves (exit 0) or rejects (exit 2).

Fails closed for merge/pull/push when the daemon is unreachable; other git commands pass.

IMPORTANT: Claude Code kills a hook after its own timeout (default 600 s) and then RUNS
the command. Give this hook a `"timeout"` above AGENTICKIT_GATE_TIMEOUT in
.claude/settings.json (the kit template uses 3660) — UPGRADES §29.
"""
import json, os, re, shlex, subprocess, sys, time, urllib.error, urllib.request

DAEMON = os.environ.get("AGENTICKIT_URL", "http://127.0.0.1:7777")
TIMEOUT_S = int(os.environ.get("AGENTICKIT_GATE_TIMEOUT", "3600"))
BUSY_WAIT_S = int(os.environ.get("AGENTICKIT_BUSY_WAIT", "60"))   # §37: wait behind a running merge
GATED = {"merge", "pull", "push"}
GUARDED = {"checkout", "switch", "stash", "reset", "clean", "restore", "branch", "worktree"}
# cheap pre-filter on every Bash/PowerShell call; the structured parse below decides
ROUGH_RE = re.compile(r"\bgit(\.exe)?\b[^\n]*\b(merge|pull|push|checkout|switch|stash|reset|"
                      r"clean|restore|branch|worktree)\b", re.I)
ROUGH_GATED_RE = re.compile(r"\bgit(\.exe)?\b[^\n]*\b(merge|pull|push)\b", re.I)
# v0.80: `gh pr merge` lands a branch without `git merge`; g""it / g\\it spell git past a plain text match
GH_MERGE_RE = re.compile(r"\bgh(\.exe)?\b[^\n]*\bpr\b[^\n]*\bmerge\b", re.I)
_UNQUOTE_RE = re.compile(r"[\"'`^]|\\(?=[A-Za-z])")
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
SHELLS = {"sh", "bash", "zsh", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"}
# heredoc consumers whose body is plain data (git reads stdin only as a message / patch,
# never as commands, e.g. `git commit -F - <<EOF`)
DATA_HEREDOC = {"cat", "tee", "git", "git.exe"}
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def _segments(line: str) -> list[str]:
    """Split one line on && || ; | — but only OUTSIDE quotes (UPGRADES §36: a quoted
    `echo "... | merge | ..."` used to be split into fake commands)."""
    out, buf, q, i = [], [], None, 0
    while i < len(line):
        c = line[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < len(line):
                buf.append(line[i:i + 2]); i += 2; continue
            if c == q:
                q = None
            buf.append(c); i += 1; continue
        if c in ("'", '"'):
            q = c; buf.append(c); i += 1; continue
        two = line[i:i + 2]
        if two in ("&&", "||"):
            out.append("".join(buf)); buf = []; i += 2; continue
        if c in (";", "|"):
            out.append("".join(buf)); buf = []; i += 1; continue
        buf.append(c); i += 1
    out.append("".join(buf))
    return [s.strip() for s in out]


def _strip_heredocs(command: str) -> tuple[str, bool]:
    """Drop heredoc bodies fed to data consumers (cat/tee: commit messages, files) so
    their text is not parsed as commands. Bodies fed to anything else (bash, python, …)
    stay; if such a body mentions git merge/pull/push it is flagged so the caller gates
    conservatively. Returns (command without data bodies, interpreter_body_mentions_git)."""
    lines, kept, risky = command.splitlines(), [], False
    i = 0
    while i < len(lines):
        line = lines[i]
        kept.append(line)
        m = HEREDOC_RE.search(line)
        if not m:
            i += 1
            continue
        tag = m.group(2)
        before = line[:m.start()]
        seg = _segments(before)[-1] if before.strip() else ""
        toks = _split(seg.split("$(")[-1]) if seg else []
        consumer = os.path.basename(toks[0]).lower() if toks else ""
        body, j = [], i + 1
        while j < len(lines) and lines[j].strip() != tag:
            body.append(lines[j]); j += 1
        if consumer not in DATA_HEREDOC:
            kept.extend(body)
            if consumer not in SHELLS and ROUGH_GATED_RE.search("\n".join(body)):
                risky = True
        if j < len(lines):
            kept.append(lines[j])
        i = j + 1
    return "\n".join(kept), risky


def _split(segment: str) -> list[str]:
    # Windows paths: unquoted `D:\Workspace` (PowerShell) would lose its backslashes to
    # POSIX escaping; git accepts forward slashes everywhere, so normalise first.
    segment = segment.replace("\\", "/")
    try:
        return shlex.split(segment, posix=True)
    except ValueError:  # unbalanced quotes (heredoc bodies, PowerShell) -> rough split
        return segment.replace('"', " ").replace("'", " ").split()


def _split_rough(segment: str) -> tuple[list[str], bool]:
    """Like _split but also reports whether shlex succeeded (§40). A clean shlex segment is
    one command, so only its first git token is a real call; a rough segment may hide several."""
    seg = segment.replace("\\", "/")
    try:
        return shlex.split(seg, posix=True), True
    except ValueError:
        return seg.replace('"', " ").replace("'", " ").split(), False


def _command_segments(command: str) -> list[str]:
    """Split the WHOLE command on && || ; | and NEWLINES, with quote state surviving line
    breaks (§40: a multi-line `git commit -m "a\\nb\\nc"` kept a quote open, so the per-line
    splitter read the closing quote as an opening one and swallowed a later `git merge`).
    A backslash-newline is a line continuation."""
    out, buf, q, i, n = [], [], None, 0, len(command)
    while i < n:
        c = command[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n:
                buf.append(command[i:i + 2]); i += 2; continue
            if c == q:
                q = None
            buf.append(c); i += 1; continue
        if c == "\\" and i + 1 < n and command[i + 1] == "\n":
            buf.append(" "); i += 2; continue          # line continuation
        if c in ("'", '"'):
            q = c; buf.append(c); i += 1; continue
        two = command[i:i + 2]
        if two in ("&&", "||"):
            out.append("".join(buf)); buf = []; i += 2; continue
        if c in (";", "|", "\n"):
            out.append("".join(buf)); buf = []; i += 1; continue
        buf.append(c); i += 1
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


def _win_path(p: str, base: str) -> str:
    p = p.strip().strip('"').strip("'")
    m = re.match(r"^/([a-zA-Z])(/.*)?$", p)          # MSYS /d/Workspace -> D:/Workspace
    if m and os.name == "nt":
        p = f"{m.group(1).upper()}:{m.group(2) or '/'}"
    if not os.path.isabs(p):
        p = os.path.join(base, p)
    return os.path.normpath(p)


def git_invocations(command: str, cwd: str) -> list[tuple[str, list[str], str]]:
    """[(subcommand, args, directory)] for every git call. `cd X` persists across the
    segments that follow it; shell wrappers are parsed recursively."""
    out: list[tuple[str, list[str], str]] = []
    cur = cwd or os.getcwd()
    for seg in _command_segments(command):
        toks, clean = _split_rough(seg)
        if not toks:
            continue
        head = os.path.basename(toks[0]).lower()
        if head in ("cd", "set-location", "pushd", "sl") and len(toks) > 1:
            args = [t for t in toks[1:] if not t.startswith("-")] or toks[1:]
            cur = _win_path(args[-1], cur)
            continue
        if head in SHELLS:  # sh -c "git merge ...", cmd /c "...", pwsh -Command "..."
            for i, t in enumerate(toks[1:], 1):
                if t.lower() in ("-c", "/c", "-command", "-lc") and i + 1 < len(toks):
                    out += git_invocations(" ".join(toks[i + 1:]), cur)
                    break
            continue
        # a clean shlex segment is ONE command → its first git token; a rough segment may
        # hide several (§40 rough-split second git), so evaluate every git token there.
        git_at = [i for i, t in enumerate(toks)
                  if os.path.basename(t).lower() in ("git", "git.exe")]
        if clean:
            git_at = git_at[:1]
        for i in git_at:
            d, j = cur, i + 1
            while j < len(toks) and toks[j].startswith("-"):
                opt = toks[j].split("=", 1)[0]
                if opt == "-C" and j + 1 < len(toks):
                    d = _win_path(toks[j + 1], d)
                j += 2 if (opt in GIT_OPTS_WITH_ARG and "=" not in toks[j]) else 1
            if j < len(toks):
                out.append((toks[j].lower(), toks[j + 1:], d))
    return out


def _get(path: str, timeout: float = 5):
    return json.load(urllib.request.urlopen(f"{DAEMON}{path}", timeout=timeout))


def _post(path: str, body: dict, timeout: float = 5):
    req = urllib.request.Request(f"{DAEMON}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def _git(d: str, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", d, *args], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _norm(p: str | None) -> str | None:
    return os.path.normcase(os.path.normpath(p)) if p else None


def _is_main_checkout(d: str, workdir: str) -> bool:
    return bool(workdir) and _norm(_git(d, "rev-parse", "--show-toplevel")) == workdir


def _same_repo(d: str, workdir: str) -> bool:
    """d is the main checkout or one of its worktrees (shared common git dir)."""
    common = _git(d, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return bool(workdir) and _norm(common) == _norm(os.path.join(workdir, ".git"))


def _positional(args: list[str]) -> list[str]:
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
            continue
        if a == "--":
            break
        if a.startswith("-"):
            skip = a in ("-b", "-B", "-c", "-C", "--orphan", "-m", "--message")
            continue
        out.append(a)
    return out


def guard_violation(sub: str, args: list[str], d: str, policy: dict) -> str | None:
    workdir = _norm(policy.get("workdir"))
    target = policy.get("integration_branch")
    if not target or policy.get("guard_main_checkout") is False:
        return None
    flags = {a.split("=", 1)[0] for a in args if a.startswith("-")}
    if sub == "branch" and flags & {"-d", "-D", "--delete", "-m", "-M", "--move"} and _same_repo(d, workdir):
        return "deleting or renaming branches is not allowed for agents; report it instead."
    if sub == "worktree" and args[:1] and args[0] in ("remove", "prune", "move") and _same_repo(d, workdir):
        return "removing/moving worktrees is not allowed for agents; the supervisor cleans up."
    if not _is_main_checkout(d, workdir):
        return None
    where = f"in the main checkout ({policy.get('workdir')})"
    if sub in ("checkout", "switch"):
        pos = _positional(args)
        if "--" in args or flags & {"-b", "-B", "-c", "-C", "--orphan", "--detach", "-f", "--force"} \
                or pos != [target]:
            return (f"`git {sub} {' '.join(args)}` {where} is not allowed: only switching TO the "
                    f"integration branch '{target}' is permitted. Never change branches or discard "
                    f"files here; report and stop.")
    if sub == "stash" and (not args or args[0] not in ("list", "show", "pop", "apply")):
        return (f"`git stash {' '.join(args)}` {where} is not allowed: the main checkout carries "
                f"deliberate uncommitted user changes. Leave them alone; report and stop.")
    if sub == "reset" and flags & {"--hard", "--merge", "--keep"}:
        return f"`git reset {' '.join(args)}` {where} is not allowed."
    if sub == "clean" and any(a.startswith("-") and "f" in a.lstrip("-") for a in args if not a.startswith("--")) \
            or (sub == "clean" and "--force" in flags):
        return f"`git clean {' '.join(args)}` {where} is not allowed."
    if sub == "restore" and "--staged" not in flags and "-S" not in flags:
        return (f"`git restore {' '.join(args)}` {where} would discard working-tree changes; "
                f"not allowed.")
    return None


def gated_violation(sub: str, d: str, policy: dict) -> str | None:
    if sub == "push" and policy.get("allow_push") is False:
        return ("git push is disabled for agents in this project (.agentickit/config.yaml "
                "git.allow_push: false). Report what you would push instead.")
    if sub in ("merge", "pull"):
        br = _git(d, "branch", "--show-current")
        if br is None:
            return None  # unknown repo state -> leave it to the human gate
        if br in set(policy.get("protected_branches") or []):
            return (f"refusing `git {sub}` while {d} is on protected branch '{br}' "
                    f"(git.protected_branches). Never check out or integrate into it.")
        target = policy.get("integration_branch")
        if target and _is_main_checkout(d, _norm(policy.get("workdir"))) and br != target:
            return (f"refusing `git {sub}` in the main checkout: it is on '{br}', but the only "
                    f"integration branch is '{target}' (git.integration_branch). Do NOT switch "
                    f"branches yourself — report this and stop.")
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") not in ("Bash", "PowerShell"):
        return 0
    cmd = (payload.get("tool_input") or {}).get("command", "")
    plain = _UNQUOTE_RE.sub("", cmd)   # v0.80: quotes and escapes inside the word don't hide it
    gh_merge = bool(GH_MERGE_RE.search(plain))
    if not ROUGH_RE.search(cmd) and not ROUGH_RE.search(plain) and not gh_merge:
        return 0
    cwd = payload.get("cwd", "") or os.getcwd()
    parse_cmd, risky_body = _strip_heredocs(cmd)   # §36: data heredocs are not commands
    calls = git_invocations(parse_cmd, cwd)
    gated = [c for c in calls if c[0] in GATED]
    guarded = [c for c in calls if c[0] in GUARDED]
    # stay conservative: unparseable git merge/pull/push text, or an interpreter heredoc
    # (python/node/...) whose body mentions it, still goes to a human
    unparsed_gated = (not calls and bool(ROUGH_GATED_RE.search(_UNQUOTE_RE.sub("", parse_cmd)))) or risky_body or gh_merge
    if not gated and not guarded and not unparsed_gated:
        return 0  # read-only look-alikes only (merge-base, merge-tree, log --merges, ...)

    try:
        policy = _get("/api/git-policy")
    except urllib.error.HTTPError as e:
        policy = {} if e.code == 404 else None   # 404 = older daemon without policy support
    except Exception:
        policy = None
    if policy is None:
        if gated or unparsed_gated:
            print("afk gate: daemon unreachable. Merge/push blocked. "
                  "Start `afk up` or unset the hook.", file=sys.stderr)
            return 2
        return 0

    for sub, args, d in guarded:
        why = guard_violation(sub, args, d, policy)
        if why:
            print(f"afk gate: POLICY REJECTED — {why}", file=sys.stderr)
            return 2
    for sub, _args, d in gated:
        why = gated_violation(sub, d, policy)
        if why:
            print(f"afk gate: POLICY REJECTED `{cmd[:200]}` — {why}", file=sys.stderr)
            return 2
    if not gated and not unparsed_gated:
        return 0  # guarded command that passed the policy: no human gate needed

    # --- protocol 2 (UPGRADES §37): send the parsed git calls + ask the coordinator ---
    merges_payload = [{"sub": s, "args": list(a), "dir": d} for s, a, d in gated]
    started = time.time()

    def request_gate():
        body = json.dumps({"command": cmd, "cwd": cwd, "proto": 2, "started": started,
                           "merges": merges_payload, "unparsed": bool(unparsed_gated),
                           "session": payload.get("session_id", "")}).encode()
        req = urllib.request.Request(f"{DAEMON}/api/gates", data=body,
                                     headers={"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req, timeout=15))

    try:
        resp = request_gate()
    except Exception as e:
        print(f"afk gate: daemon unreachable ({e}). Merge blocked. "
              f"Start `afk up` or unset the hook.", file=sys.stderr)
        return 2

    # busy: another merge holds this checkout — wait up to AGENTICKIT_BUSY_WAIT, then re-ask.
    busy_deadline = time.time() + BUSY_WAIT_S
    while resp.get("status") == "busy":
        if time.time() >= busy_deadline:
            bw = resp.get("busy_with") or {}
            print(f"MERGE BUSY: another merge ({bw.get('ticket','?')}) is running in "
                  f"{bw.get('dir','this checkout')}. Wait 2 minutes and run the same command again.",
                  file=sys.stderr)
            return 2
        time.sleep(4)
        try:
            resp = request_gate()
        except Exception:
            time.sleep(4)

    if resp.get("status") == "approved":
        return 0

    gid = resp.get("id")
    epoch = resp.get("epoch")
    pass_at = resp.get("pass_at") or (started + TIMEOUT_S)
    pass_checked = False
    deadline = time.time() + TIMEOUT_S
    while time.time() < deadline:
        # ~20 s before Claude Code kills this hook, ask the daemon to claim or withdraw.
        if not pass_checked and time.time() >= (pass_at - 20):
            pass_checked = True
            try:
                pc = _post(f"/api/gates/{gid}/pass-check", {})
                if pc.get("status") == "busy":
                    bw = pc.get("busy_with") or {}
                    print(f"MERGE BUSY: another merge ({bw.get('ticket','?')}) is running. "
                          f"Wait 2 minutes and run the same command again.", file=sys.stderr)
                    return 2
                if pc.get("status") == "approved":
                    return 0
            except Exception:
                pass
        try:
            st = _get(f"/api/gates/{gid}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                print(f"afk gate: gate {gid} is gone (the AgenticKit daemon restarted?). "
                      f"Run the same command again.", file=sys.stderr)
                return 2
            time.sleep(4); continue
        except Exception:
            time.sleep(5); continue
        if epoch and st.get("epoch") and st["epoch"] != epoch:
            print(f"afk gate: gate {gid} is gone (the AgenticKit daemon restarted?). "
                  f"Run the same command again.", file=sys.stderr)
            return 2
        if st["status"] == "approved":
            return 0
        if st["status"] in ("rejected", "withdrawn"):
            print(f"afk gate: {st['status']} `{cmd}`."
                  + (f" Reason: {st.get('message','')}" if st.get("message") else ""),
                  file=sys.stderr)
            return 2
        time.sleep(4)
    print("afk gate: approval timed out. Merge blocked.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
