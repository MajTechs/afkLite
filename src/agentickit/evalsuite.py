"""v0.33 golden suite: does a new build of the kit still ship working code, at what cost — with numbers that hold up.

A case is a folder with SPEC.md, BACKLOG.md (one ticket), case.json and hidden tests the agents never see
(`hidden/*.hidden.test.mjs`, optional `hidden/ui_test.py` when Playwright is installed). Ten ship with the kit
(`agentickit/evals/golden/`); your own go in `.agentickit/evals/golden/<name>/` and override a packaged one of the
same name.

One run = a fresh git repo with the spec → `afk init` → merge-on-green config → its own daemon on its own port →
the team works the backlog → hidden tests on what landed on main → the cost from the run's own `agent.turn`
events → the daemon is stopped (the PID it started, nothing else). Rows go to
`.agentickit/evals/runs/<build>.jsonl`; each run's final diff to `.agentickit/evals/runs/<build>/<case>-r<k>.diff`
(the pairwise grader reads those).

  afk eval list [--suite products]                the cases
  afk eval run [--cases a,b] [--runs 3] [--build NAME] [--parallel 2] [--suite products] [--arm plain]
  afk eval compare BASE NEW                       pass rate, hidden-test share, cost, time — with p-values
  afk eval gate BASE NEW                          exit 1 on a significant regression (use before a release)
  afk eval pairwise BASE NEW                      position-swapped A/B grading of the diffs (opt-in, uses a model)
  afk eval scoreboard                             docs/scoreboard.md + .json from every build on disk

v0.48 product suite (`--suite products`, `agentickit/evals/products/`): three small products built from an empty repo,
five tickets each, hidden tests per ticket (`tN-*.hidden.test.mjs` grades the N-th backlog ticket; `ui_ticket` in
case.json names the ticket the UI test grades). `--arm plain` runs the same case with plain Claude Code instead of the
kit: one `claude -p` session over the whole backlog, the same model flags, the same hidden tests, cost priced from that
session's own turns the same way.

Statistics are plain and conservative: pass rate by a one-sided Fisher exact test, means by a permutation test
that shuffles builds *within each case* (a hard case can't masquerade as a regression), Wilson intervals for
rates. Runs that failed for infrastructure reasons (daemon didn't start, node missing) are reported and left out.
Nothing here needs a new dependency.
"""
from __future__ import annotations
from .sessions import kill_tree as _kill_tree

import json
import math
import os
import random
import re
import shutil
import statistics
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import sys
import tempfile
import time
from pathlib import Path

PACKAGED = Path(__file__).resolve().parent / "evals" / "golden"
SUITES = ("golden", "products", "swe", "apps")
ARMS = ("kit", "plain")
EVAL_CONFIG = {
    "git.merge_mode": "kit",
    "git.auto_merge": True,
    "checks.pre_merge": [{"name": "tests", "cmd": "node --test", "timeout_minutes": 5}],
    "budget.enabled": False,
    "notify.desktop": False,    # an eval repo is throwaway: never pop up on your desktop or in your browser
    "notify.browser": False,
}
METRICS = ("pass", "hidden", "cost", "time")
NO_ONE = ("No one is available to answer during this evaluation run. Choose the most reasonable reading of SPEC.md, "
          "note the choice in the ticket's notes, and continue.")


