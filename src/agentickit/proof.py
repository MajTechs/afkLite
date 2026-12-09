"""v0.80.75 proof: a ticket proves its own tests, with no model call.

Two checks, both run by the kit on throwaway copies of the branch (never in the ticket's worktree):

contract  The coder's first commit holds only the tests for the ticket's acceptance items (message `contract: …`).
          The kit runs the project's test checks at that commit: they must be RED there (the tests catch the behaviour
          that isn't built yet). Without a contract commit the branch's test files are put on the base commit and run
          there (fail-first). Green there = the tests don't test the ticket. The pipeline's own checks already prove
          they are green at the end.
mutation  The kit changes one operator at a time in the lines the ticket added outside its tests (`==` → `!=`,
          `<` → `>=`, `&&` → `||`, `true` → `false` …) and runs the test checks. A change the tests don't notice
          (a surviving mutant) is a test gap: the ticket's tests would pass with that bug in the code.

The findings go back to the coder's own session once (lean pipeline); what is still weak after that is an amber
`proof` row at the merge gate. Settings: `proof.contract`, `proof.mutation` (on | off), `proof.mutants` (most
changes tried, 6), `proof.minutes` (time budget for the mutation run, 10), `proof.checks` (names of the pre-merge
checks that are "the tests"; default: the ones that look like tests, else all).
"""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

DEFAULTS = {"contract": "on", "mutation": "on", "mutants": 6, "minutes": 10, "checks": [], "narrow": "on",
            "rule_after": 3}
# v0.80.76 error-check lines (`if err != nil`) are left alone: flipping them was most of the surviving mutants on Go
# tickets, and a test for every error branch is rarely what the ticket is about — it sent every ticket back once
SKIP_LINE_RE = re.compile(r"\berr\w*\s*[!=]=\s*nil\b|\bis\s+(?:not\s+)?None\b|[!=]==?\s*(?:null|undefined)\b")

CONTRACT_RE = re.compile(r"^\s*contract\s*:", re.I)
TEST_CMD_RE = re.compile(r"\b(test|tests|pytest|jest|vitest|mocha|ctest|spec|rspec|phpunit|unittest)\b", re.I)
CODE_EXT = {".go", ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".kt", ".cs", ".rs", ".c", ".cc",
            ".cpp", ".h", ".hpp", ".swift", ".rb", ".php", ".scala", ".dart"}
