"""Path-triggered security pass + weekly audit (UPGRADES §51).

Core (used by the done-gate §43 and the merge pipeline §49):
  glob_to_regex / match_globs / changed_paths / required / ledger_security_pass
Audit (used by the scheduler): audit_prompt, AuditState helpers.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from datetime import datetime, timedelta, timezone
from pathlib import Path

_GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0"}


def glob_to_regex(glob: str) -> re.Pattern:
    """Anchored, case-insensitive. `**` crosses directory separators; `*` and `?` do not."""
    g = glob.strip().replace("\\", "/")
    out = ["(?i)^"]
    i = 0
    while i < len(g):
        c = g[i]
        if c == "*":
            if g[i:i + 2] == "**":
                # `**/` or `**` — cross directories
                if g[i:i + 3] == "**/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c in ".+()[]{}^$|":
            out.append("\\" + c)
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def match_globs(path: str, globs: list[str]) -> bool:
    p = (path or "").replace("\\", "/")
    for g in globs or []:
        if glob_to_regex(g).match(p):
            return True
    return False


def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess | None:
    env = {**os.environ, **_GIT_ENV}
    try:
        # v0.80.74 utf-8, never the console code page: on Windows a diff with a curly quote or non-Latin text could not be
        # decoded as cp1252, the output came back as None and the done-gate crashed the run (seen in the benchmark)
        return _bounded(["git", "-C", str(cwd)] + args, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=20, env=env)
    except Exception:
        return None


def changed_paths(worktree: Path, base_ref: str, head: str = "HEAD") -> list[str]:
    """Files changed between the merge-base of base_ref..head and head (the branch's own
    diff against the integration branch)."""
    mb = _git(["merge-base", base_ref, head], worktree)
    base = mb.stdout.strip() if (mb and mb.returncode == 0 and (mb.stdout or "").strip()) else base_ref
    r = _git(["diff", "--name-only", f"{base}..{head}"], worktree)
    if r is None or r.returncode != 0:
        return []
    return [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]


def required(worktree: Path, base_ref: str, globs: list[str], head: str = "HEAD") -> tuple[bool, list[str]]:
    """(required?, matched paths). Without globs, security is always required (True, [])."""
    if not globs:
        return True, []
    changed = changed_paths(worktree, base_ref, head)
    try:   # v0.80.70 the built-in list matches by name ("token", "session"…): the kit's own files are not the project's code
        from .config_file import DEFAULT_SECURITY_GLOBS as _dg
        if list(globs) == _dg:
            changed = [p for p in changed if not p.startswith((".agentickit/", ".agentickit-scratch/", ".brain/", ".claude/"))]
    except Exception:
        pass
    matched = [p for p in changed if match_globs(p, globs)]
    return (bool(matched), matched)


# v0.80.73 what the changed CODE does, not what its files are called. Each pattern is something a security review exists
# for; deliberately few and specific (a plain network call or a hash is not on the list: it would send most tickets back
# to a security session). Added lines only; the kit's own folders are skipped.
CODE_SIGNS: list[tuple[str, re.Pattern]] = [
    ("runs a shell command", re.compile(r"\bos\.system\(|\bsubprocess\.\w+\(|shell\s*=\s*True|\bexec\.Command(?:Context)?\(|child_process|"
                                        r"Runtime\.getRuntime\(\)\.exec|ProcessStartInfo|\bpopen\(|Start-Process\b", re.I)),
    ("runs code from data", re.compile(r"(?<![\w.])eval\(|(?<![\w.])exec\((?!ute)|new Function\(|pickle\.loads?\(|yaml\.load\((?![^)]*Safe)|"
                                       r"\bunserialize\(|ObjectInputStream|BinaryFormatter|Marshal\.load|__import__\(")),
    ("builds SQL from strings", re.compile(r"""(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^"'`\n]*["'`]\s*(?:\+|%\s*\(|%\s*\w|\.format\()|"""
                                           r"""f["'](?:SELECT|INSERT|UPDATE|DELETE)\b[^"'\n]*\{|Sprintf\(\s*["'`](?:SELECT|INSERT|UPDATE|DELETE)\b|"""
                                           r"""`(?:SELECT|INSERT|UPDATE|DELETE)\b[^`\n]*\$\{""", re.I)),
    ("writes raw HTML", re.compile(r"\.innerHTML\s*=|dangerouslySetInnerHTML|\bv-html\b|document\.write\(|template\.HTML\(|\|\s*safe\b|html_safe\b")),
    ("turns off a safety check", re.compile(r"InsecureSkipVerify\s*:\s*true|verify\s*=\s*False|rejectUnauthorized\s*:\s*false|"
                                            r"Access-Control-Allow-Origin[\"']?\s*[,:]\s*[\"']\*|csrf_exempt|--no-verify|chmod\s+(?:-R\s+)?0?777|0o?777\b", re.I)),
    ("handles a secret or a token", re.compile(r"\b(?:api[_-]?key|secret[_-]?key|private[_-]?key|access[_-]?token|client[_-]?secret|passw(?:or)?d)\b\s*[:=]|"
                                               r"Authorization[\"'\]]*\s*[:,=]|\bBearer\s|\bjwt\.(?:sign|encode|decode|verify)", re.I)),
    ("deletes outside a fixed path", re.compile(r"shutil\.rmtree\(|os\.RemoveAll\(|\brm\s+-rf?\s+[\"'$]|fs\.rm(?:Sync)?\([^)]*recursive", re.I)),
]
DEP_FILES = re.compile(r"(?:^|/)(?:package\.json|go\.mod|requirements[\w.-]*\.txt|pyproject\.toml|Pipfile|Cargo\.toml|pom\.xml|"
                       r"build\.gradle(?:\.kts)?|Gemfile|composer\.json|[^/]+\.csproj|packages\.config)$", re.I)