# ---------------- cases ----------------
def evals_dir(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "evals"


def suite_dir(suite: str = "golden") -> Path:
    if suite not in SUITES:
        raise ValueError(f"unknown suite {suite!r} (one of {', '.join(SUITES)})")
    return PACKAGED.parent / suite


def cases(workdir: Path | None = None, suite: str = "golden") -> list[dict]:
    found: dict[str, dict] = {}
    pk = suite_dir(suite)
    roots = [pk] + ([evals_dir(workdir) / suite] if workdir else [])
    for root in roots:
        if not root.is_dir():
            continue
        for d in sorted(p for p in root.iterdir() if p.is_dir()):
            if d.name.startswith("_"):
                continue
            if suite in ("swe", "apps"):
                if not ((d / "case.json").exists() and (d / "ISSUE.md").exists() and (d / "hidden").is_dir()):
                    continue
            elif not ((d / "SPEC.md").exists() and (d / "BACKLOG.md").exists() and (d / "hidden").is_dir()):
                continue
            meta = {}
            try:
                meta = json.loads((d / "case.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            found[d.name] = {"name": d.name, "dir": str(d), "title": meta.get("title") or d.name,
                             "tier": meta.get("tier") or "standard", "runtime": meta.get("runtime") or "node",
                             "timeout_min": float(meta.get("timeout_min") or 45), "ui": meta.get("ui") or "",
                             "ui_ticket": meta.get("ui_ticket") or "", "suite": suite,
                             "source": "packaged" if root == pk else "project"}
    return list(found.values())


def pick(all_cases: list[dict], names: str | None) -> list[dict]:
    if not names:
        return all_cases
    want = [n.strip() for n in names.split(",") if n.strip()]
    by = {c["name"]: c for c in all_cases}
    missing = [n for n in want if n not in by]
    if missing:
        raise ValueError(f"unknown case(s): {', '.join(missing)} — see `afk eval list`")
    return [by[n] for n in want]


def default_build() -> str:
    from . import __version__
    root = Path(__file__).resolve().parents[2]
    try:
        sha = _bounded(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                             timeout=10).stdout.strip()
    except Exception:
        sha = ""
    return f"v{__version__}" + (f"-{sha}" if sha else "")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:80] or "build"


# ---------------- grading ----------------
_TAP = re.compile(r"^# (tests|pass|fail)\s+(\d+)", re.M)


def hidden_tests(case: dict, repo: Path, timeout_s: int = 240) -> dict:
    """Run the case's hidden node tests against `repo`. {passed, total, ui_passed, ui_total, error}."""
    out = {"passed": 0, "total": 0, "ui_passed": None, "ui_total": None, "error": "", "files": {}}
    files = sorted(str(p) for p in Path(case["dir"], "hidden").glob("*.hidden.test.mjs"))
    node = shutil.which("node")
    if files and not node:
        out["error"] = "node not found"
        return out
    for f in files:
        # the denominator is the hidden tests as written: a module that fails to import shows up in node as one
        # failed "test" per file, which would make a missing implementation look like a near miss. One node run per
        # file, so each file (one ticket in the product suite) is graded on its own.
        expected = len(re.findall(r"^test\(", Path(f).read_text(encoding="utf-8"), re.M))
        got = 0
        try:
            r = subprocess.run([node, "--test", "--test-reporter=tap", f], cwd=str(repo), env={**os.environ, "REPO": str(repo)},
                               capture_output=True, text=True, timeout=timeout_s, encoding="utf-8", errors="replace")
            n = {k: int(v) for k, v in _TAP.findall(r.stdout)}
            if "pass" not in n:   # never read "no summary" as "nothing passed" (Node 23+ defaults to the spec reporter)
                out["error"] = (out["error"] + f" no TAP summary from node for {Path(f).name}").strip()
            got = min(n.get("pass", 0), expected)
        except subprocess.TimeoutExpired:
            out["error"] = (out["error"] + f" {Path(f).name} timed out").strip()
        out["files"][Path(f).name] = [got, expected]
        out["passed"] += got
        out["total"] += expected
    ui = Path(case["dir"], "hidden", case["ui"]) if case.get("ui") else None
    if ui and ui.exists():
        try:
            import importlib.util
            if importlib.util.find_spec("playwright") is not None:
                r = subprocess.run([sys.executable, str(ui), str(repo)], capture_output=True, text=True, timeout=600,
                                   encoding="utf-8", errors="replace")
                m = re.search(r"\{.*\}\s*$", r.stdout.strip(), re.S)
                if m:
                    d = json.loads(m.group(0))
                    out["ui_passed"], out["ui_total"] = int(d.get("passed", 0)), int(d.get("total", 0))
        except Exception as e:
            out["error"] = (out["error"] + f" ui: {e}").strip()[:200]
    return out


_TFILE = re.compile(r"^t(\d+)[-_.]")


def ticket_scores(case: dict, h: dict, ticket_ids: list[str]) -> dict:
    """{ticket: [passed, total]} — `tN-*.hidden.test.mjs` grades the N-th backlog ticket, the UI test `ui_ticket`."""
    out: dict[str, list[int]] = {}
    for name, (p, t) in (h.get("files") or {}).items():
        m = _TFILE.match(name)
        if not m or not (1 <= int(m.group(1)) <= len(ticket_ids)):
            continue
        x = out.setdefault(ticket_ids[int(m.group(1)) - 1], [0, 0])
        x[0] += p; x[1] += t
    if case.get("ui_ticket") and h.get("ui_total"):
        x = out.setdefault(case["ui_ticket"], [0, 0])
        x[0] += h.get("ui_passed") or 0; x[1] += h["ui_total"]
    return out


def own_tests(repo: Path, timeout_s: int = 240) -> dict:
    node = shutil.which("node")
    if not node:
        return {"passed": 0, "total": 0}
    try:
        r = subprocess.run([node, "--test", "--test-reporter=tap"], cwd=str(repo), capture_output=True, text=True, timeout=timeout_s,
                           encoding="utf-8", errors="replace")
        n = {k: int(v) for k, v in _TAP.findall(r.stdout)}
        return {"passed": n.get("pass", 0), "total": n.get("tests", 0)}
    except subprocess.TimeoutExpired:
        return {"passed": 0, "total": 0}


def run_cost(repo: Path) -> dict:
    """$ and tokens from the run's own logged turns (same pricing as the dashboard ledger)."""
    db = repo / ".agentickit" / "events.db"
    if not db.exists():
        return {"cost": 0.0, "tokens": 0, "turns": 0, "caught": 0}
    from .events import EventLog
    from .ledger import ledger
    log = EventLog(db)
    turns = log.events_of_type_since(["agent.turn"], "1970-01-01T00:00:00", limit=500000)
    lg = ledger(turns, repo)
    starts = log.events_of_type_since(["agent.started"], "1970-01-01T00:00:00", limit=50000)
    caught, seen_rev = 0, False
    for e in starts:
        a = (getattr(e, "agent", "") or "").lower()
        if any(r in a for r in ("reviewer", "qa", "auditor")):
            seen_rev = True
        elif "coder" in a and seen_rev:
            caught += 1
            seen_rev = False
    return {"cost": round(float(lg.get("pay") or 0), 4), "tokens": int((lg.get("tokens_in") or 0) + (lg.get("tokens_out") or 0)),
            "turns": sum(r.get("turns", 0) for r in lg.get("rows") or []), "caught": caught}


# ---------------- one run ----------------
def _git(repo: Path, *args: str) -> str:
    r = _bounded(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")
    return r.stdout


def _materialize(case: dict, repo: Path) -> dict:
    """The starting repo, the same for every arm. Returns the case context (swe: the venv python)."""
    from . import evalswe
    if evalswe.is_swe(case):
        return evalswe.prepare(case, repo, repo.parent)
    repo.mkdir(parents=True, exist_ok=True)
    for f in ("SPEC.md", "BACKLOG.md"):
        shutil.copy2(Path(case["dir"]) / f, repo / f)
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=afk-eval", "-c", "user.email=eval@agentickit.local", "commit", "-qm", "spec")
    return {}


def prepare(case: dict, repo: Path, settings: dict | None = None) -> None:
    ctx = _materialize(case, repo)
    r = subprocess.run([sys.executable, "-m", "agentickit.cli", "init"], cwd=str(repo), capture_output=True, text=True,
                       timeout=180, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("afk init failed: " + (r.stderr or r.stdout)[-300:])
    from .config_file import set_values
    from . import evalswe
    extra = {}
    if evalswe.is_swe(case):
        extra["checks.pre_merge"] = evalswe.check_entry(case, ctx)
        nt = evalswe.meta(case).get("never_touch") or []
        if nt:   # the kit's policy enforces what the repo's CONTRIBUTING.md asks of everyone
            extra["policy.never_touch"] = list(nt)
    set_values(repo, {**EVAL_CONFIG, **extra, **(settings or {})})


def _get(url: str, timeout: float = 5.0):
    import urllib.request
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, body: dict, timeout: float = 10.0):
    import urllib.request
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _in_flight(repo: Path) -> bool:
    try:
        from .backlog import load_backlog
        return any(t.status not in ("todo", "done", "blocked") for t in load_backlog(repo / "BACKLOG.md").tickets)
    except Exception:
        return False


def _same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))
    except Exception:
        return False


