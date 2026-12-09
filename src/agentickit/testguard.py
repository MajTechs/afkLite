"""v0.51 weakened-test detector: did the branch make the tests easier to pass instead of fixing the code?

Reads the branch diff (no model, no cost) and flags, in test files only:
  - a test file deleted
  - test functions removed (def test_… / it( / test( … gone and not re-added)
  - fewer assertions than before (assert / expect( / self.assert… removed, net)
  - new skip / xfail / focus markers (pytest.mark.skip, unittest.skip, it.skip, describe.skip, xit, .only, t.Skip …)

  - (v0.62.1, from the old §56.5 guard) a loosened tolerance (tol= / epsilon / atol / rtol / EXPECT_NEAR …) in a test file
  - golden / snapshot files changed — shown as info, never a finding (they change legitimately all the time)

`checks.test_guard`: warn (default) | block | off. A ticket that legitimately rewrites tests shows the row in amber;
it never stops a merge in warn mode. A `test-integrity: <why>` line in the run ledger marks the findings justified:
the row shows the reason instead of amber (block mode then lets it through).
"""
from __future__ import annotations

import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

MODES = ("warn", "block", "off")
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)test_[^/]*\.py$|_test\.(py|go)$|\.(test|spec)\.[cm]?[jt]sx?$|"
                       r"(^|/)[^/]*Tests?\.(java|cs|kt)$|_spec\.rb$", re.I)
ASSERT_RE = re.compile(r"\bassert\b|\bexpect\s*\(|\bself\.assert\w*\s*\(|\bassert\.\w+\s*\(|\bt\.(Error|Fatal)f?\s*\(|"
                       r"\bassert_\w+!?\s*\(|\.should\b|\bAssert\.\w+\s*\(")
SKIP_RE = re.compile(r"@pytest\.mark\.(skip|skipif|xfail)\b|\bpytest\.(skip|xfail)\s*\(|@unittest\.(skip|expectedFailure)\w*|"
                     r"\bself\.skipTest\s*\(|\b(it|test|describe|context)\.(skip|only|todo)\s*\(|\b(xit|xdescribe|xtest|fit|fdescribe)\s*\(|"
                     r"\{\s*skip\s*:\s*true|\bt\.Skip(Now|f)?\s*\(|#\[ignore\]|@Disabled\b|@Ignore\b|\[Ignore\]|\bpending\s*\(")
# v0.54.1: a skip that depends on the environment (no database URL, -short, a missing tool) is not a weakened test
COND_SKIP = re.compile(r"skipif|skipUnless|not set|unset|missing|not installed|not available|Short\(\)|os\.(getenv|environ)|"
                       r"process\.env|LookupEnv|INTEGRATION|platform|sys\.platform|runtime\.GOOS", re.I)
TOL_RE = re.compile(r"\b(EXPECT_NEAR|ASSERT_NEAR|assertAlmostEqual|toBeCloseTo|approx)\b|\btol(erance)?\s*[=:]|\bepsilon\s*[=:]|"
                    r"\b[ar]tol\s*=|\bdelta\s*=", re.I)
