"""v0.63.1 lesson checks (core, free): a lesson agents keep relearning becomes a check run on every merge.

Nothing is added on its own. A verified lesson that came up on MIN_TICKETS tickets is SUGGESTED on a NEEDS YOU card
(at most PER_WEEK a week, never again once you say "never"):

  add pattern check (warn)   when the lesson names code: a rule the kit runs on the ADDED lines of every branch diff
                             (no model): `flag` (text, or /regex/) in files matching `glob`, unless `unless` appears
                             within `within` lines above it
  make a ticket: write a test  a backlog ticket for agents; the test is reviewed and merged like any code
  not now / never for this lesson

Checks live in `.agentickit/lesson-checks.json`; each has its own mode — warn (new checks: an amber "lesson checks"
row on the merge card), block (the merge waits until it passes or you override), off. Settings → Checks & security
lists them. Lessons come from the learnings feature (through ext); with it off no new suggestions are made, and the
checks you already have keep running.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import threading
from datetime import datetime, timedelta
from pathlib import Path

FILE = ".agentickit/lesson-checks.json"
MODES = ("warn", "block", "off")
MIN_TICKETS = 3
PER_WEEK = 2
WITHIN = 10
_lock = threading.RLock()
TICK = re.compile(r"`([^`\n]{2,60})`")
PATHISH = re.compile(r"^(?:[\w.-]+/)+[\w.*-]*$|^[\w.-]+/$|\*")
_NEG = re.compile(r"^\s*(never|don'?t|do not|no|avoid|must not|mustn'?t|stop)\b", re.I)


# ---------------- store ----------------
def _path(w: Path) -> Path:
    return Path(w) / FILE


def load(w: Path) -> dict:
    try:
        d = json.loads(_path(w).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("checks", []); d.setdefault("suggested", {}); d.setdefault("never", [])
    return d


def _save(w: Path, d: dict) -> None:
    p = _path(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")


def card_id(lid: str, week: str = "") -> str:
    return f"lcheck-{lid}.{week}" if week else f"lcheck-{lid}"


# ---------------- a lesson → a pattern ----------------
def derive(text: str) -> dict | None:
    """A pattern check from a lesson's wording, or None when no simple pattern fits (→ suggest a test ticket).

    "Never call `eval(` in `src/`"                    → flag `eval(` in src/
    "Wrap writes to `wallets` in `db.tx()` in `svc/`" → flag `wallets` unless `db.tx(` within 10 lines above"""
    toks = TICK.findall(text or "")
    paths = [t for t in toks if PATHISH.search(t)]
    code = [t for t in toks if t not in paths]
    if not code:
        return None
    glob = paths[0] if paths else ""
    if glob and "*" not in glob:
        glob = glob.rstrip("/") + "/**"
    fix = lambda t: t[:-1] if t.endswith("()") else t   # noqa: E731  `db.tx()` → `db.tx(`
    if _NEG.search(text or ""):
        return {"flag": fix(code[0]), "regex": False, "unless": "", "within": WITHIN, "glob": glob}
    if len(code) >= 2:
        return {"flag": fix(code[0]), "regex": False, "unless": fix(code[1]), "within": WITHIN, "glob": glob}
    return None


def describe(c: dict) -> str:
    s = f"files   {c.get('glob') or 'all changed files'}\nflags   a line with  {c['flag']}"
    if c.get("unless"):
        s += f"\n        with no  {c['unless']}  in the {c.get('within') or WITHIN} lines above"
    return s


def _glob_ok(path: str, glob: str) -> bool:
    if not glob:
        return True
    g = glob.rstrip("/")
    if "*" not in g:
        return path == g or path.startswith(g + "/")
    return fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.replace("/**/", "/")) or fnmatch.fnmatch(path, g.rstrip("*") + "*")


def _match(c: dict, line: str) -> bool:
    if c.get("regex"):
        try:
            return bool(re.search(c["flag"], line))
        except re.error:
            return False
    return c["flag"] in line


def _hit(c: dict, lines: list[str], i: int) -> bool:
    """Line i (0-based) of a file breaks check c."""
    if not _match(c, lines[i]):
        return False
    if c.get("unless"):
        lo = max(0, i - int(c.get("within") or WITHIN))
        if any(c["unless"] in x for x in lines[lo:i + 1]):
            return False
    return True


# ---------------- running ----------------
def _git(target, *a, timeout=60) -> str:
    r = _bounded(["git", "-C", str(target), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.stdout if r.returncode == 0 else ""


def scan(target, from_ref: str, checks: list[dict]) -> list[dict]:
    """[{check, path, line}] — only lines the branch ADDED (old code is not blamed)."""
    from .testguard import TEST_PATH
    live = [c for c in checks if c.get("kind") == "pattern" and c.get("mode") in ("warn", "block") and c.get("flag")]
    if not live:
        return []
    diff = _git(target, "diff", "-U0", "--no-renames", f"HEAD...{from_ref}")
    added: dict[str, set] = {}
    cur, ln = "", 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip(); cur = p[2:] if p.startswith("b/") else ""
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m and cur:
                start, n = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
                added.setdefault(cur, set()).update(range(start, start + n))
    out = []
    for path, nums in added.items():
        if not nums or path.endswith(".md") or path.startswith((".brain/", ".agentickit/")):
            continue
        cs = [c for c in live if _glob_ok(path, c.get("glob", "")) and (not TEST_PATH.search(path) or "test" in c.get("glob", "").lower())]
        if not cs:
            continue
        lines = _git(target, "show", f"{from_ref}:{path}").splitlines()
        for c in cs:
            for n in sorted(nums):
                if 1 <= n <= len(lines) and _hit(c, lines, n - 1):
                    out.append({"check": c["id"], "lesson": c.get("lesson", ""), "path": path, "line": n, "mode": c["mode"]})
    return out


def hits_on(w: Path, c: dict, ref: str = "HEAD", limit: int = 2000) -> int:
    """How many lines of `ref` the check would flag today (shown before you add it, to spot a noisy pattern)."""
    files = [f for f in _git(w, "ls-files").splitlines() if _glob_ok(f, c.get("glob", "")) and not f.endswith(".md")][:limit]
    n = 0
    for f in files:
        try:
            lines = (Path(w) / f).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        n += sum(1 for i in range(len(lines)) if _hit(c, lines, i))
    return n


def gate_row(workdir: Path, target, from_ref: str, ticket: str = "") -> dict | None:
    """The merge card's "lesson checks" row: amber for warn, red (holds the merge) for a blocking check."""
    if not from_ref:
        return None
    d = load(workdir)
    live = [c for c in d["checks"] if c.get("mode") in ("warn", "block")]
    if not live:
        return None
    try:
        hits = scan(target, from_ref, live)
    except Exception as e:
        return {"id": "lesson checks", "ok": True, "warn": True, "detail": f"not run: {e}"[:160]}
    if not hits:
        return {"id": "lesson checks", "ok": True, "detail": f"{len(live)} lesson check(s) kept"}
    with _lock:
        d = load(workdir)
        for c in d["checks"]:
            if any(h["check"] == c["id"] for h in hits):
                st = c.setdefault("stats", {})   # counted once per ticket (the review card and the gate both run this)
                key = ticket or from_ref
                if key not in (st.get("tickets") or []):
                    st["tickets"] = ((st.get("tickets") or []) + [key])[-50:]
                    st["flagged"] = int(st.get("flagged") or 0) + 1
        _save(workdir, d)
    by = {c["id"]: c for c in live}
    block = any(h["mode"] == "block" for h in hits)
    det = "; ".join(f"{h['path']}:{h['line']} — {by[h['check']]['flag']}" + (f" with no {by[h['check']]['unless']} above" if by[h['check']].get('unless') else "")
                    + f" ({h['lesson'] or h['check']} · {'blocking' if h['mode'] == 'block' else 'warning; blocking is off'})" for h in hits[:3])
    return {"id": "lesson checks", "ok": not block, "warn": True, "detail": det + (f" (+{len(hits) - 3})" if len(hits) > 3 else "")}


