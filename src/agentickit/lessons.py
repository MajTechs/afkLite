"""v0.59 learnings upkeep: routine vs needs-you, area scoping, a token budget in briefs, expiry and a weekly check.

Agents' `LEARNING:` lines are claims (brain.propose). This module decides which claims need you:

  needs you  security / secrets / personal data, merges / gates / verdicts / ledgers, budget / models, deleting or
             bypassing anything, a broad "always / never" rule with nothing concrete in it, a claim that contradicts a
             verified one, or a long one (over LONG_WORDS words — tighten it first)
  routine    everything else: a narrow, concrete tip. Accepted on its own (`brain.auto_accept`, at most
             `auto_accept_per_week`), marked "auto · routine", rejectable in one click, and it expires after
             `auto_expire_days` unless it is proposed again or you keep it in the weekly check.

The rules are fixed and local (no model call), so the same claim always lands in the same place.

Briefs: instead of every agent reading the whole learnings file, each run gets the verified learnings for its area
(the module of the ticket they came from, or a path the run touches), best first, within `learnings_budget_tokens`.
Untagged learnings apply everywhere.

Weekly check (`check_items`): learnings whose named files / symbols are gone, whose source ticket was reverted, that
contradict another, near-duplicates to merge, the week's auto-accepted ones, and a rotating sample of the oldest
unchecked — one NEEDS YOU card, "all still valid" in one click, keep / remove per line on the brain page.
"""
from __future__ import annotations

import re
import subprocess

from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from datetime import datetime, timedelta
from pathlib import Path

LONG_WORDS = 40
SAMPLE = 10
CRITICAL = [
    ("security", r"\b(secur\w*|secret\w*|credential\w*|password\w*|api[- _]?keys?|(?:auth|api|access|bearer|session|csrf|refresh) tokens?\b|auth(?:entic\w*|oriz\w*|\b)|oauth|csrf|xss|"
                 r"injection|sanitis\w*|sanitiz\w*|permission\w*|sandbox\w*)"),
    ("personal data", r"\b(pii|personal data|gdpr|email address\w*|phone numbers?|aadhaa?r|passport|privacy)\b"),
    ("merges and gates", r"\b(merg\w*|(?:done|merge|review|security|kit|the)[- ]gates?\b|verdicts?|ledger\w*|\bPASS\b|"
                         r"handoff cap|approv\w* (?:the |a )?(?:merge|gate|ticket|handoff|PR)|integration branch|force[- ]push|rebase)"),
    ("budget and models", r"(\$\s?\d|\bbudget\w*|\bcosts?\b|\bopus\b|\bsonnet\b|\bhaiku\b|\bfable\b|\btokens? (?:use|spend))"),
    ("deleting or bypassing", r"\b(delet\w*|drop (?:table|column|the)|rm -rf|truncat\w*|wipe\w*|bypass\w*|skip\w*\b[^.]{0,40}?\b"
                              r"(?:checks?|tests?|gates?|reviews?|hooks?|lint)\b|disabl\w* (?:the )?(?:check|test|hook|lint)\w*|--no-verify)"),
]
_CRIT = [(k, re.compile(p, re.I)) for k, p in CRITICAL]
_CONCRETE = re.compile(r"`[^`]+`|\b[\w.-]+/[\w./-]+|\b\w+\.(?:py|go|ts|tsx|js|jsx|json|ya?ml|md|sql|cjs|mjs|css|html|sh|toml)\b")
_BROAD = re.compile(r"^\s*(always|never|every time|in all cases|don'?t ever)\b", re.I)
_NEG = re.compile(r"\b(not|never|no|don'?t|avoid|without|instead of)\b", re.I)


# v0.80.47 (BUGS-T13) a lesson about the kit itself — its gates, guard, ledger, hooks, cards — is a kit issue, not a
# project lesson: agents can't change the kit, and the scan of 18 Nov found such "lessons" spreading wrong workarounds
# (15 contradicting ledger lessons per project around one gate bug).
KIT_RE = re.compile(r"\b(?:done[- ]gate|merge[- ]gate|agentickit|the kit(?:'s)?\b|kit merge|kit guard|the guard\b|(?:run|review|verdict|the|kit)[- ]ledger|ledger (?:line|file|path|entr|pass|verdict)\w*|\.ledger\.md|ledger[- ]only|ledger commit|review pass|security pass|pass lines?\b|"
                    r"afk_\w+\.py|\.claude[\\/]+hooks|needs you card|needs-you card|handoff cap|\{\{ledger\}\}|\.brain[\\/]+runs)", re.I)