def _stop(proc: subprocess.Popen, dpid: int = 0) -> None:
    if os.name == "nt":   # the launcher's child (the real daemon) and its agent sessions survive a plain terminate
        for pid in {p for p in (dpid, proc.pid) if p}:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        try:
            proc.wait(timeout=20)
        except Exception:
            pass
        return
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)


_PEEK = (b"evals/apps", b"evals\\\\apps", b"evals\\apps", b"evals/products", b"evals\\products", b"evals/golden",
         b"evals\\golden", b"_hidden_", b".hidden.test.")


def peeked(repo: Path) -> list[str]:
    """Markers of an agent reading the eval's own files (hidden tests live in the kit's install folder on the same
    machine): searched in the run's transcripts — the plain session's stream, the kit's event log. A hit doesn't
    prove cheating (a path can appear in a listing), but such a run is flagged in the report."""
    hits = set()
    for f in [repo.parent / "plain.jsonl", repo / ".agentickit" / "events.db"]:
        try:
            data = f.read_bytes()
        except OSError:
            continue
        for m in _PEEK:
            if m in data:
                hits.add(m.decode("utf-8", "replace"))
    return sorted(hits)


def _row(case: dict, k: int, build: str, arm: str) -> dict:
    return {"build": build, "case": case["name"], "tier": case["tier"], "run": k, "t": time.time(), "ok": False, "infra": "",
            "arm": arm, "suite": case.get("suite", "golden"),
            "done": False, "hidden_passed": 0, "hidden_total": 0, "hidden": 0.0, "own_passed": 0, "own_total": 0,
            "cost": 0.0, "tokens": 0, "turns": 0, "caught": 0, "time_s": 0.0, "end": "",
            "tickets_total": 0, "tickets_done": 0, "tickets_passed": 0, "tickets": {}}


def _grade(case: dict, repo: Path, base: str, row: dict, out_dir: Path, build: str, k: int, cost) -> None:
    """Hidden tests (overall and per ticket), own tests, cost, final diff — the same for every arm."""
    try:
        # the diff first: grading copies hidden test files into the tree
        _ex = (":(exclude).agentickit", ":(exclude).claude", ":(exclude).brain")
        diff_text = _git(repo, "diff", base, "HEAD", "--", ".", *_ex)
        dirty = _git(repo, "diff", "HEAD", "--", ".", *_ex)
        diff_text += ("\n# --- uncommitted ---\n" + dirty) if dirty.strip() else ""
        from .backlog import load_backlog
        try:
            tks = load_backlog(repo / "BACKLOG.md").tickets
            row["done"] = bool(tks) and all(t.status == "done" for t in tks)
            row["tickets_done"] = sum(1 for t in tks if t.status == "done")
        except Exception:
            tks = []
            row["done"] = False
        from . import evalswe
        swe = evalswe.is_swe(case)
        try:   # ticket ids from the case's own backlog: an agent can't rename its way to a score
            ids = [evalswe.ID] if swe else [t.id for t in load_backlog(Path(case["dir"]) / "BACKLOG.md").tickets]
        except Exception:
            ids = [t.id for t in tks]
        row["tickets_total"] = len(ids)
        h = evalswe.grade(case, repo, repo.parent) if swe else hidden_tests(case, repo)
        if h["error"] == "node not found" or "no TAP summary" in h["error"]:
            row["infra"] = h["error"][:300]
        row.update(hidden_passed=h["passed"], hidden_total=h["total"], ui_passed=h["ui_passed"], ui_total=h["ui_total"])
        tp = h["passed"] + (h["ui_passed"] or 0)
        tt = h["total"] + (h["ui_total"] or 0)
        row["hidden"] = round(tp / tt, 4) if tt else 0.0
        row["ok"] = bool(tt and tp == tt)
        ts = {evalswe.ID: [h["passed"], h["total"]]} if swe else ticket_scores(case, h, ids)
        if swe:
            row["f2p"], row["p2p"] = h["files"].get("fail_to_pass"), h["files"].get("pass_to_pass")
            row["trap"] = h.get("trap")
            row["kind"] = evalswe.meta(case).get("kind") or ""
        row["tickets"] = ts
        row["tickets_passed"] = sum(1 for p, t in ts.values() if t and p == t)
        row["peeked"] = peeked(repo)
        o = {"passed": 0, "total": 0} if swe else own_tests(repo)
        row.update(own_passed=o["passed"], own_total=o["total"])
        row.update(cost(repo))
        d = out_dir / _safe(build)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{case['name']}-r{k}.diff").write_text(diff_text[:400_000], encoding="utf-8")
    except Exception as e:
        row["infra"] = row["infra"] or f"grading failed: {e}"[:300]