# ---------------- suggestions ----------------
def _week(now: datetime) -> str:
    y, wk, _ = now.isocalendar()
    return f"{y}-W{wk:02d}"


def candidates(w: Path, now: datetime | None = None) -> list[dict]:
    """Verified lessons on ≥ MIN_TICKETS tickets, not yet a check, suggested or refused — this week's quota at most."""
    from . import ext
    now = now or datetime.now()
    lessons = ext.call("brain.lessons_verified", w, default=[]) or []
    d = load(w)
    wk = _week(now)
    # "not now" in an earlier week → asked again; an unanswered suggestion waits on its card
    done = {c.get("lesson") for c in d["checks"]} | set(d["never"]) | {k for k, v in d["suggested"].items() if v.get("later") in (None, wk)}
    left = PER_WEEK - sum(1 for v in d["suggested"].values() if v.get("week") == wk)
    out = []
    for l in sorted(lessons, key=lambda x: -len(x.get("tickets") or [])):
        if left <= 0:
            break
        if l["id"] in done or len(set(l.get("tickets") or [])) < MIN_TICKETS:
            continue
        pat = derive(l["text"])
        out.append({"lesson": l["id"], "text": l["text"], "tickets": sorted(set(l.get("tickets") or [])), "pattern": pat})
        left -= 1
    return out