# v0.80.47 (BUGS-T14) a lesson about tools, the shell or the OS applies to every ticket, not to the module it was learned on.
TOOL_RE = re.compile(r"\b(?:heredocs?|here-docs?|git[- ]bash|bash tool|powershell|pwsh|cmd\.exe|cygwin|msys|wsl|taskkill|pkill|"
                     r"\bpid\b|shell quoting|quot(?:e|es|ing) in (?:bash|the shell)|crlf|line endings|write tool|edit tool|"
                     r"windows (?:shell|path)s?|path separators?|backslash(?:es)?|start-process|start-sleep|run_in_background|"
                     r"bash timeout|timed out after)\b", re.I)


def about_kit(text: str) -> bool:
    return bool(KIT_RE.search(text or ""))


def is_tool(text: str) -> bool:
    return bool(TOOL_RE.search(text or "")) and not about_kit(text)


def words(t: str) -> int:
    return len(re.findall(r"\S+", t or ""))


def classify(text: str, verified: list[str] | None = None) -> tuple[str, list[str]]:
    """('routine' | 'critical', reasons)."""
    why = [k for k, rx in _CRIT if rx.search(text or "")]
    if _BROAD.search(text or "") and not _CONCRETE.search(text or ""):
        why.append("broad rule")
    if words(text) > LONG_WORDS:
        why.append(f"long ({words(text)} words) — tighten it")
    c = contradicts(text, verified or [])
    if c:
        why.append("contradicts: " + c[:80])
    return ("critical" if why else "routine"), why


def _ws(t: str) -> set:
    return {x for x in re.findall(r"[a-z0-9]+", (t or "").lower()) if len(x) > 2}


def contradicts(text: str, others: list[str]) -> str:
    """The first verified learning about the same thing (word overlap >= 0.5) that says the opposite."""
    A = _ws(text) - {"not", "never", "don", "avoid", "without", "instead"}
    na = bool(_NEG.search(text or ""))
    for o in others:
        if o.strip().lower() == (text or "").strip().lower():
            continue
        B = _ws(o) - {"not", "never", "don", "avoid", "without", "instead"}
        if A and B and len(A & B) / max(1, min(len(A), len(B))) >= .5 and na != bool(_NEG.search(o)):
            return o
    return ""


# ---------------- areas ----------------
def ticket_modules(w: Path) -> dict[str, str]:
    try:
        from .backlog import load_backlog
        return {t.id: (t.module or "") for t in load_backlog(Path(w) / "BACKLOG.md").tickets}
    except Exception:
        return {}


def area(w: Path, tickets: list[str], text: str, mods: dict | None = None) -> dict:
    if is_tool(text):            # v0.80.47 tools / shell / OS: everywhere
        return {"modules": [], "paths": [], "tool": True}
    mods = ticket_modules(w) if mods is None else mods
    m = sorted({mods.get(t, "") for t in tickets if mods.get(t)})
    paths = sorted({p.strip("`") for p in re.findall(r"\b[\w.-]+/[\w./-]+", text or "") if not p.startswith(("http", "www."))})[:6]
    return {"modules": m, "paths": paths}


# ---------------- brief section ----------------
def _pick(w: Path, ticket: str = "", touched: list[str] | None = None, budget_tokens: int | None = None):
    """(lines, ids, left): the verified learnings this run's brief gets, best first, within the token budget."""
    from . import learnstore as _b
    cfg = _b.settings(w)
    budget = int(budget_tokens if budget_tokens is not None else cfg.get("learnings_budget_tokens", 1500) or 0)
    if budget <= 0:
        return [], [], 0
    mods = ticket_modules(w)
    mine = mods.get(ticket, "")
    touched = [p.replace("\\", "/") for p in (touched or [])]
    items = [i for i in _b.load_proposals(w)["items"] if i.get("state") == "verified" and not i.get("check")   # v0.80.76 a check enforces it
             and not (about_kit(i.get("text", "")) and i.get("how") != "by you")]   # v0.80.47 kit issues aren't lessons
    scored = []
    for i in items:
        a = ({"modules": [], "paths": []} if is_tool(i.get("text", ""))
             else i.get("area") or area(w, i.get("tickets", []), i.get("text", ""), mods))
        here = (mine and mine in a["modules"]) or any(t.startswith(p.rstrip("/")) or p.startswith(t) for p in a["paths"] for t in touched)
        everywhere = not a["modules"] and not a["paths"]
        if not (here or everywhere):
            continue
        score = (2 if here else 0) + (2 if i.get("how") == "by you" or i.get("checked") else 0) + (1 if len(i.get("tickets", [])) > 1 else 0)
        scored.append((score, i.get("last") or i.get("first") or "", i))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out, ids, used, left = [], [], 0, 0
    for _, _, i in scored:
        ln = f"- {i['text'].strip()}"
        cost = len(ln) // 4 + 1
        if used + cost > budget:
            left += 1
            continue
        out.append(ln); ids.append(i["id"]); used += cost
    return out, ids, left