COMMENT_RE = re.compile(r"^\s*(//|#|\*|/\*|--|<!--)")
STRING_RE = re.compile(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|`[^`]*`")
# (name, pattern, replacement). Patterns are tried on the line with strings masked out; each match is one mutant.
OPS = [
    ("== → !=", re.compile(r"(?<![=!<>])==(?!=)"), "!="),
    ("!= → ==", re.compile(r"!=(?!=)"), "=="),
    ("=== → !==", re.compile(r"==="), "!=="),
    ("!== → ===", re.compile(r"!=="), "==="),
    ("<= → >", re.compile(r"(?<![<=])<=(?!=)"), ">"),
    (">= → <", re.compile(r"(?<![>=])>=(?!=)"), "<"),
    ("< → >=", re.compile(r"(?<=[\w)\]\s])<(?=\s*[\w(\-])(?![<=-])"), ">="),
    ("> → <=", re.compile(r"(?<=[\w)\]\s])(?<![-=])>(?=\s*[\w(\-])(?![>=])"), "<="),
    ("&& → ||", re.compile(r"&&"), "||"),
    ("|| → &&", re.compile(r"\|\|"), "&&"),
    ("and → or", re.compile(r"(?<=\s)and(?=\s)"), "or"),
    ("or → and", re.compile(r"(?<=\s)or(?=\s)"), "and"),
    ("true → false", re.compile(r"\btrue\b"), "false"),
    ("false → true", re.compile(r"\bfalse\b"), "true"),
    ("True → False", re.compile(r"\bTrue\b"), "False"),
    ("False → True", re.compile(r"\bFalse\b"), "True"),
    (" + → - ", re.compile(r"(?<=\w|\)) \+ (?=[\w(])"), " - "),
    (" - → + ", re.compile(r"(?<=\w|\)) - (?=[\w(])"), " + "),
]
# generics / type parameters / templates: `<` / `>` there is not a comparison
_ANGLE_SKIP = re.compile(r"\w<\w|<\w+>|template\s*<|List<|Map<|Set<|Vec<|Option<|Result<|func\s*\[|\bimport\b|#include")


def settings(workdir) -> dict:
    try:
        from .config_file import load_config
        c = (load_config(Path(workdir)) or {}).get("proof") or {}
    except Exception:
        c = {}
    out = {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}
    for k in ("contract", "mutation", "narrow"):
        v = out[k]
        out[k] = "on" if v is True else ("off" if v is False else str(v or "off").lower())
    try:
        out["rule_after"] = max(2, int(out["rule_after"]))
    except (TypeError, ValueError):
        out["rule_after"] = DEFAULTS["rule_after"]
    try:
        out["mutants"] = max(0, min(30, int(out["mutants"])))
    except (TypeError, ValueError):
        out["mutants"] = DEFAULTS["mutants"]
    try:
        out["minutes"] = max(1.0, float(out["minutes"]))
    except (TypeError, ValueError):
        out["minutes"] = float(DEFAULTS["minutes"])
    return out


def is_test_path(path: str) -> bool:
    from .testguard import TEST_PATH
    return bool(TEST_PATH.search(path.replace("\\", "/")))


def _git(cwd, *args, timeout=60) -> tuple[int, str]:
    from .mergetest import _git as g
    rc, out, err = g(cwd, *args, timeout=timeout)
    return rc, out if rc == 0 else (err or out)


# ---------------------------------------------------------------- briefs (what the coder is told)

def contract_brief() -> str:
    return ("\n## Contract first (the kit checks it)\nBefore any implementation, write the tests that prove the ticket's "
            "acceptance items — at least one per item, each named after the behaviour it proves — and commit them ALONE "
            "with a message starting `contract:` (only test files in that commit). The kit runs the tests at that commit "
            "and expects them to FAIL there: they prove the behaviour is missing. Then implement until they pass. Don't "
            "weaken those tests later; if one was genuinely wrong, fix it and say why in your summary.\n")


def mutation_brief() -> str:
    return ("\n## The kit tests your tests\nAfter your commit the kit flips operators in the lines you added (`==`/`!=`, "
            "`<`/`>=`, `&&`/`||`, `true`/`false` …) and runs the tests. Every flip your tests don't catch comes back to you "
            "as a test to add. Assert on results and edge cases, not only that the code runs.\n")


# ---------------------------------------------------------------- which checks are "the tests"

def test_entries(workdir, entries: list[dict]) -> list[dict]:
    names = [str(n) for n in (settings(workdir).get("checks") or [])]
    if names:
        return [e for e in entries if e.get("name") in names]
    t = [e for e in entries if TEST_CMD_RE.search(f"{e.get('name', '')} {e.get('cmd', '')}")]
    return t or list(entries)


GO_ALL_RE = re.compile(r"(\bgo\s+test\b[^\n]*?)\s\./\.\.\.(?=\s|$)")


def narrow(workdir, entries: list[dict], files: list[str]) -> list[dict]:
    """v0.80.76 the test entries limited to the packages `files` live in, where the kit knows how (`go test ./...` →
    `go test ./a ./b`). Any other command runs whole. `proof.narrow: off` keeps every run whole."""
    if settings(workdir).get("narrow") != "on":
        return entries
    dirs = sorted({("./" + str(Path(f).parent).replace("\\", "/")).rstrip("/.") or "." for f in files if f.endswith(".go")})
    if not dirs:
        return entries
    out = []
    for e in entries:
        cmd = str(e.get("cmd") or "")
        if GO_ALL_RE.search(cmd):
            e = {**e, "cmd": GO_ALL_RE.sub(lambda m: m.group(1) + " " + " ".join(dirs), cmd, count=1)}
        out.append(e)
    return out


# ---------------------------------------------------------------- contract

def find_contract(cwd, base: str, head: str) -> dict:
    """The first commit on base..head whose message starts with `contract:` — {sha, files, code_files} or {}."""
    rc, out = _git(cwd, "log", "--reverse", "--format=%H%x09%s", f"{base}..{head}")
    if rc != 0:
        return {}
    for ln in out.splitlines():
        sha, _, subj = ln.partition("\t")
        if CONTRACT_RE.match(subj):
            rc2, files = _git(cwd, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
            fl = [f for f in files.splitlines() if f.strip()]
            return {"sha": sha, "subject": subj, "files": fl,
                    "code_files": [f for f in fl if not is_test_path(f) and Path(f).suffix in CODE_EXT]}
    return {}


def contract_weakened(cwd, contract: dict, head: str) -> list[str]:
    """Contract test files that lost lines after the contract commit (tests edited to pass)."""
    tf = [f for f in contract.get("files") or [] if is_test_path(f)]
    if not tf:
        return []
    rc, out = _git(cwd, "diff", "--numstat", f"{contract['sha']}..{head}", "--", *tf)
    hit = []
    for ln in out.splitlines():
        p = ln.split("\t")
        if len(p) == 3 and p[1].isdigit() and int(p[1]) > 0:
            hit.append(f"{p[2]} (-{p[1]} lines)")
    return hit


# ---------------------------------------------------------------- mutation

def _mask(line: str) -> str:
    return STRING_RE.sub(lambda m: "\x00" * len(m.group(0)), line)


def candidates(line: str) -> list[tuple[str, int, int, str]]:
    """Every (op name, start, end, replacement) for one source line; strings and comments are left alone."""
    if not line.strip() or COMMENT_RE.match(line) or SKIP_LINE_RE.search(_mask(line)):
        return []
    m = _mask(line)
    cut = len(m)
    for tok in ("//", " #"):
        i = m.find(tok)
        if i >= 0:
            cut = min(cut, i)
    m = m[:cut]
    out = []
    taken: set[int] = set()
    for name, rx, rep in OPS:
        if name.startswith(("< ", "> ", "<= ", ">= ")) and _ANGLE_SKIP.search(m):
            continue
        for mt in rx.finditer(m):
            if mt.start() in taken:
                continue
            taken.update(range(mt.start(), mt.end()))
            out.append((name, mt.start(), mt.end(), rep))
    return out


def added_lines(cwd, base: str, head: str) -> list[tuple[str, int, str]]:
    """(path, line number at head, text) of lines the branch added in source files (not tests)."""
    rc, out = _git(cwd, "diff", "-U0", "--no-color", f"{base}..{head}", "--", ".", ":(exclude).brain", ":(exclude).agentickit*")
    if rc != 0:
        return []
    res, path, ln = [], "", 0
    for line in out.splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip()
            path = p[2:] if p.startswith("b/") else ("" if p == "/dev/null" else p)
            continue
        if line.startswith("@@"):
            mm = re.search(r"\+(\d+)", line)
            ln = int(mm.group(1)) if mm else 0
            continue
        if line.startswith("+") and not line.startswith("+++"):
            if path and Path(path).suffix in CODE_EXT and not is_test_path(path):
                res.append((path, ln, line[1:]))
            ln += 1
    return res


def plan(lines: list[tuple[str, int, str]], n: int) -> list[dict]:
    """Up to n mutants spread over files, then lines (one per line first, round-robin by file), deterministic."""
    by_file: dict[str, list[list[dict]]] = {}
    for path, ln, text in lines:
        ms = [{"file": path, "line": ln, "op": name, "start": s, "end": e, "rep": rep, "orig": text.strip()[:160]}
              for name, s, e, rep in candidates(text)]
        if ms:
            by_file.setdefault(path, []).append(ms)
    out: list[dict] = []
    files = sorted(by_file)
    depth = 0   # pass 0 takes the first mutant of each line, pass 1 the second …
    while len(out) < n:
        added = False
        for li in range(max((len(v) for v in by_file.values()), default=0)):
            for f in files:
                lines_f = by_file[f]
                if li < len(lines_f) and depth < len(lines_f[li]):
                    out.append(lines_f[li][depth])
                    added = True
                    if len(out) >= n:
                        return out
        if not added:
            break
        depth += 1
    return out


_STAMP = [0.0]


def _touch(p: Path) -> None:
    """A new, strictly later mtime on every write: caches keyed on (mtime, size) — Python's .pyc is one — would
    otherwise run an earlier mutant of the same size written in the same second."""
    import os
    t = max(time.time(), _STAMP[0] + 2.0)
    _STAMP[0] = t
    try:
        os.utime(p, (t, t))
    except OSError:
        pass


def apply_mutant(root: Path, m: dict) -> str | None:
    """Write the mutant into the file at `root`; returns the original text to restore, or None when the line moved."""
    p = Path(root) / m["file"]
    try:
        raw = p.read_bytes()
    except OSError:
        return None
    text = raw.decode("utf-8", errors="surrogateescape")
    lines = text.split("\n")
    i = m["line"] - 1
    if not (0 <= i < len(lines)) or lines[i].rstrip("\r").strip()[:160] != m["orig"]:
        return None
    ln = lines[i]
    lines[i] = ln[:m["start"]] + m["rep"] + ln[m["end"]:]
    p.write_bytes("\n".join(lines).encode("utf-8", errors="surrogateescape"))
    _touch(p)
    return text


def restore(root: Path, m: dict, text: str) -> None:
    p = Path(root) / m["file"]
    p.write_bytes(text.encode("utf-8", errors="surrogateescape"))
    _touch(p)


# ---------------------------------------------------------------- running tests on a throwaway copy

class Tree:
    """A shared clone of the repo at `sha` with the ticket worktree's local setup (env files copied, dependency folders
    linked), removed on exit. Same mechanism as the merged-result test (mergetest.py)."""

    def __init__(self, workdir, src_worktree, sha: str, tag: str):
        self.workdir, self.src, self.sha = Path(workdir), Path(src_worktree), sha
        self.path = self.workdir / ".agentickit" / "proof" / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', tag)[:40]}-{sha[:10]}"
        self.notes: list[str] = []

    def __enter__(self):
        from .mergetest import _cleanup, _git as g, _setup
        if self.path.exists():
            _cleanup(self.workdir, self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rc, _, err = g(self.workdir, "clone", "--quiet", "--shared", "--no-checkout", str(self.workdir), str(self.path), timeout=300)
        if rc == 0:
            rc, _, err = g(self.path, "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", self.sha, timeout=300)
        if rc != 0:
            raise RuntimeError(f"could not make the throwaway copy: {err.strip()[:200]}")
        self.notes = _setup(self.workdir, self.src if self.src.is_dir() else None, self.path)
        return self

    def __exit__(self, *exc):
        from .mergetest import _cleanup
        try:
            _cleanup(self.workdir, self.path)
        except Exception:
            pass
        return False


async def run_tests(workdir, root: Path, entries: list[dict], ticket: str, tag: str,
                    tail_chars: int = 600) -> tuple[bool, list[dict]]:
    """Run the test entries in `root`; (all green, items). Stops at the first red one."""
    from .checks import ChecksRunner
    cr = ChecksRunner(None, Path(workdir))
    items = []
    for e in entries:
        own = e.get("env") if isinstance(e.get("env"), dict) else {}
        e = {**e, "env": {"PYTHONDONTWRITEBYTECODE": "1", **own}}   # no stale .pyc between mutants
        r = await cr._run_entry(e, {"workdir": str(workdir), "worktree": str(root), "ticket": ticket, "epic": ticket,
                                    "branch": "", "task_id": f"proof-{tag}"})
        items.append({"name": e.get("name"), "ok": bool(r.get("ok")), "summary": r.get("summary", ""),
                      "seconds": r.get("seconds", 0), "tail": (r.get("tail") or "")[-tail_chars:]})
        try:
            lp = Path(r.get("log") or "")
            if lp.is_file():
                lp.unlink()
        except OSError:
            pass
        if not r.get("ok"):
            return False, items
    return True, items


def added_tests(cwd, base: str, head: str) -> list[str]:
    rc, out = _git(cwd, "diff", "--name-only", "--diff-filter=AM", f"{base}..{head}")
    return [f for f in out.splitlines() if f.strip() and is_test_path(f)] if rc == 0 else []


def contract_check(workdir, cwd, base: str, head: str, ticket: str, entries: list[dict]) -> dict:
    """Blocking. Do the ticket's tests fail on the code before the change? {state: ok | green | none | skip | error,
    via: contract | fail-first, detail}. With a `contract:` commit the tests run at that commit; without one, the
    branch's test files are put on the base commit and run there (fail-first). Red there = the tests prove the change."""
    c = find_contract(cwd, base, head)
    files = added_tests(cwd, base, head)
    tests = narrow(workdir, test_entries(workdir, entries), files)
    out = {"via": "contract" if c else "fail-first", "files": files}
    if c:
        out["sha"] = c["sha"]
        if c["code_files"]:
            out["note"] = f"the contract commit also changes code: {', '.join(c['code_files'][:4])}"
    if not files:
        return {**out, "state": "none", "detail": "the ticket adds or changes no test files"}
    if not tests:
        return {**out, "state": "skip", "detail": "no test command to run (add a pre-merge check)"}
    at = c["sha"] if c else base
    try:
        with Tree(workdir, cwd, at, f"{ticket}-contract") as t:
            if not c:
                from .mergetest import _git as g
                rc, _, err = g(t.path, "checkout", head, "--", *files, timeout=120)
                if rc != 0:
                    return {**out, "state": "error", "detail": f"could not put the tests on the base: {err.strip()[:160]}"}
            green, items = asyncio.run(run_tests(workdir, t.path, tests, ticket, f"{ticket}-contract"))
    except Exception as e:
        return {**out, "state": "error", "detail": f"the tests could not run before the change: {e}"[:240]}
    where = f"the contract commit {at[:10]}" if c else f"the code before the change ({at[:10]})"
    weak = contract_weakened(cwd, c, head) if c else []
    if green:
        return {**out, "state": "green", "weak": weak,
                "detail": f"the ticket's tests PASS on {where} — they don't test what the ticket adds"}
    return {**out, "state": "ok", "weak": weak,
            "detail": f"the ticket's tests fail on {where} and pass at the end"
                      + (f"; contract tests edited after: {', '.join(weak[:3])}" if weak else "")
                      + (f"; {out['note']}" if out.get("note") else "")}


def mutation_check(workdir, cwd, base: str, head: str, ticket: str, entries: list[dict], only: list[dict] | None = None) -> dict:
    """Blocking. {state: ok | weak | skip | error, total, killed, survived[], not_run, seconds, detail}."""
    s = settings(workdir)
    tests = test_entries(workdir, entries)
    if not tests:
        return {"state": "skip", "total": 0, "killed": 0, "survived": [], "detail": "no test command to run (add a pre-merge check)"}
    muts = list(only) if only is not None else plan(added_lines(cwd, base, head), s["mutants"])
    if not muts:
        return {"state": "skip", "total": 0, "killed": 0, "survived": [], "detail": "no operator in the added code to change"}
    tests = narrow(workdir, tests, sorted({m["file"] for m in muts}) + added_tests(cwd, base, head))
    t0 = time.time()
    budget = s["minutes"] * 60
    killed, survived, not_run = 0, [], 0
    try:
        with Tree(workdir, cwd, head, f"{ticket}-mut") as t:
            for i, m in enumerate(muts):
                if time.time() - t0 > budget:
                    not_run = len(muts) - i
                    break
                orig = apply_mutant(t.path, m)
                if orig is None:
                    not_run += 1
                    continue
                try:
                    green, _ = asyncio.run(run_tests(workdir, t.path, tests, ticket, f"{ticket}-mut{i}"))
                finally:
                    restore(t.path, m, orig)
                if green:
                    survived.append(m)
                else:
                    killed += 1
    except Exception as e:
        return {"state": "error", "total": len(muts), "killed": killed, "survived": survived, "detail": f"mutation run failed: {e}"[:240]}
    ran = killed + len(survived)
    secs = round(time.time() - t0, 1)
    detail = (f"{killed} of {ran} changes to the new code caught by the tests"
              + (f"; {not_run} not run (time budget)" if not_run else ""))
    return {"state": "weak" if survived else ("ok" if ran else "skip"), "total": len(muts), "killed": killed,
            "survived": survived, "not_run": not_run, "seconds": secs, "detail": detail}


WEAK_CONTRACT = ("green", "none")


def rework_text(contract: dict | None, mutation: dict | None) -> str:
    """What goes back to the coder's session (once)."""
    parts = []
    if contract and contract.get("state") == "green":
        parts.append("Your tests PASS on the code before your change, so they don't prove what the ticket adds. Make "
                     "each acceptance item's test fail without your change (assert the new behaviour, not that code runs).")
    if contract and contract.get("state") == "none":
        parts.append("The ticket adds no tests. Add a test for each acceptance item that fails without your change.")
    if mutation and mutation.get("survived"):
        rows = "\n".join(f"- {m['file']}:{m['line']} `{m['orig'][:100]}` with {m['op']} — tests still pass"
                         for m in mutation["survived"][:8])
        parts.append("The kit changed these lines in your code and the tests still passed, so a bug there would go "
                     "unnoticed:\n" + rows + "\nAdd or sharpen tests so each of these changes makes a test fail. Don't "
                     "change the code to dodge the check.")
    return "\n\n".join(parts)


def ledger_line(contract: dict | None, mutation: dict | None, after_rework: bool = False) -> str:
    bits = []
    if contract:
        bits.append(f"{contract.get('via', 'contract')} {contract.get('state')}")
    if mutation and mutation.get("state") not in (None, "skip"):
        ran = mutation.get("killed", 0) + len(mutation.get("survived") or [])
        bits.append(f"mutation {mutation.get('killed', 0)}/{ran} caught")
    weak = bool((contract and contract.get("state") in WEAK_CONTRACT) or (mutation and mutation.get("survived")))
    return "PROOF: " + ("weak" if weak else "ok") + " — " + " · ".join(bits or ["nothing to check"]) + \
           (" (after one rework)" if after_rework else "") + \
           ("".join(f" | survived {m['file']}:{m['line']} {m['op']}" for m in (mutation or {}).get("survived", [])[:4]) if mutation else "")


# ---------------------------------------------------------------- merge gate row

PROOF_RE = re.compile(r"PROOF:\s*(ok|weak)\b\s*—?\s*(.*)$")


def gate_row(workdir, ticket: str) -> dict | None:
    """Amber `proof` row from the ticket's last PROOF line (warn only: the merge still waits for its other rows)."""
    if not ticket:
        return None
    s = settings(workdir)
    if s["contract"] == "off" and s["mutation"] == "off":
        return None
    try:
        from .config_file import slices_settings
        tpl = slices_settings(Path(workdir))["progress_log"]
    except Exception:
        tpl = ".brain/runs/{ticket}.md"
    p = Path(workdir) / tpl.replace("{ticket}", ticket).replace("{epic}", ticket)
    try:
        from .fsutil import read_lenient
        lines = read_lenient(p).splitlines()
    except Exception:
        return None
    last = None
    for ln in lines:
        m = PROOF_RE.search(ln)
        if m:
            last = m
    if not last:
        return None
    weak = last.group(1) == "weak"
    return {"id": "proof", "ok": True, "warn": weak, "detail": ("tests are weak: " if weak else "tests proved: ") + last.group(2)[:220]}


# ---------------------------------------------------------------- review findings → checks (v0.80.76)
# A review comment that keeps coming back is a rule nobody enforces. The reviewer tags each finding with a short rule
# name (`(rule: unchecked-error)`); when the same rule shows up on `proof.rule_after` different tickets, the kit asks you
# once to turn it into a check (a lint rule, a pre-merge command) — then every change gets it, no review needed.

RULE_RE = re.compile(r"\[(BLOCKER|MAJOR|MINOR)\][^\n]*?\(rule:\s*([a-z0-9][a-z0-9-]{1,48})\)", re.I)


def _findings_path(workdir) -> Path:
    return Path(workdir) / ".agentickit" / "review-findings.jsonl"


def note_findings(workdir, ticket: str, text: str) -> list[dict]:
    """Record the review's tagged findings; returns the rules that just reached `rule_after` tickets (once each):
    [{rule, tickets, example}]."""
    import json
    hits = [(m.group(1).upper(), m.group(2).lower(), m.group(0)[:300]) for m in RULE_RE.finditer(text or "")]
    if not hits or not ticket:
        return []
    p = _findings_path(workdir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            for sev, rule, line in hits:
                fh.write(json.dumps({"at": round(time.time()), "ticket": ticket, "rule": rule, "sev": sev, "line": line}) + "\n")
    except OSError:
        return []
    seen: dict[str, dict] = {}
    try:
        for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            e = seen.setdefault(r.get("rule", ""), {"tickets": [], "example": ""})
            if r.get("ticket") not in e["tickets"]:
                e["tickets"].append(r.get("ticket"))
            e["example"] = r.get("line") or e["example"]
    except OSError:
        return []
    raised_p = p.with_name("review-rules-raised.json")
    try:
        raised = set(json.loads(raised_p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        raised = set()
    n = settings(workdir)["rule_after"]
    new = [{"rule": k, "tickets": v["tickets"], "example": v["example"]} for k, v in seen.items()
           if k and k not in raised and len(v["tickets"]) >= n and k in {h[1] for h in hits}]
    if new:
        try:
            raised_p.write_text(json.dumps(sorted(raised | {x["rule"] for x in new})), encoding="utf-8")
        except OSError:
            pass
    return new


# ---------------------------------------------------------------- the project's verification guide (v0.80.76)
# How a person checks this product by hand, written down once: how to start it, how to reach each feature (a feature
# map), and what counts as evidence. The coder and the reviewer read it, so "done" means it was run, not only that the
# tests pass. `afk verify init` writes the template.

VERIFY_PATH = ".agentickit/verify.md"
VERIFY_TEMPLATE = """# How to verify this project

<!-- The kit gives this file to the coder and the reviewer of every ticket. Keep it short and true. -->

## Start it
- Build: `<command>`
- Run: `<command, in the background, output to a file>`  (e.g. `npm run dev > .agentickit-scratch/app.log 2>&1 &`)
- Ready when: `<a line in the log, or a URL that answers>`
- Stop: `<command>`

## Feature map
<!-- One line per user-facing feature: where it lives in the code, how a user reaches it, what to check. -->
| Feature | Code | How to reach it | Check |
|---|---|---|---|
| <name> | <dir/> | <menu → item, URL, CLI command> | <what must be true> |

## Evidence
- A command and its output, a test name, or a screenshot / log line saved under `.agentickit-scratch/` — named in the
  acceptance checklist, one per item.
"""


def verify_brief(workdir) -> str:
    p = Path(workdir) / VERIFY_PATH
    try:
        text = p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not text or "<command>" in text and "| <name> |" in text:
        return ""   # the untouched template says nothing
    return "\n## How to verify this project (.agentickit/verify.md)\n" + text[:6000] + "\n"


def verify_init(workdir) -> tuple[Path, bool]:
    p = Path(workdir) / VERIFY_PATH
    if p.exists():
        return p, False
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(VERIFY_TEMPLATE, encoding="utf-8")
    return p, True


# ---------------------------------------------------------------- `afk test` (v0.80.76)

def quick_test(workdir, cwd, base: str = "", all_: bool = False, max_lines: int = 40) -> dict:
    """The project's test checks in `cwd`, limited to the packages the branch changed (unless all_), for the coder's
    inner loop. {ok, items: [{name, ok, summary}], text} — text holds only what failed."""
    from .checks import ChecksRunner
    try:
        entries = test_entries(workdir, list(ChecksRunner(None, Path(workdir))._cfg().get("pre_merge") or []))
    except Exception:
        entries = []
    if not entries:
        return {"ok": True, "items": [], "text": "no test check in checks.pre_merge — run the project's tests directly"}
    if not all_:
        files: list[str] = []
        if base:
            rc, out = _git(cwd, "diff", "--name-only", f"{base}...HEAD")
            files += [f for f in out.splitlines() if f.strip()] if rc == 0 else []
        rc2, out2 = _git(cwd, "status", "--porcelain")
        files += [ln[3:].strip() for ln in out2.splitlines() if len(ln) > 3] if rc2 == 0 else []
        entries = narrow(workdir, entries, files)
    ok, items = asyncio.run(run_tests(workdir, Path(cwd), entries, "afk-test", "afk-test", tail_chars=12000))
    lines = []
    for it in items:
        lines.append(f"{'PASS' if it['ok'] else 'FAIL'} {it['name']}: {it.get('summary', '')}")
        if not it["ok"]:
            tail = (it.get("tail") or "").splitlines()
            bad = [x for x in tail if re.search(r"FAIL|Error|error|panic|assert|expected|Traceback|^\s+at |\.go:\d+|\.py\", line", x)]
            lines += ["  " + x for x in (bad or tail)[-max_lines:]]
    return {"ok": ok, "items": [{k: v for k, v in it.items() if k != "tail"} for it in items], "text": "\n".join(lines)}