def card(w: Path, cand: dict, now: datetime | None = None) -> dict:
    """The hook.permission event data for one suggestion (NEEDS YOU)."""
    n = len(cand["tickets"])
    pat = cand.get("pattern")
    if pat:
        q = f"“{cand['text']}” came up on {n} tickets. Turn it into a check so it is caught on every merge, not just remembered?"
        opts = ["add pattern check (warn)", "make a ticket: write a test", "not now", "never for this lesson"]
        found = "pattern check (warn)\n" + "\n".join("  " + x for x in describe(pat).splitlines())
        try:
            found += f"\n  today   {hits_on(w, pat)} hits on main"
        except Exception:
            pass
    else:
        q = f"“{cand['text']}” came up on {n} tickets. No simple pattern can check this — make a ticket for agents to write a test?"
        opts = ["make a ticket: write a test", "not now", "never for this lesson"]
        found = ""
    return {"id": card_id(cand["lesson"], _week(now or datetime.now())), "ticket": "", "tool": "lessons", "source": "lessoncheck", "question": q, "options": opts,
            "found": found, "sample": [cand["lesson"], str(n)]}


def mark_suggested(w: Path, cand: dict, now: datetime | None = None) -> None:
    now = now or datetime.now()
    with _lock:
        d = load(w)
        d["suggested"][cand["lesson"]] = {"week": _week(now), "at": now.isoformat(timespec="seconds"), "text": cand["text"],
                                          "tickets": cand["tickets"], "pattern": cand.get("pattern")}
        _save(w, d)