def brief_ids(w: Path, ticket: str = "") -> list[str]:
    """v0.80.47 the ids of the learnings this ticket's brief carries (logged per run: delivered vs ignored)."""
    return _pick(w, ticket)[1]


def for_brief(w: Path, ticket: str = "", touched: list[str] | None = None, budget_tokens: int | None = None) -> str:
    """The verified learnings for this run's area, best first, within the token budget (chars / 4). '' when none."""
    out, _ids, left = _pick(w, ticket, touched, budget_tokens)
    if not out:
        return ""
    tail = f"\n({left} more learnings for this area are in `.brain/wiki/learnings.md` — open it only if these don't cover your case.)" if left else ""
    return ("## Learnings for this area (verified lessons from earlier tickets)\n"
            "Apply these where they fit; they are not acceptance criteria.\n" + "\n".join(out) + tail)


# ---------------- staleness ----------------
_SYM = re.compile(r"`([^`\s]{3,80})`")


def _git(w: Path, *args, timeout=20) -> subprocess.CompletedProcess | None:
    try:
        return _bounded(["git", *args], cwd=str(w), capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None


def missing_refs(w: Path, text: str, files: set | None = None) -> list[str]:
    """Files / folders / identifiers the learning names that are nowhere in the repo now."""
    if files is None:
        r = _git(w, "ls-files")
        files = set((r.stdout if r and r.returncode == 0 else "").splitlines())
    gone = []
    for p in sorted({p for p in re.findall(r"\b[\w.-]+/[\w./-]*\w", text or "") if not p.startswith(("http", "www."))}):
        if not any(f == p or f.startswith(p.rstrip("/") + "/") or f.endswith("/" + p) for f in files):
            gone.append(p)
    for s in sorted({m for m in _SYM.findall(text or "")}):
        if " " in s or "/" in s or s.startswith("-"):
            continue
        if re.fullmatch(r"[\w.]+\.(?:py|go|ts|tsx|js|json|ya?ml|md|sql|cjs|css|html|sh|toml)", s):
            if not any(f.endswith(s) for f in files):
                gone.append(s)
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{5,}", s) and ("_" in s or re.search(r"[a-z][A-Z]", s)):
            r = _git(w, "grep", "-q", "-F", "-w", s)
            if r is not None and r.returncode == 1:
                gone.append(s)
    return gone[:5]


def reverted(w: Path, tickets: list[str]) -> list[str]:
    out = []
    for t in tickets[:3]:
        r = _git(w, "log", "--all", "-i", "--format=%h %s", "--grep=^revert", f"--grep={re.escape(t)}", "--all-match", "-n", "1")
        if r and r.returncode == 0 and r.stdout.strip():
            out.append(t)
    return out


# ---------------- weekly check ----------------
def week_key(d: datetime | None = None) -> str:
    y, wk, _ = (d or datetime.now()).isocalendar()
    return f"{y}-W{wk:02d}"


def check_items(w: Path, now: datetime | None = None) -> list[dict]:
    """What this week's check shows: [{id, text, reasons, kind, merge_with?}], most urgent first."""
    from . import learnstore as _b
    now = now or datetime.now()
    data = _b.load_proposals(w)
    ver = [i for i in data["items"] if i.get("state") == "verified"]
    r = _git(w, "ls-files")
    files = set((r.stdout if r and r.returncode == 0 else "").splitlines())
    week_ago = (now - timedelta(days=7)).isoformat(timespec="seconds")
    out: dict[str, dict] = {}

    def add(i, kind, why, **extra):
        x = out.setdefault(i["id"], {"id": i["id"], "text": i["text"], "reasons": [], "kind": kind, "checked": i.get("checked"),
                                     "how": i.get("how", ""), "tickets": i.get("tickets", [])})
        x["reasons"].append(why); x.update(extra)
    for i in ver:
        g = missing_refs(w, i["text"], files)
        if g:
            add(i, "stale", "no longer in the repo: " + ", ".join(g))
        rv = reverted(w, i.get("tickets", []))
        if rv:
            add(i, "stale", "its ticket was reverted: " + ", ".join(rv))
    texts = [i["text"] for i in ver]
    for i in ver:
        c = contradicts(i["text"], [t for t in texts if t != i["text"]])
        if c:
            add(i, "contradicted", "contradicts: " + c[:100])
    seen = set()
    for a in ver:
        for b in ver:
            if a["id"] >= b["id"] or (a["id"], b["id"]) in seen:
                continue
            if _b._similar(a["text"], b["text"]) and not contradicts(a["text"], [b["text"]]):
                seen.add((a["id"], b["id"]))
                add(a, "duplicate", "says the same as: " + b["text"][:100], merge_with=b["id"])
    for i in ver:   # v0.80.47 a verified lesson about the kit: archive it (it is a kit issue, not a project lesson)
        if about_kit(i["text"]) and i.get("how") != "by you":
            add(i, "kit", "about the kit, not this project — it's in kit issues; archive it here")
    for i in ver:
        if i.get("how") == "auto · routine" and (i.get("promoted") or "") >= week_ago:
            add(i, "auto", "accepted on its own this week")
    # v0.80.76 prose is the weakest rule: a learning nobody re-proposed or kept for `learn_age_days` is shown as aging —
    # keep it, remove it, or turn it into a check (lint rule / pre-merge command). Never archived for you.
    age = int(_b.settings(w).get("learn_age_days", 120) or 0)
    if age > 0:
        cut = (now - timedelta(days=age)).isoformat(timespec="seconds")
        for i in ver:
            if i.get("check") or i.get("how") == "auto · routine":
                continue
            if max(i.get("checked") or "", i.get("promoted") or "", i.get("last") or "", i.get("first") or "") < cut:
                add(i, "aging", f"not proposed again or kept in {age} days — keep it, remove it, or make it a check")
    rest = sorted([i for i in ver if i["id"] not in out], key=lambda i: i.get("checked") or i.get("promoted") or i.get("first") or "")
    for i in rest[:SAMPLE]:
        add(i, "sample", "last checked " + ((i.get("checked") or "never")[:10]))
    order = {"kit": 0, "stale": 1, "contradicted": 2, "duplicate": 3, "aging": 4, "auto": 5, "sample": 6}
    return sorted(out.values(), key=lambda x: order.get(x["kind"], 9))


def mark_checked(w: Path, ids: list[str], by: str = "") -> int:
    from . import learnstore as _b
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    with _b._lock:
        data = _b.load_proposals(w)
        for i in data["items"]:
            if i["id"] in ids and i.get("state") == "verified":
                i["checked"] = now; i["checked_by"] = by or "unnamed"
                if i.get("how") == "auto · routine":
                    i["how"] = "auto · kept by you"     # a routine one you kept no longer expires
                n += 1
        _b._save(w, data)
    return n


def as_check(w: Path, lid: str, check: str, by: str = "") -> dict:
    """v0.80.76 the learning is now enforced by a check (its name): it leaves the briefs (the check does the work) and
    never ages. The owner adds the check itself; the kit only records that it exists."""
    from . import learnstore as _b
    check = re.sub(r"\s+", " ", str(check or "")).strip()[:80]
    if not check:
        raise ValueError("name the check that enforces it")
    with _b._lock:
        data = _b.load_proposals(w)
        i = next((x for x in data["items"] if x["id"] == lid), None)
        if not i:
            raise ValueError("no such learning")
        i["check"] = check
        i["checked"] = datetime.now().isoformat(timespec="seconds"); i["checked_by"] = by or "unnamed"
        _b._save(w, data)
    return {"id": lid, "check": check}


def merge(w: Path, keep_id: str, drop_id: str) -> dict:
    """Fold `drop_id` into `keep_id`: tickets and sources move over, the dropped one is archived."""
    from . import learnstore as _b
    with _b._lock:
        data = _b.load_proposals(w)
        k = next((i for i in data["items"] if i["id"] == keep_id), None)
        d = next((i for i in data["items"] if i["id"] == drop_id), None)
        if not k or not d:
            raise ValueError("no such learning")
        for t in d.get("tickets", []):
            if t not in k["tickets"]:
                k["tickets"].append(t)
        k.setdefault("sources", []).extend(x for x in d.get("sources", []) if x not in k.get("sources", []))
        _b._save(w, data)
    archive(w, [drop_id])
    return {"kept": keep_id, "archived": drop_id}


def archive(w: Path, ids: list[str]) -> dict:
    """Archive learnings by their learnings.json id — the matching line in the learnings file goes too."""
    from . import learnstore as _b
    texts = {i["text"] for i in _b.load_proposals(w)["items"] if i["id"] in ids}
    line_ids = [f["id"] for f in _b.filed(w)["items"] if f["text"] in texts]
    return _b.remove(w, list(ids) + line_ids, mode="archive")


def expire(w: Path, now: datetime | None = None) -> list[str]:
    """Routine learnings accepted on their own that nobody confirmed within `auto_expire_days` are archived."""
    from . import learnstore as _b
    days = int(_b.settings(w).get("auto_expire_days", 90) or 0)
    if days <= 0:
        return []
    cut = ((now or datetime.now()) - timedelta(days=days)).isoformat(timespec="seconds")
    old = [i["id"] for i in _b.load_proposals(w)["items"]
           if i.get("state") == "verified" and i.get("how") == "auto · routine" and max(i.get("promoted") or "", i.get("last") or "") < cut]
    if old:
        archive(w, old)
    return old


def backfill(w: Path) -> dict:
    """Claims filed before v0.59: sort them now, and file the routine ones on their own (same weekly cap)."""
    from . import learnstore as _b
    cfg = _b.settings(w)
    cap = int(cfg.get("auto_accept_per_week", 20) or 0)
    now = datetime.now().isoformat(timespec="seconds")
    wk = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    n_auto = n_class = 0
    with _b._lock:
        data = _b.load_proposals(w)
        mods = ticket_modules(w)
        ver = [i["text"] for i in data["items"] if i.get("state") == "verified"]
        used = sum(1 for i in data["items"] if i.get("how") == "auto · routine" and (i.get("promoted") or "") >= wk)
        rows = []
        for i in data["items"]:
            if i.get("state") != "proposed" or "class" in i:
                continue
            i["class"], i["why"] = classify(i["text"], [t for t in ver if t != i["text"]])
            i["area"] = area(w, i.get("tickets", []), i["text"], mods)
            n_class += 1
            if i["class"] == "routine" and cfg.get("auto_accept", True):
                if cap and used >= cap:
                    i["how"] = "waiting: weekly auto-accept cap"
                    continue
                i["state"], i["how"], i["promoted"] = "verified", "auto · routine", now
                rows.append(_b._row(i)); used += 1; n_auto += 1
            elif i["class"] == "critical":
                i["how"] = "needs you: " + ", ".join(i["why"])[:160]
        _b._save(w, data)
        if rows:
            _b._append_verified(w, rows)
    return {"sorted": n_class, "auto": n_auto}


def unclog(w: Path) -> dict:
    """v0.80.47 (BUGS-T13/T14) the queue the 18 Nov scan found stuck: proposals about the kit become kit issues, tool
    lessons apply everywhere, and routine lessons that 2+ tickets proposed are filed now instead of waiting for the
    weekly cap. Critical ones still wait for you. Idempotent."""
    from . import learnstore as _b
    now = datetime.now().isoformat(timespec="seconds")
    out = {"kit": 0, "filed": 0, "tool": 0}
    rows = []
    with _b._lock:
        data = _b.load_proposals(w)
        for i in data["items"]:
            st = i.get("state")
            if st == "proposed" and about_kit(i.get("text", "")):
                i["state"], i["how"] = "kit", "about the kit — in kit issues"   # filed before v0.80.47: no version
                out["kit"] += 1
                continue
            if is_tool(i.get("text", "")) and not (i.get("area") or {}).get("tool"):
                i["area"] = {"modules": [], "paths": [], "tool": True}
                out["tool"] += 1
            if st == "proposed" and i.get("class") == "routine" and len(set(i.get("tickets") or [])) >= 2 \
                    and str(i.get("how", "")).startswith("waiting"):
                i["state"], i["how"], i["promoted"] = "verified", "auto · routine (2+ tickets)", now
                rows.append(_b._row(i))
                out["filed"] += 1
        _b._save(w, data)
    if rows:
        _b._append_verified(w, rows)
    return out


def kit_issues(w: Path) -> list[dict]:
    """v0.80.47 what agents filed about the kit itself (newest first): text, tickets, when."""
    from . import learnstore as _b
    items = [i for i in _b.load_proposals(w)["items"] if i.get("state") == "kit"]
    return sorted(({"id": i["id"], "text": i["text"], "tickets": i.get("tickets", []), "first": i.get("first", ""),
                    "last": i.get("last", "")} for i in items), key=lambda x: x["last"], reverse=True)