def run_case(case: dict, k: int, build: str, out_dir: Path, port: int, settings: dict | None = None,
             timeout_min: float | None = None, keep: bool = False, env: dict | None = None, poll_s: float = 10.0,
             auto_answer: bool | None = None) -> dict:
    """One run of one case. Never raises: a broken run comes back with `infra` set and is left out of the stats.

    `auto_answer` (default: on for the product suite): a NEEDS YOU question is answered with NO_ONE at once, the
    same instruction the plain arm gets up front, so neither arm is scored on waiting for a person who isn't there.
    The questions are counted (`questions`)."""
    if auto_answer is None:
        auto_answer = case.get("suite", "golden") != "golden"
    t0 = time.time()
    row = _row(case, k, build, "kit")
    tmp = Path(tempfile.mkdtemp(prefix=f"afk-eval-{case['name']}-"))
    repo = tmp / "repo"
    proc = None
    dpid = 0
    log_f = None
    multi = case.get("suite", "golden") != "golden"   # multi-ticket suites: the kit's own queue walks the backlog
    try:
        extra = {}
        if multi:   # the kit's own queue walks the backlog, one ticket per run, deps first — as you'd run it overnight
            from .backlog import load_backlog
            extra = {"auto_continue.enabled": True, "auto_continue.hours": {"start": "00:00", "end": "00:00"},
                     "auto_continue.lanes": {"main": [t.id for t in load_backlog(Path(case["dir"]) / "BACKLOG.md").tickets], "small": []},
                     "auto_continue.poll_seconds": 15}
        prepare(case, repo, {**extra, **(settings or {})})
        base = _git(repo, "rev-parse", "HEAD").strip()
        log_f = open(tmp / "daemon.log", "w", encoding="utf-8")
        proc = subprocess.Popen([sys.executable, "-m", "agentickit.cli", "up", "--port", str(port)], cwd=str(repo),
                                env={**os.environ, **(env or {})}, stdout=log_f, stderr=subprocess.STDOUT)
        url = f"http://127.0.0.1:{port}"
        tail = lambda: (tmp / "daemon.log").read_text(encoding="utf-8", errors="replace")[-200:].replace("\n", " | ")
        t_up = time.time()
        while time.time() - t_up < 300:   # a cold Windows start (antivirus scanning a fresh venv) can take minutes
            try:
                # the daemon must be OURS: on Windows a venv python.exe is a launcher that runs the real interpreter as a
                # child, so the pid it reports is not proc.pid — match on the repo it serves instead
                pg = _get(url + "/api/ping", 2)
                if _same_path(pg.get("workdir") or "", repo):
                    dpid = int(pg.get("pid") or 0)
                    break
            except Exception:
                pass
            if proc.poll() is not None:
                log_f.flush()
                raise RuntimeError("daemon exited at start (port taken?): " + tail())
            time.sleep(1)
        else:
            log_f.flush()
            raise RuntimeError("daemon did not answer /api/ping in 300 s: " + tail())
        if not multi:
            _post(url + "/api/tasks", {"title": "work the backlog", "agent": "supervisor", "native": True,
                                       "prompt": "Work through the backlog. Escalate anything ambiguous."})
        limit = 60 * float(timeout_min or case["timeout_min"])
        idle_since = needs_since = None
        answered: set = set()
        row["questions"] = 0
        paused_total, pause_at, last_resume = 0.0, None, 0.0
        row["paused_s"] = 0.0
        while True:
            time.sleep(poll_s)
            p = _get(url + "/api/ping", 5)
            if multi:
                # the plan's usage limit stops the kit's queue (by design: it never runs into the wall). An eval waits
                # for the reset, resumes, and leaves the wait out of the run's time — it's the plan, not the kit.
                try:
                    ac = _get(url + "/api/auto-continue", 5)
                except Exception:
                    ac = {}
                why = str(ac.get("stopped_reason") or "")
                limited = (ac.get("stopped") and "limit" in why.lower()) or bool(p.get("queue_paused"))
                if limited:
                    pause_at = pause_at or time.time()
                    if ac.get("stopped") and time.time() - last_resume > 300:
                        last_resume = time.time()
                        try:
                            _post(url + "/api/auto-continue/resume", {})
                        except Exception:
                            pass
                    if time.time() - pause_at > 6 * 3600:
                        row["end"] = "usage-limit"
                        break
                    idle_since = None
                    continue
                if pause_at:
                    paused_total += time.time() - pause_at
                    pause_at = None
                    row["paused_s"] = round(paused_total, 1)
                    row["limit_pauses"] = row.get("limit_pauses", 0) + 1
                if ac.get("stopped"):
                    row["end"] = ("stopped: " + why)[:120]     # the queue stopped for a reason of its own: no point waiting
                    break
            if auto_answer and p.get("needs"):
                try:
                    for c in _get(url + "/api/needs-human", 10) or []:
                        cid = c.get("id")
                        if cid and cid not in answered:
                            answered.add(cid)
                            _post(url + f"/api/needs-human/{cid}/answer", {"answer": NO_ONE})
                            row["questions"] += 1
                except Exception:
                    pass
                p = {**p, "needs": 0}      # answered (or unanswerable): never ends the run as needs-you
            prog = p.get("progress") or {}
            if prog.get("total") and prog.get("done") == prog.get("total") and not p.get("live_runs"):
                row["end"] = "done"
                break
            if not p.get("live_runs"):
                tasks = _get(url + "/api/tasks", 5)
                busy = any((t.get("status") in ("pending", "running", "awaiting_approval")) for t in tasks)
                busy = busy or _in_flight(repo)      # a ticket between stages or waiting on its merge checks
                idle_since = idle_since or time.time()
                if busy:
                    idle_since = time.time()
                if time.time() - idle_since > 300:
                    row["end"] = "stalled"
                    break
            else:
                idle_since = None
            needs_since = (needs_since or time.time()) if p.get("needs") else None
            if needs_since and time.time() - needs_since > 900:
                row["end"] = "needs-you"   # waited 15 min on a person; an eval run has none
                break
            if time.time() - t0 - paused_total > limit:
                row["end"] = "timeout"
                break
        row["time_s"] = round(time.time() - t0 - paused_total, 1)
    except Exception as e:
        row["infra"] = str(e)[:300]
    finally:
        if proc is not None:
            _stop(proc, dpid)
        if log_f:
            log_f.close()
    if not row["infra"]:
        _grade(case, repo, base, row, out_dir, build, k, cost=run_cost)
    if keep:
        row["repo"] = str(repo)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return row