def answer(w: Path, cid: str, ans: str, backlog_path: Path | None = None) -> dict:
    """React to a lesson-check card. Returns what was done (merged into the answer reply)."""
    if not cid.startswith("lcheck-"):
        return {}
    lid = cid[len("lcheck-"):].split(".")[0]
    a = (ans or "").strip().lower()
    with _lock:
        d = load(w)
        s = d["suggested"].get(lid) or {}
        if a.startswith("never"):
            if lid not in d["never"]:
                d["never"].append(lid)
            _save(w, d)
            return {"lesson_check": "never"}
        if a.startswith("add pattern") and s.get("pattern"):
            c = add(w, lid, s["text"], s["pattern"], d=d)
            _save(w, d)
            return {"lesson_check": "added", "check": c["id"]}
        if a.startswith("make a ticket"):
            from .backlog import load_backlog
            bl = load_backlog(backlog_path or (Path(w) / "BACKLOG.md"))
            tid = bl.add_ticket(f"Add a test for lesson {lid}: {s.get('text', '')[:90]}", epic="ADHOC", pri="P2",
                                detail=["kind: chore", f"lesson: {lid}",
                                        f"A lesson agents relearned on {', '.join(s.get('tickets') or [])}: “{s.get('text', '').rstrip('.')}”.",
                                        "Write a test (or lint rule) in the project's own suite that fails when this lesson is broken."])
            bl.save()
            d["checks"].append({"id": f"T-{lid}", "lesson": lid, "text": s.get("text", ""), "kind": "test", "ticket": tid,
                                "mode": "warn", "added": datetime.now().isoformat(timespec="seconds")})
            _save(w, d)
            return {"lesson_check": "ticket", "ticket": tid}
        if lid in d["suggested"]:
            d["suggested"][lid]["later"] = _week(datetime.now())   # not now: asked again in a later week
            _save(w, d)
        return {"lesson_check": "later"}


def add(w: Path, lid: str, text: str, pat: dict, mode: str = "warn", d: dict | None = None) -> dict:
    own = d is None
    d = d if d is not None else load(w)
    cid = "C-" + hashlib.sha1(f"{lid}{pat.get('flag')}{pat.get('glob')}".encode()).hexdigest()[:6]
    c = {"id": cid, "lesson": lid, "text": text, "kind": "pattern", "mode": mode if mode in MODES else "warn",
         "flag": str(pat.get("flag") or ""), "regex": bool(pat.get("regex")), "unless": str(pat.get("unless") or ""),
         "within": int(pat.get("within") or WITHIN), "glob": str(pat.get("glob") or ""), "added": datetime.now().isoformat(timespec="seconds"),
         "stats": {}}
    d["checks"] = [x for x in d["checks"] if x["id"] != cid] + [c]
    if own:
        _save(w, d)
    return c


def update(w: Path, cid: str, edit: dict) -> dict:
    """Settings: mode / flag / unless / within / glob of one check."""
    with _lock:
        d = load(w)
        c = next((x for x in d["checks"] if x["id"] == cid), None)
        if c is None:
            raise KeyError(cid)
        if "mode" in edit:
            if edit["mode"] not in MODES:
                raise ValueError(f"mode: one of {', '.join(MODES)}")
            c["mode"] = edit["mode"]
        if c.get("kind") == "pattern":
            for k in ("flag", "unless", "glob"):
                if k in edit:
                    c[k] = str(edit[k] or "").strip()
            if "within" in edit:
                c["within"] = max(1, min(200, int(edit["within"] or WITHIN)))
            if "regex" in edit:
                c["regex"] = bool(edit["regex"])
            if not c.get("flag"):
                raise ValueError("a pattern check needs something to flag")
            if c.get("regex"):
                try:
                    re.compile(c["flag"])
                except re.error as e:
                    raise ValueError(f"not a valid regex: {e}")
        _save(w, d)
        return c


def remove(w: Path, cid: str) -> bool:
    with _lock:
        d = load(w)
        n = len(d["checks"])
        d["checks"] = [x for x in d["checks"] if x["id"] != cid]
        if len(d["checks"]) == n:
            return False
        _save(w, d)
        return True


def listing(w: Path) -> dict:
    d = load(w)
    out = []
    now = datetime.now()
    for c in d["checks"]:
        try:
            age = (now - datetime.fromisoformat(c.get("added") or "")).days
        except ValueError:
            age = None
        out.append({**c, "age_days": age})
    return {"checks": out, "modes": list(MODES), "min_tickets": MIN_TICKETS, "per_week": PER_WEEK}