_DEP_LINE = re.compile(r"""^\+\s*(?:["'][@\w./-]+["']\s*:\s*["'][\^~<>=\d*]|[\w.-]+\s*(?:==|>=|~=)\s*\d|[\w./-]+\s+v\d+\.\d|"""
                       r"""<PackageReference|<dependency>|gem\s+["']|implementation\s*[\("']|[\w-]+\s*=\s*(?:["']\d|\{\s*version))""")
_KIT_OWN = (".agentickit/", ".agentickit-scratch/", ".brain/", ".claude/")
_TEXTY = re.compile(r"\.(?:md|mdx|txt|rst|adoc|json|lock|svg|csv|snap)$", re.I)


def code_signs(worktree: Path, base_ref: str, head: str = "HEAD", limit: int = 4) -> list[str]:
    """v0.80.73 why this diff needs a security review although no path or ticket word asked for one: e.g.
    `runs a shell command (src/run.py)`, `adds a dependency (go.mod)`. [] = nothing found. No model."""
    mb = _git(["merge-base", base_ref, head], worktree)
    base = mb.stdout.strip() if (mb and mb.returncode == 0 and (mb.stdout or "").strip()) else base_ref
    r = _git(["diff", "--unified=0", "--no-color", f"{base}..{head}"], worktree)
    if r is None or r.returncode != 0 or not r.stdout:
        return []
    found: dict[str, str] = {}
    path, skip = "", True
    for ln in r.stdout.splitlines():
        if ln.startswith("+++ "):
            path = ln[6:] if ln.startswith("+++ b/") else ""
            skip = (not path) or path.startswith(_KIT_OWN)
            continue
        if skip or not ln.startswith("+") or ln.startswith("+++"):
            continue
        if DEP_FILES.search(path):
            if "adds a dependency" not in found and _DEP_LINE.match(ln):
                found["adds a dependency"] = path
            continue
        if _TEXTY.search(path) or len(ln) > 2000:
            continue
        body = ln[1:]
        if body.lstrip().startswith(("#", "//", "*", "--")):
            continue
        for label, pat in CODE_SIGNS:
            if label not in found and pat.search(body):
                found[label] = path
    return [f"{k} ({v})" for k, v in list(found.items())[:limit]]


SWEEP = "security-sweep"


def sweep_note_merge(workdir: Path, audit: dict, ticket: str = "") -> int:
    """v0.80.73 one more kit merge the periodic security pass hasn't read. Returns how many are waiting."""
    p = Path(workdir) / audit["state"]
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    st["merges_since"] = int(st.get("merges_since") or 0) + 1
    st["merged_tickets"] = (list(st.get("merged_tickets") or []) + ([ticket] if ticket else []))[-50:]
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st, indent=2), encoding="utf-8")
    except OSError:
        pass
    return st["merges_since"]