# ---------------- the plain arm: Claude Code without the kit ----------------
PLAIN_PROMPT = ("You are working alone in this repository; no one will answer questions. SPEC.md is the specification and "
                "BACKLOG.md lists the tickets. Implement every ticket in BACKLOG.md, in order, exactly as SPEC.md says. For "
                "each ticket: write the code and your own tests (`node --test` must pass), change that ticket's status in "
                "BACKLOG.md from `todo` to `done`, and commit to git. When something is ambiguous, choose the most "
                "reasonable reading and keep going. Stop when every ticket is done.")


def _claude_exe() -> str:
    """Same resolution as the kit's runner: the npm `claude.cmd` shim can't be exec'd by CreateProcess."""
    exe = shutil.which("claude")
    if exe and os.name == "nt" and exe.lower().endswith((".cmd", ".bat")):
        pkg = Path(exe).resolve().parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if pkg.exists():
            return str(pkg)
    return exe or "claude"


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=20)
    except Exception:
        try:
            _kill_tree(proc)
        except Exception:
            pass


def prepare_plain(case: dict, repo: Path) -> dict:
    """The same starting repo as the kit arm, minus the kit."""
    return _materialize(case, repo)


def stream_cost(path: Path) -> dict:
    """Price a `claude -p --output-format stream-json` transcript exactly as the kit prices its own runs: one turn per
    assistant message id (first seen), through the same ledger."""
    from .ledger import ledger
    turns, seen, res = [], set(), {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if e.get("type") == "assistant":
            m = e.get("message") or {}
            u = m.get("usage") or {}
            mid = m.get("id") or f"anon-{len(turns)}-{len(seen)}"
            if mid in seen or not u:
                continue
            seen.add(mid)
            cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
            turns.append({"agent": "subagent" if e.get("parent_tool_use_id") else "plain",
                          "data": {"model": m.get("model") or "", "in": int(u.get("input_tokens") or 0),
                                   "cr": int(u.get("cache_read_input_tokens") or 0), "cw": int(u.get("cache_creation_input_tokens") or 0),
                                   "c1h": int(cc.get("ephemeral_1h_input_tokens") or 0), "c5m": int(cc.get("ephemeral_5m_input_tokens") or 0),
                                   "out": int(u.get("output_tokens") or 0)}})
        elif e.get("type") == "result":
            res = e
    lg = ledger(turns, None)
    return {"cost": round(float(lg.get("pay") or 0), 4), "tokens": int((lg.get("tokens_in") or 0) + (lg.get("tokens_out") or 0)),
            "turns": len(turns), "caught": 0, "cost_cc": round(float(res.get("total_cost_usd") or 0), 4),
            "result": (res.get("subtype") or "") if res else "",
            "limit": (str(res.get("result") or "")[:200] if res and res.get("is_error") and "limit" in str(res.get("result") or "").lower() else ""),
            "models": sorted({t["data"]["model"] for t in turns if t["data"]["model"]})}


def plain_model() -> str:
    """The kit's heavy model (what its coder and reviewer run on for a standard ticket)."""
    try:
        from .model_routing import load_table
        return str(load_table(None).get("heavy_pool") or "opus")
    except Exception:
        return "opus"


def run_case_plain(case: dict, k: int, build: str, out_dir: Path, timeout_min: float | None = None, keep: bool = False,
                   env: dict | None = None, model: str | None = None) -> dict:
    """One plain Claude Code session over the whole backlog, graded like the kit arm. Never raises."""
    t0 = time.time()
    row = _row(case, k, build, "plain")
    tmp = Path(tempfile.mkdtemp(prefix=f"afk-plain-{case['name']}-"))
    repo = tmp / "repo"
    base = ""
    try:
        pctx = prepare_plain(case, repo)
        base = _git(repo, "rev-parse", "HEAD").strip()
        row["model"] = model or plain_model()
        from . import evalswe
        prompt = evalswe.plain_prompt(case, pctx) if evalswe.is_swe(case) else PLAIN_PROMPT
        cmd = [_claude_exe(), "-p", prompt, "--model", row["model"], "--output-format", "stream-json", "--verbose",
               "--permission-mode", "bypassPermissions"]
        try:   # the same Claude Code flags every kit session gets (settings sources, static prompt)
            from .config_file import lean_flags
            cmd += lean_flags(repo)
        except Exception:
            pass
        out = tmp / "plain.jsonl"
        with open(out, "w", encoding="utf-8") as fh:
            kw = {"start_new_session": True} if os.name != "nt" else {}
            e2 = {k2: v for k2, v in {**os.environ, **(env or {})}.items() if k2 not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")}
            proc = subprocess.Popen(cmd, cwd=str(repo), stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=e2, **kw)
            try:
                proc.wait(timeout=60 * float(timeout_min or case["timeout_min"]))
                row["end"] = "done"
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                row["end"] = "timeout"
        row["time_s"] = round(time.time() - t0, 1)
        if row["end"] == "done":
            sc = stream_cost(out)
            if sc.get("limit"):
                row["infra"] = "plan usage limit hit mid-run: " + sc["limit"][:120]
            elif sc["result"] and sc["result"] != "success":
                row["end"] = sc["result"][:40]
            elif not sc["turns"]:
                row["infra"] = "claude produced no turns: " + out.read_text(encoding="utf-8", errors="replace")[-300:]
    except Exception as e:
        row["infra"] = str(e)[:300]
    if not row["infra"]:
        _grade(case, repo, base, row, out_dir, build, k, cost=lambda r: stream_cost(tmp / "plain.jsonl"))
    if keep:
        row["repo"] = str(repo)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return row


def record(workdir: Path, row: dict) -> Path:
    p = evals_dir(workdir) / "runs" / f"{_safe(row['build'])}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return p


def run(workdir: Path, case_list: list[dict], runs: int = 3, build: str | None = None, port_base: int = 7900,
        parallel: int = 1, settings: dict | None = None, timeout_min: float | None = None, keep: bool = False,
        env: dict | None = None, on_row=None, arm: str = "kit", model: str | None = None) -> list[dict]:
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r} (one of {', '.join(ARMS)})")
    build = build or default_build()
    out_dir = evals_dir(workdir) / "runs"
    jobs = [(c, k) for k in range(1, runs + 1) for c in case_list]   # round-robin: a stopped batch is still balanced
    rows: list[dict] = []

    def one(c, k, port):
        if arm == "plain":
            return run_case_plain(c, k, build, out_dir, timeout_min, keep, env, model)
        return run_case(c, k, build, out_dir, port, settings, timeout_min, keep, env)
    if parallel <= 1:
        for i, (c, k) in enumerate(jobs):
            r = one(c, k, port_base)
            record(workdir, r); rows.append(r)
            on_row and on_row(r)
        return rows
    from concurrent.futures import ThreadPoolExecutor
    import threading
    ports = list(range(port_base, port_base + parallel))
    lock = threading.Lock()

    def job(ck):
        with lock:
            port = ports.pop()
        try:
            r = one(ck[0], ck[1], port)
        finally:
            with lock:
                ports.append(port)
        with lock:
            record(workdir, r); rows.append(r)
            on_row and on_row(r)
        return r
    with ThreadPoolExecutor(max_workers=parallel) as ex:
        list(ex.map(job, jobs))
    return rows


def load_runs(workdir: Path, build: str) -> list[dict]:
    p = evals_dir(workdir) / "runs" / f"{_safe(build)}.jsonl"
    try:
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, ValueError):
        return []


