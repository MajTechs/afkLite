"""v0.40.2 outcome record — one line per merged ticket, kept for good (the event log is pruned).

`.agentickit/outcomes.jsonl` (gitignored). Written when a ticket merges (and backfilled from whatever the event
log still holds): runs, roles, models, cost and tokens, rework rounds (a reviewer sent the coder back), review
rejections with their reasons, pre-merge checks (did they pass the first time), NEEDS YOU questions, guard blocks,
tool failures, the files the agents read and edited, the files the merge changed, and the lessons injected.
No model calls: everything comes from events, report files and git.

Failures carry a **fingerprint** (`fingerprint()`): the text with paths, line numbers, hex, numbers and quoted
literals normalised, hashed — the same failure in another ticket gets the same hash (exact match only, on purpose:
a fuzzy match would hide a new bug behind an old one).
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

PATH = ".agentickit/outcomes.jsonl"
TICKET = re.compile(r"\b([A-Z][A-Z0-9]*-T\d+(?:\.\d+)?)\b")
REVIEWERS = ("reviewer", "qa", "security-auditor", "ux-reviewer", "code-reviewer")
BAD = ("FAILED", "ISSUES", "BLOCKED", "BLOCK", "REWORK", "FAIL")
_lock = threading.Lock()

# ---------------- fingerprint ----------------
_FRAME_PY = re.compile(r'File "([^"]+)", line \d+, in (\S+)')
_FRAME_JS = re.compile(r"at (?:([\w.$<>\[\]]+) )?\(?([^\s()]+?):\d+(?::\d+)?\)?$")
_ERRLINE = re.compile(r"(\b[A-Z]\w*(?:Error|Exception|Failure)\b|AssertionError|assert |FAILED|Error:|error\[|expected|panicked)",
                      re.I)
_NORM = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "U"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "H"),
    (re.compile(r"\b[0-9a-f]{7,40}\b"), "H"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ][\d:.]+Z?"), "T"),
    (re.compile(r"'[^'\n]{0,200}'|\"[^\"\n]{0,200}\"|`[^`\n]{0,200}`"), "S"),
    (re.compile(r"\b\d+(\.\d+)?\b"), "N"),
    (re.compile(r"\s+"), " "),
]
_PATHISH = re.compile(r"(?:[A-Za-z]:)?(?:[\w.\-]+[\\/])+([\w.\-]+)")


def _short_path(m: re.Match) -> str:
    parts = re.split(r"[\\/]", m.group(0))
    return "/".join(parts[-2:])


def normalise(text: str) -> str:
    t = _PATHISH.sub(_short_path, text or "")
    for rx, rep in _NORM:
        t = rx.sub(rep, t)
    return t.strip()


def _key_lines(text: str) -> list[str]:
    """The parts of a failure that identify it: error lines and the in-app frames nearest the error."""
    lines = [l.rstrip() for l in (text or "").splitlines() if l.strip()]
    frames, errs = [], []
    for l in lines:
        m = _FRAME_PY.search(l)
        if m:
            if "site-packages" not in m.group(1) and "/lib/python" not in m.group(1).replace("\\", "/"):
                frames.append(f"{Path(m.group(1)).name}:{m.group(2)}")
            continue
        m = _FRAME_JS.search(l.strip())
        if m and l.strip().startswith("at "):
            if "node_modules" not in m.group(2) and "node:internal" not in m.group(2):
                frames.append(f"{Path(m.group(2)).name}:{m.group(1) or '?'}")
            continue
        if _ERRLINE.search(l):
            errs.append(normalise(l)[:200])
    return errs[:3] + frames[-3:]


def fingerprint(text: str, kind: str = "check") -> str:
    """Exact-match fingerprint of a failure (`kind` keeps a test failure and a review reason apart). '' for no text."""
    if not (text or "").strip():
        return ""
    key = _key_lines(text) if kind == "check" else []
    basis = "\n".join(key) if key else normalise(text)[:600]
    return hashlib.blake2b(f"{kind}\n{basis}".encode("utf-8", "replace"), digest_size=6).hexdigest()


# ---------------- record ----------------
def _p(workdir: Path) -> Path:
    return Path(workdir) / PATH


def _git(w: Path, *a: str) -> str:
    try:
        r = _bounded(["git", "-C", str(w), *a], capture_output=True, text=True, timeout=20,
                           encoding="utf-8", errors="replace")
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _rel(p: str, w: Path) -> str | None:
    s = re.sub(r"/+", "/", (p or "").replace("\\", "/"))
    m = re.search(r"/\.agentickit/worktrees/[^/]+/(.+)$", s)
    if m:
        return m.group(1)
    wp = Path(w).as_posix().rstrip("/")
    if s.lower().startswith(wp.lower() + "/"):
        return s[len(wp) + 1:]
    if not re.match(r"^[A-Za-z]:/|^/", s):
        return s.removeprefix("./") or None
    return None


_PATH_RE = re.compile(r'"(?:file_path|path|notebook_path)"\s*:\s*"([^"]+)"')


def _ttype(e) -> str:
    return e.type.value if hasattr(e.type, "value") else str(e.type)


def _tasks_for(log, ticket: str) -> list:
    out = []
    try:
        for t in log.list_tasks(limit=3000):
            m = TICKET.search(getattr(t, "title", "") or "")
            if m and m.group(1) == ticket:
                out.append(t)
    except Exception:
        pass
    return out


def _reviews(w: Path, ticket: str) -> list[dict]:
    d = Path(w) / ".brain" / "reports" / ticket
    out = []
    if not d.is_dir():
        return out
    try:
        from .reports import parse_report
    except Exception:
        return out
    for f in sorted(d.glob("*.md")):
        try:
            r = parse_report(f)
        except Exception:
            continue
        role = (r.agent or "").strip()
        if (r.status or "").upper() in BAD and (role in REVIEWERS or role.startswith("lang-")):
            reason = " ".join(x for x in (r.what, r.notes) if x).strip()[:300]
            out.append({"role": role, "status": r.status.upper(), "reason": reason, "fp": fingerprint(reason, "review")})
    return out


def build(workdir: Path, log, ticket: str, commit: str = "", into: str = "", lessons: list | None = None,
          merged_at: str = "") -> dict:
    """The outcome of one merged ticket, from the event log, its report files and git."""
    from .ledger import ledger as _ledger
    w = Path(workdir)
    tasks = _tasks_for(log, ticket)
    tids = [t.id for t in tasks]
    turns, roles, reads, edits = [], [], set(), set()
    rework = asked = guards = tool_fail = 0
    checks, models = [], Counter()
    stage_models: dict[str, Counter] = defaultdict(Counter)   # v0.57 scorecards: model and prompt version per role
    stage_pv: dict[str, str] = {}
    stage_tool: dict[str, str] = {}
    last_role = ""
    started = None
    evs = []
    for tid in tids:
        try:
            evs += log.events_for_task(tid)
        except Exception:
            pass
    evs.sort(key=lambda e: (e.id or 0))   # a ticket's runs in order: a reviewer in one run, the coder redoing it in the next
    if True:
        for e in evs:
            t = _ttype(e)
            d = e.data or {}
            if started is None or (e.ts and e.ts < started):
                started = e.ts
            if t == "agent.turn":
                turns.append(e)
                if d.get("model"):
                    models[str(d["model"])] += 1
                    if e.agent:
                        stage_models[e.agent][str(d["model"])] += 1
            elif t == "agent.started":
                a = e.agent or ""
                if a and d.get("prompt_v"):
                    stage_pv[a] = str(d["prompt_v"])
                if a == "coder" and last_role in REVIEWERS:
                    rework += 1
                if a and a != "manager":
                    roles.append(a)
                    last_role = a if not a.startswith("lang-") else "reviewer"
            elif t == "agent.tool_called":
                tool = d.get("tool")
                if tool in ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit"):
                    raw = d.get("input_full") or d.get("input") or ""
                    raw = raw if isinstance(raw, str) else json.dumps(raw)
                    m = _PATH_RE.search(raw)
                    r = _rel(m.group(1), w) if m else None
                    if r:
                        (reads if tool == "Read" else edits).add(r)
            elif t == "agent.thought" and d.get("cli") and e.agent:   # v0.78 this stage ran on another agent tool
                stage_tool[e.agent] = str(d["cli"])
            elif t in ("needs_human.raised", "hook.permission"):
                asked += 1
            elif t == "guard.blocked":
                guards += 1
            elif t == "agent.tool_failed":
                tool_fail += 1
            elif t == "checks.finished":
                checks.append({"ok": bool(d.get("ok")), "at": e.ts,
                               "failed": [{"name": i.get("name"), "fp": i.get("fp", "")} for i in (d.get("items") or []) if not i.get("ok")]})
    led = _ledger(turns, w) if turns else {"pay": 0.0, "tokens_in": 0, "tokens_out": 0}
    changed = []
    if commit:
        changed = [x for x in _git(w, "diff", "--name-only", f"{commit}^1", commit).splitlines() if x]
    checks.sort(key=lambda c: c["at"] or "")
    return {
        "ticket": ticket, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "merged_at": merged_at or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "started": started, "commit": commit, "into": into,
        "runs": len(tids), "roles": sorted(set(roles)), "models": dict(models),
        "cost": round(float(led.get("pay") or 0), 4), "tokens_in": led.get("tokens_in", 0), "tokens_out": led.get("tokens_out", 0),
        "rework": rework, "reviews": _reviews(w, ticket), "asked": asked, "guard_blocks": guards, "tool_failures": tool_fail,
        "checks": {"runs": len(checks), "first_ok": (checks[0]["ok"] if checks else None),
                   "failed": [f for c in checks for f in c["failed"]]},
        "reads": sorted(reads), "edits": sorted(edits), "changed": changed,
        "lessons": list(lessons or []),
        "stages": {r: dict({"model": (stage_models[r].most_common(1)[0][0] if stage_models.get(r) else ""), "prompt_v": stage_pv.get(r, "")},
                           **({"tool": stage_tool[r]} if r in stage_tool else {}))
                   for r in sorted(set(roles) | set(stage_models))},
        "tools": sorted(set(stage_tool.values())),
    }


def record(workdir: Path, log, ticket: str, commit: str = "", into: str = "", lessons: list | None = None,
           promote: bool = True, merged_at: str = "") -> dict | None:
    """Append the ticket's outcome. Never raises (the merge already happened). `promote` (live merges only):
    notes the ticket changed become verified when you approved the merge (trust.py #5/#7)."""
    try:
        rec = build(workdir, log, ticket, commit, into, lessons, merged_at)
        if promote:
            try:
                from . import trust as _tr
                rec["promoted"] = _tr.promote_on_merge(workdir, ticket, sorted(set(rec["changed"]) | set(rec["edits"])),
                                                       _tr.human_approved(log, ticket))
            except Exception as e:
                print(f"[outcomes] trust promotion skipped for {ticket}: {e}")
        p = _p(workdir)
        p.parent.mkdir(parents=True, exist_ok=True)
        with _lock, open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return rec
    except Exception as e:
        print(f"[outcomes] {ticket}: {e}")
        return None


def load(workdir: Path) -> dict[str, dict]:
    """Latest outcome per ticket."""
    out: dict[str, dict] = {}
    p = _p(workdir)
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
            out[r["ticket"]] = r
        except Exception:
            continue
    return out


def backfill(workdir: Path, log, rebuild: bool = False) -> int:
    """Record merged tickets the event log still knows about but the outcome file doesn't (`rebuild`: re-record
    those too, e.g. after the kit learned to read more from events — the latest line per ticket wins). Returns how many."""
    have = set() if rebuild else set(load(workdir))
    n = 0
    try:
        evs = log.list_events_of_type(["merge.completed"], limit=20000)
    except Exception:
        return 0
    seen = set()
    for e in evs:
        d = e.data or {}
        tk = str(d.get("ticket") or "")
        from .mergeinfo import merge_landed as _landed
        if not tk or tk in have or tk in seen or not _landed(d):
            continue
        seen.add(tk)
        if record(workdir, log, tk, str(d.get("commit") or ""), str(d.get("into") or ""), promote=False, merged_at=str(e.ts or "")):
            n += 1
    return n


def reads(workdir: Path) -> dict[str, set]:
    """Files each ticket's agents read (kept here after the event log forgets them)."""
    return {tk: set(r.get("reads") or []) for tk, r in load(workdir).items() if r.get("reads")}


def _reverted(w: Path, recs: dict) -> set:
    log = _git(w, "log", "--format=%s%n%b%x00", "-n", "3000", "--grep=^Revert", "--regexp-ignore-case")
    out = set()
    for block in log.split("\x00"):
        for tk, r in recs.items():
            c = (r.get("commit") or "")[:7]
            if tk in block or (c and c in block):
                out.add(tk)
    return out


def summary(workdir: Path, days: int | None = None) -> dict:
    """Numbers for the brain page / `afk outcomes`."""
    w = Path(workdir)
    recs = load(w)
    if days:
        from datetime import datetime as _dt
        def _t(x):
            try:
                d = _dt.fromisoformat(str(x).replace("Z", "+00:00"))
                return (d if d.tzinfo else d.astimezone()).timestamp()
            except Exception:
                return 0.0
        cut = time.time() - days * 86400
        recs = {k: v for k, v in recs.items() if _t(v.get("merged_at") or v.get("at")) >= cut}   # when it merged
    n = len(recs)
    if not n:
        return {"tickets": 0}
    rs = list(recs.values())
    with_checks = [r for r in rs if r["checks"]["first_ok"] is not None]
    fps = defaultdict(lambda: {"tickets": set(), "kind": "", "sample": ""})
    for r in rs:
        for f in r["checks"]["failed"]:
            if f.get("fp"):
                x = fps[f["fp"]]; x["tickets"].add(r["ticket"]); x["kind"] = "check"; x["sample"] = x["sample"] or (f.get("name") or "")
        for v in r.get("reviews") or []:
            if v.get("fp"):
                x = fps[v["fp"]]; x["tickets"].add(r["ticket"]); x["kind"] = "review"; x["sample"] = x["sample"] or v.get("reason", "")[:120]
    recurring = sorted(({"fp": k, "kind": v["kind"], "tickets": sorted(v["tickets"]), "sample": v["sample"]}
                        for k, v in fps.items() if len(v["tickets"]) >= 2), key=lambda x: -len(x["tickets"]))
    fam = defaultdict(lambda: {"tickets": 0, "rework": 0, "rejected": 0})
    for r in rs:
        top = max(r["models"].items(), key=lambda kv: kv[1])[0] if r.get("models") else "?"
        try:
            from .ledger import family
            top = family(top)
        except Exception:
            pass
        f = fam[top]; f["tickets"] += 1; f["rework"] += r["rework"]; f["rejected"] += 1 if r.get("reviews") else 0
    tl = defaultdict(lambda: {"tickets": 0, "rework": 0, "rejected": 0, "costs": []})   # v0.78 per agent tool ("claude" = Claude Code only)
    for r in rs:
        for tname in (r.get("tools") or ["claude"]):
            x = tl[tname]; x["tickets"] += 1; x["rework"] += r["rework"]; x["rejected"] += 1 if r.get("reviews") else 0
            if r.get("cost"):
                x["costs"].append(r["cost"])
    by_tool = {k: {"tickets": v["tickets"], "rework_per_ticket": round(v["rework"] / v["tickets"], 2),
                   "rejected_pct": round(100 * v["rejected"] / v["tickets"], 1),
                   "cost_median": round(statistics.median(v["costs"]), 4) if v["costs"] else None} for k, v in tl.items()}
    rev = _reverted(w, recs)
    costs = [r["cost"] for r in rs if r.get("cost")]
    return {
        "tickets": n,
        "checks_first_pass_pct": round(100 * sum(1 for r in with_checks if r["checks"]["first_ok"]) / len(with_checks), 1) if with_checks else None,
        "rework_per_ticket": round(sum(r["rework"] for r in rs) / n, 2),
        "reruns_per_ticket": round(sum(max(0, int(r.get("runs") or 1) - 1) for r in rs) / n, 2),
        "rejected_pct": round(100 * sum(1 for r in rs if r.get("reviews")) / n, 1),
        "asked_pct": round(100 * sum(1 for r in rs if r.get("asked")) / n, 1),
        "cost_median": round(statistics.median(costs), 4) if costs else None,
        "reverted": sorted(rev),
        "recurring": recurring[:10],
        "by_model": dict(fam),
        "by_tool": by_tool,
        "with_reads": sum(1 for r in rs if r.get("reads")),
    }


def report_text(s: dict) -> str:
    if not s.get("tickets"):
        return "No outcomes recorded yet — they're written when a ticket merges (`afk outcomes --backfill` reads what the event log still has)."
    f = lambda x, u="": "—" if x is None else f"{x}{u}"
    L = [f"{s['tickets']} merged tickets recorded",
         f"  checks pass first time  {f(s['checks_first_pass_pct'], '%')}",
         f"  rework per ticket       {s['rework_per_ticket']}",
         f"  extra runs per ticket   {s['reruns_per_ticket']}",
         f"  review rejected         {s['rejected_pct']}%",
         f"  asked you               {s['asked_pct']}%",
         f"  median cost             {'—' if s['cost_median'] is None else '$%.2f' % s['cost_median']}",
         f"  reverted                {len(s['reverted'])}" + (f" ({', '.join(s['reverted'][:8])})" if s['reverted'] else ""),
         f"  with file reads kept    {s['with_reads']}"]
    bt = s.get("by_tool") or {}
    if len(bt) > 1 or (bt and "claude" not in bt):
        L.append("By agent tool (a ticket with a stage on another tool counts for that tool):")
        for k, v in sorted(bt.items(), key=lambda kv: -kv[1]["tickets"]):
            L.append(f"  {k:<12} {v['tickets']} landed · rework {v['rework_per_ticket']} · rejected {v['rejected_pct']}% · "
                     f"median {'—' if v['cost_median'] is None else '$%.2f' % v['cost_median']}")
    if s["recurring"]:
        L.append("Same failure in more than one ticket:")
        for x in s["recurring"]:
            L.append(f"  {x['fp']} {x['kind']:<6} ×{len(x['tickets'])}  {', '.join(x['tickets'][:6])}  {x['sample'][:70]}")
    if s["by_model"]:
        L.append("By main model:")
        for m, v in s["by_model"].items():
            L.append(f"  {m:<10} {v['tickets']} tickets · rework {v['rework']} · rejected {v['rejected']}")
    return "\n".join(L)