def sweep_due(workdir: Path, audit: dict, every: int) -> bool:
    if every <= 0:
        return False
    try:
        st = json.loads((Path(workdir) / audit["state"]).read_text(encoding="utf-8"))
    except Exception:
        return False
    import time as _t
    running = bool(st.get("sweep_running")) and _t.time() - float(st.get("sweep_started") or 0) < 7200   # a lost run frees it
    return int(st.get("merges_since") or 0) >= every and not running


def sweep_mark(workdir: Path, audit: dict, running: bool, done: bool = False) -> None:
    p = Path(workdir) / audit["state"]
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        st = {}
    import time as _t
    st["sweep_running"] = bool(running)
    if running:
        st["sweep_started"] = _t.time()
        st["merges_since"] = 0
        st["merged_tickets"] = []
    try:
        p.write_text(json.dumps(st, indent=2), encoding="utf-8")
    except OSError:
        pass


_PASS_RE = re.compile(r"\b(pass|passed|ok|approved|clean)\b", re.I)


def ledger_security_pass(ledger_text: str, commit: str) -> bool:
    """True when a ledger line names a `security` stage with a PASS verdict and the commit
    (first 7+ chars) appears in the line."""
    short = (commit or "").strip()[:12]
    if not short:
        return False
    for line in (ledger_text or "").splitlines():
        low = line.lower()
        if "security" in low and _PASS_RE.search(line) and (short[:7] in line or commit in line):
            return True
    return False


def ledger_stage_pass(ledger_text: str, stage_prefix: str, commit: str) -> bool:
    """True when a ledger line names a stage starting with `stage_prefix` (e.g. 'review',
    which matches 'review+acceptance'), a PASS verdict, and the commit's short hash."""
    short = (commit or "").strip()[:12]
    if not short:
        return False
    pre = stage_prefix.lower()
    for line in (ledger_text or "").splitlines():
        low = line.lower()
        if pre in low and _PASS_RE.search(line) and (short[:7] in line or commit in line):
            return True
    return False


# --- weekly audit (§51) ---

def audit_prompt(workdir: Path, audit: dict, globs: list[str], integration: str,
                 full: bool, last_commit: str = "", sweep: bool = False, tag: str = "") -> str:
    """Build the read-only audit prompt. Scope = the diff since the last audited commit ∩
    surface_globs (or every tracked file matching the globs when full)."""
    surface = audit.get("surface_globs") or globs
    report_dir = audit.get("report_dir", ".brain/security-audits")
    ledger = audit.get("ledger", ".brain/security-audits/{date}.md")
    date = datetime.now().strftime("%Y-%m-%d") + (tag or "")
    if sweep:   # v0.80.73 the pass after every N merges: everything those merges changed, whatever the files are called
        scope_desc = (f"everything that changed on `{integration}` since {last_commit or 'the last pass'} "
                      f"(`git diff {last_commit or integration + '~10'}..{integration}` — read the diff first, open files only "
                      "where the diff isn't enough). Per-ticket security reviews ran only for tickets that touched "
                      "sensitive paths or code; this pass is for what they did not see.")
    elif full:
        scope_desc = ("EVERY tracked file matching the security globs (full sweep):\n  "
                      + "\n  ".join(surface + (audit.get("full_globs") or [])))
    else:
        base = last_commit or "the commit from 7 days ago"
        scope_desc = (f"files changed since {base} on `{integration}` that match the security "
                      f"globs:\n  " + "\n  ".join(surface))
    return (
        f"# {'Security pass over the last merges' if sweep else 'Weekly security audit'} ({date})\n\n"
        f"READ-ONLY. Do not edit, commit or merge. Review the following scope for security "
        f"issues (input validation, memory safety, injection, auth, secrets, unsafe FFI):\n\n"
        f"{scope_desc}\n\n"
        f"## Report\n"
        f"- Write findings to `{report_dir}/{date}.md` with severity tags "
        f"[BLOCKER]/[MAJOR]/[MINOR]/[INFO].\n"
        f"- For each actionable finding add one line `NEEDS HUMAN: [SEV] <finding> (<file:line>)` "
        f"to `{ledger.replace('{date}', date)}`.\n"
        f"- End with a RESULT block (RESULT: COMPLETE, SUMMARY: <count by severity>).\n"
    )


def default_last_commit(worktree: Path, integration: str, days: int = 7) -> str:
    """The integration commit ~`days` ago (first-run audit baseline)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    r = _git(["rev-list", "-1", f"--before={since}", integration], worktree)
    if r and r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    return ""