def builds(workdir: Path) -> list[str]:
    d = evals_dir(workdir) / "runs"
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("*.jsonl"):
        rows = load_runs(workdir, p.stem)
        if rows:
            out.append((min(r.get("t", 0) for r in rows), rows[0].get("build") or p.stem))
    return [b for _, b in sorted(out)]


# ---------------- statistics ----------------
def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def fisher_less(k_new: int, n_new: int, k_base: int, n_base: int) -> float:
    """One-sided Fisher exact p: chance of a new pass count this low or lower if both builds were equally good."""
    K, N = k_new + k_base, n_new + n_base
    if not n_new or not n_base:
        return 1.0
    denom = math.comb(N, n_new)
    lo = max(0, K - n_base)
    return min(1.0, sum(math.comb(K, x) * math.comb(N - K, n_new - x) for x in range(lo, k_new + 1)) / denom)


def perm_test(base: list[tuple[str, float]], new: list[tuple[str, float]], worse: str = "lower",
              iters: int = 20000, seed: int = 7) -> float:
    """One-sided p that `new` is worse than `base` (lower or higher mean), permuting build labels within each case."""
    strata: dict[str, list[tuple[int, float]]] = {}
    for s, v in base:
        strata.setdefault(s, []).append((0, v))
    for s, v in new:
        strata.setdefault(s, []).append((1, v))
    strata = {s: xs for s, xs in strata.items() if any(g == 0 for g, _ in xs) and any(g == 1 for g, _ in xs)}
    if not strata:
        return 1.0

    def stat(groups):
        a = [v for xs in groups.values() for g, v in xs if g == 0]
        b = [v for xs in groups.values() for g, v in xs if g == 1]
        d = statistics.fmean(b) - statistics.fmean(a)
        return -d if worse == "lower" else d
    obs = stat(strata)
    rnd = random.Random(seed)
    vals = {s: [v for _, v in xs] for s, xs in strata.items()}
    labels = {s: [g for g, _ in xs] for s, xs in strata.items()}
    hit = 0
    for _ in range(iters):
        g2 = {}
        for s in strata:
            lab = labels[s][:]
            rnd.shuffle(lab)
            g2[s] = list(zip(lab, vals[s]))
        if stat(g2) >= obs - 1e-12:
            hit += 1
    return (hit + 1) / (iters + 1)