GOLDEN_PATH = re.compile(r"\.golden$|(^|/)__snapshots__/|\.snap$|(^|/)testdata/|(^|/)golden(s)?/|(^|/)fixtures?/expected", re.I)
JUSTIFY_RE = re.compile(r"(?im)^[\s>*-]*test[- ]?integrity\s*:\s*(.+)$")
TESTFN_RE = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)|^\s*(?:it|test)\s*\(\s*['\"`]([^'\"`]+)|^\s*func\s+(Test\w+)")
_CACHE: dict = {}


def settings(workdir: Path) -> str:
    try:
        from .config_file import load_config
        _v = (((load_config(workdir) or {}).get("checks") or {}).get("test_guard"))
        m = "off" if _v is False else str(_v or "warn")
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def scan_diff(diff: str, deleted: list[str] | None = None) -> list[str]:
    """Findings for a unified diff (git diff -U0). One short line each."""
    out = [f"test file deleted: {p}" for p in (deleted or []) if TEST_PATH.search(p.replace("\\", "/"))]
    files: dict[str, dict] = {}
    cur = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip()
            p = p[2:] if p.startswith("b/") else p
            cur = files.setdefault(p, {"add": [], "rem": []}) if p != "/dev/null" and TEST_PATH.search(p) else None
        elif line.startswith("--- ") or line.startswith("diff --git") or line.startswith("@@"):
            continue
        elif cur is not None and line[:1] in "+-":
            cur["add" if line[0] == "+" else "rem"].append(line[1:])
    for p, d in files.items():
        a_as = sum(1 for l in d["add"] if ASSERT_RE.search(l))
        r_as = sum(1 for l in d["rem"] if ASSERT_RE.search(l))
        if r_as > a_as:
            out.append(f"{p}: {r_as - a_as} fewer assertion(s)")
        skips = [l.strip() for l in d["add"] if SKIP_RE.search(l) and not COND_SKIP.search(l)]
        old_skips = sum(1 for l in d["rem"] if SKIP_RE.search(l))
        if len(skips) > old_skips:
            out.append(f"{p}: new skip/focus marker — {skips[0][:60]}")
        tol_old = {l.strip() for l in d["rem"] if TOL_RE.search(l)}
        tol_new = {l.strip() for l in d["add"] if TOL_RE.search(l)}
        if tol_old and tol_new and tol_old != tol_new:
            out.append(f"{p}: tolerance changed — {sorted(tol_new)[0][:60]}")
        names = lambda ls: {next(g for g in m.groups() if g) for l in ls for m in [TESTFN_RE.search(l)] if m}
        gone = names(d["rem"]) - names(d["add"])
        if gone:
            out.append(f"{p}: test(s) removed — {', '.join(sorted(gone)[:3])}" + (f" +{len(gone) - 3}" if len(gone) > 3 else ""))
    return out


def _git(target, *a) -> str:
    r = _bounded(["git", "-C", str(target), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return r.stdout if r.returncode == 0 else ""


def check(target, from_ref: str) -> list[str]:
    head = _git(target, "rev-parse", from_ref).strip()
    base = _git(target, "rev-parse", "HEAD").strip()
    k = (str(target), base, head)
    if head and k in _CACHE:
        return _CACHE[k]
    rng = f"HEAD...{from_ref}"
    deleted = [l[2:].strip() for l in _git(target, "diff", "--name-status", "--no-renames", rng).splitlines() if l.startswith("D\t")]
    res = scan_diff(_git(target, "diff", "-U0", "--no-renames", rng), deleted)
    if head:
        _CACHE[k] = res
    return res


def goldens(target, from_ref: str) -> list[str]:
    """Golden / snapshot files the branch changed (info only)."""
    return [l.split("\t")[-1] for l in _git(target, "diff", "--name-only", "--no-renames", f"HEAD...{from_ref}").splitlines()
            if GOLDEN_PATH.search(l.strip())]


def justification(workdir: Path, target, from_ref: str, ticket: str) -> str:
    """The `test-integrity: <why>` reason from the run ledger (main checkout, the run's worktree, or the branch)."""
    if not ticket:
        return ""
    try:
        from .config_file import load_config
        lp = (load_config(workdir).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
    except Exception:
        lp = ".brain/runs/{ticket}.md"
    rel = lp.replace("{ticket}", ticket)
    texts = []
    for root in {str(workdir), str(target)}:
        try:
            texts.append((Path(root) / rel).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    texts.append(_git(target, "show", f"{from_ref}:{rel}"))
    for tx in texts:
        m = JUSTIFY_RE.findall(tx or "")
        if m:
            return m[-1].strip()[:200]
    return ""


def gate_row(workdir: Path, target, from_ref: str, ticket: str = "") -> dict | None:
    mode = settings(workdir)
    if mode == "off" or not from_ref:
        return None
    try:
        f = check(target, from_ref)
        g = goldens(target, from_ref)
    except Exception as e:
        return {"id": "tests", "ok": True, "warn": True, "detail": f"test diff not read: {e}"[:160]}
    info = f" · {len(g)} golden/snapshot file(s) changed" if g else ""
    if not f:
        return {"id": "tests", "ok": True, "detail": "no weakened tests" + info}
    why = justification(workdir, target, from_ref, ticket)
    head = "; ".join(f[:3]) + (f" (+{len(f) - 3})" if len(f) > 3 else "")
    if why:
        return {"id": "tests", "ok": True, "detail": f"justified ({why}): {head}{info}"}
    return {"id": "tests", "ok": mode != "block", "warn": True, "detail": head + info}