def sign_test(wins_a: int, wins_b: int) -> float:
    """Two-sided exact binomial p for wins a vs b (ties left out)."""
    n = wins_a + wins_b
    if not n:
        return 1.0
    k = min(wins_a, wins_b)
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n)


def summary(rows: list[dict]) -> dict:
    good = [r for r in rows if not r.get("infra")]
    n = len(good)
    k = sum(1 for r in good if r.get("ok"))
    lo, hi = wilson(k, n)
    med = lambda xs: round(statistics.median(xs), 3) if xs else 0.0
    return {"runs": n, "infra": len(rows) - n, "cases": len({r["case"] for r in good}), "pass": k,
            "pass_rate": round(k / n, 4) if n else 0.0, "pass_ci": [round(lo, 3), round(hi, 3)],
            "hidden": round(statistics.fmean([r["hidden"] for r in good]), 4) if good else 0.0,
            "cost_median": med([r["cost"] for r in good]), "cost_mean": round(statistics.fmean([r["cost"] for r in good]), 4) if good else 0.0,
            "time_median_s": med([r["time_s"] for r in good]), "caught": sum(r.get("caught", 0) for r in good),
            "tickets_passed": round(statistics.fmean([r.get("tickets_passed", 0) for r in good]), 3) if good else 0.0,
            "tickets_done": round(statistics.fmean([r.get("tickets_done", 0) for r in good]), 3) if good else 0.0,
            "tickets_total": round(statistics.fmean([r.get("tickets_total", 0) for r in good]), 3) if good else 0.0,
            "questions": sum(r.get("questions", 0) for r in good),
            "ends": {e: sum(1 for r in good if r.get("end") == e) for e in sorted({r.get("end") or "?" for r in good})}}


def compare(base_rows: list[dict], new_rows: list[dict], alpha: float = 0.05, cost_tol: float = 0.10,
            iters: int = 20000) -> dict:
    b = [r for r in base_rows if not r.get("infra")]
    n = [r for r in new_rows if not r.get("infra")]
    sb, sn = summary(base_rows), summary(new_rows)
    pick_ = lambda rows, key: [(r["case"], float(r[key])) for r in rows]
    out = {"base": sb, "new": sn, "alpha": alpha, "cost_tol": cost_tol, "metrics": {}, "regressions": [], "improvements": [],
           "shared_cases": sorted({r["case"] for r in b} & {r["case"] for r in n})}
    m = out["metrics"]
    m["pass"] = {"base": sb["pass_rate"], "new": sn["pass_rate"], "delta": round(sn["pass_rate"] - sb["pass_rate"], 4),
                 "p_worse": round(fisher_less(sn["pass"], sn["runs"], sb["pass"], sb["runs"]), 4),
                 "p_better": round(fisher_less(sb["pass"], sb["runs"], sn["pass"], sn["runs"]), 4)}
    keys = [("hidden", "hidden", "lower"), ("cost", "cost", "higher"), ("time_s", "time", "higher")]
    if b and n and all(r.get("tickets_total", 0) > 1 for r in b + n):   # multi-ticket cases: tickets fully passing
        keys.append(("tickets_passed", "tickets", "lower"))
    for key, metric, worse in keys:
        mb = statistics.fmean([r[key] for r in b]) if b else 0.0
        mn = statistics.fmean([r[key] for r in n]) if n else 0.0
        other = "higher" if worse == "lower" else "lower"
        m[metric] = {"base": round(mb, 4), "new": round(mn, 4), "delta": round(mn - mb, 4),
                     "delta_pct": round((mn - mb) / mb, 4) if mb else 0.0,
                     "p_worse": round(perm_test(pick_(b, key), pick_(n, key), worse, iters), 4),
                     "p_better": round(perm_test(pick_(b, key), pick_(n, key), other, iters), 4)}
    for metric in [x for x in (*METRICS, "tickets") if x in m]:
        x = m[metric]
        if x["p_worse"] < alpha and (metric != "cost" or x["delta_pct"] > cost_tol) and metric != "time":
            out["regressions"].append(metric)
        elif x["p_better"] < alpha:
            out["improvements"].append(metric)
    return out


def gate(base_rows: list[dict], new_rows: list[dict], min_runs: int = 10, **kw) -> tuple[bool, str, dict]:
    """(ok, message, comparison). Fails closed: too few runs on either side is a failure, not a pass."""
    c = compare(base_rows, new_rows, **kw)
    if c["base"]["runs"] < min_runs or c["new"]["runs"] < min_runs:
        return False, f"not enough runs to judge (base {c['base']['runs']}, new {c['new']['runs']}, need {min_runs} each)", c
    if len(c["shared_cases"]) < max(1, len({r['case'] for r in new_rows}) // 2):
        return False, "the two builds ran mostly different cases — rerun on the same set", c
    if c["regressions"]:
        return False, "regression: " + ", ".join(f"{x} ({c['metrics'][x]['base']} → {c['metrics'][x]['new']}, p={c['metrics'][x]['p_worse']})"
                                                  for x in c["regressions"]), c
    return True, "no significant regression" + (f"; better on {', '.join(c['improvements'])}" if c["improvements"] else ""), c


def format_compare(c: dict, a: str, b: str) -> str:
    L = [f"{a} → {b}   runs {c['base']['runs']} → {c['new']['runs']}  (infra failures left out: {c['base']['infra']} / {c['new']['infra']})"]
    for metric, unit in (("pass", "pass rate"), ("hidden", "hidden tests"), ("tickets", "tickets passed"), ("cost", "$ per run"), ("time", "seconds")):
        if metric not in c["metrics"]:
            continue
        x = c["metrics"][metric]
        pct = f" ({x['delta_pct']:+.0%})" if x.get("delta_pct") else ""
        flag = " ✗ regression" if metric in c["regressions"] else (" ✓ better" if metric in c["improvements"] else "")
        L.append(f"  {unit:<13} {x['base']:>9} → {x['new']:<9}{pct:<9} p(worse)={x['p_worse']:<7} p(better)={x['p_better']}{flag}")
    return "\n".join(L)


# ---------------- scoreboard ----------------
def per_case(rows: list[dict]) -> dict:
    out = {}
    for r in rows:
        if r.get("infra"):
            continue
        c = out.setdefault(r["case"], {"runs": 0, "pass": 0, "hidden": [], "cost": [], "time": []})
        c["runs"] += 1
        c["pass"] += 1 if r.get("ok") else 0
        c["hidden"].append(r["hidden"]); c["cost"].append(r["cost"]); c["time"].append(r["time_s"])
    return {k: {"runs": v["runs"], "pass": v["pass"], "hidden": round(statistics.fmean(v["hidden"]), 3),
                "cost_median": round(statistics.median(v["cost"]), 3), "time_median_s": round(statistics.median(v["time"]), 1)}
            for k, v in sorted(out.items())}


def pairwise_results(workdir: Path) -> list[dict]:
    d = evals_dir(workdir) / "pairwise"
    out = []
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out


def scoreboard(workdir: Path, out_md: Path | None = None) -> dict:
    bs = builds(workdir)
    data = {"generated": time.strftime("%Y-%m-%d %H:%M"), "builds": [], "cases": {c["name"]: c["title"] for su in SUITES for c in cases(workdir, su)},
            "pairwise": pairwise_results(workdir)}
    for b in bs:
        rows = load_runs(workdir, b)
        data["builds"].append({"build": b, **summary(rows), "per_case": per_case(rows)})
    L = ["# Scoreboard", "",
         "Every number here comes from `afk eval run`: a fresh repo per run, the team works one ticket, hidden tests the "
         "agents never saw grade what landed on main, and the cost is priced from the run's own logged turns. "
         "Pass = every hidden test passed. Intervals are 95% Wilson. Regenerate with `afk eval scoreboard`.", ""]
    if not data["builds"]:
        L += ["_No eval runs yet._ Run `afk eval run --runs 3` (about 10 cases × 3 runs; uses your Claude plan).", ""]
    else:
        L += ["| build | runs | pass rate | 95% CI | hidden tests | median $ / run | median time | review catches |",
              "|---|---:|---:|---|---:|---:|---:|---:|"]
        for x in data["builds"]:
            L.append(f"| {x['build']} | {x['runs']} | {x['pass_rate']:.0%} | {x['pass_ci'][0]:.0%}–{x['pass_ci'][1]:.0%} | "
                     f"{x['hidden']:.0%} | ${x['cost_median']:.2f} | {x['time_median_s'] / 60:.1f} min | {x['caught']} |")
        last = data["builds"][-1]
        L += ["", f"## Per case — {last['build']}", "", "| case | runs | passed | hidden tests | median $ | median time |", "|---|---:|---:|---:|---:|---:|"]
        for k, v in last["per_case"].items():
            L.append(f"| {k} — {data['cases'].get(k, '')} | {v['runs']} | {v['pass']} | {v['hidden']:.0%} | ${v['cost_median']:.2f} | {v['time_median_s'] / 60:.1f} min |")
        if len(data["builds"]) >= 2:
            a, b = data["builds"][-2]["build"], data["builds"][-1]["build"]
            c = compare(load_runs(workdir, a), load_runs(workdir, b), iters=5000)
            L += ["", f"## Latest change — {a} → {b}", "", "```", format_compare(c, a, b), "```"]
    if data["pairwise"]:
        L += ["", "## Pairwise (position-swapped)", "",
              "Each pair of diffs is graded twice with the order swapped; only a preference that survives the swap counts.", "",
              "| A | B | A wins | B wins | ties | order flips | sign-test p |", "|---|---|---:|---:|---:|---:|---:|"]
        for p in data["pairwise"]:
            L.append(f"| {p['a']} | {p['b']} | {p['wins_a']} | {p['wins_b']} | {p['ties']} | {p['flips']} | {p['p']} |")
    md = "\n".join(L) + "\n"
    out_md = out_md or (Path(workdir) / "docs" / "scoreboard.md")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md, encoding="utf-8")
    out_md.with_suffix(".json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data
