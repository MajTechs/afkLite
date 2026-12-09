"""Slice / epic run state + ticket-package prompt (UPGRADES §44/§47/§50).

Per-slice state lives in `.agentickit/slice_state/<ticket>.json`; per-epic hold state in
`<epic>.epic.json`. The kit owns these files; the board (BACKLOG.md) carries only the
status letter, which the daemon re-derives from this state.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard

STATE_DIR = ".agentickit/slice_state"


def _safe(name: str) -> str:
    return "".join(c if (c.isalnum() or c in "-._") else "_" for c in (name or "x"))


class SliceState:
    """`{handoffs, done_gate_blocks, last_outcome, last_reason, last_task_id, sealed, runs[]}`."""

    def __init__(self, workdir: Path, ticket: str, state_dir: str = STATE_DIR):
        self.workdir = Path(workdir)
        self.ticket = ticket
        self.path = self.workdir / state_dir / f"{_safe(ticket)}.json"
        self.data = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d.setdefault("runs", [])
                return d
        except Exception:
            pass
        return {"ticket": self.ticket, "handoffs": 0, "done_gate_blocks": 0,
                "last_outcome": "", "last_reason": "", "last_task_id": "",
                "sealed": None, "runs": []}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")

    @property
    def handoffs(self) -> int:
        return int(self.data.get("handoffs", 0))

    @property
    def sealed(self):
        return self.data.get("sealed")

    def set_sealed(self, value: str) -> None:
        if value and not self.data.get("sealed"):
            self.data["sealed"] = value
            self.save()

    def record_run(self, outcome: str, reason: str = "", task_id: str = "",
                   commit: str = "", branch: str = "", nxt: str = "",
                   gate_blocks: int = 0, merged: dict | None = None) -> None:
        """Append a run entry and update the headline fields. `handoffs` is bumped by the
        caller via bump_handoff(); this only records."""
        entry = {"task_id": task_id, "outcome": outcome, "reason": reason,
                 "commit": commit, "branch": branch, "next": nxt,
                 "gate_blocks": gate_blocks, "t": time.time()}
        if merged:
            entry["merged"] = merged
        self.data.setdefault("runs", []).append(entry)
        self.data["last_outcome"] = outcome
        self.data["last_reason"] = reason
        self.data["last_task_id"] = task_id
        self.data["done_gate_blocks"] = gate_blocks
        self.save()

    def note_failure(self, reason: str) -> tuple[str, int]:
        """v0.24: count the same failure (by signature) for this ticket. Returns (signature, count)."""
        sig = failure_signature(reason)
        sigs = self.data.setdefault("fail_sigs", {})
        sigs[sig] = int(sigs.get(sig, 0)) + 1
        self.save()
        return sig, sigs[sig]

    def bump_handoff(self) -> int:
        self.data["handoffs"] = self.handoffs + 1
        self.save()
        return self.data["handoffs"]

    def reset(self, handoffs: int = 0) -> None:
        self.data["handoffs"] = handoffs
        self.data["done_gate_blocks"] = 0
        self.data["fail_sigs"] = {}        # v0.24: a reset forgives repeated-failure counts too
        self.save()

    def as_dict(self) -> dict:
        return dict(self.data)


def all_states(workdir: Path, state_dir: str = STATE_DIR) -> dict[str, dict]:
    """Every slice state keyed by ticket id (skips epic `.epic.json` files)."""
    out: dict[str, dict] = {}
    d = Path(workdir) / state_dir
    if not d.is_dir():
        return out
    for p in d.glob("*.json"):
        if p.name.endswith(".epic.json"):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            out[data.get("ticket") or p.stem] = data
        except Exception:
            continue
    return out


class EpicState:
    """`<epic>.epic.json {hold, final_ticket, final_commit, review_task_id, review_outcome,
    verify_green}` — the end-of-epic review hold (§50)."""

    def __init__(self, workdir: Path, epic: str, state_dir: str = STATE_DIR):
        self.workdir = Path(workdir)
        self.epic = epic
        self.path = self.workdir / state_dir / f"{_safe(epic)}.epic.json"
        self.data = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
        return {"epic": self.epic, "hold": False, "final_ticket": "", "final_commit": "",
                "review_task_id": "", "review_outcome": "", "verify_green": False}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")

    @property
    def held(self) -> bool:
        """Held while review hasn't finished OR the final merge's verify isn't green."""
        if not self.data.get("hold"):
            return False
        return not (self.data.get("review_outcome") and self.data.get("verify_green"))

    def as_dict(self) -> dict:
        return dict(self.data)


def held_epics(workdir: Path, state_dir: str = STATE_DIR) -> set[str]:
    """Epic ids still on hold (review pending or verify not green)."""
    out: set[str] = set()
    d = Path(workdir) / state_dir
    if not d.is_dir():
        return out
    for p in d.glob("*.epic.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("hold") and not (data.get("review_outcome") and data.get("verify_green")):
            out.add(data.get("epic") or p.name[:-len(".epic.json")])
    return out


TICKET_PACKAGE_CAP = 12 * 1024
BRIEF_CAP = 4 * 1024


def _subst(pattern: str, ticket: str, epic: str) -> str:
    return pattern.replace("{ticket}", ticket).replace("{epic}", epic or ticket)


def _delivered(workdir: Path, dep_id: str, backlog, cfg_slices: dict) -> str:
    """A one-line 'what this dependency delivered': the epic page's `delivered:` line,
    else the ledger's last `merge` PASS, else the newest commit subject naming it, else
    '(no summary)'."""
    import subprocess
    dep = backlog.get(dep_id) if backlog else None
    epic = (dep.parent or dep_id) if dep else dep_id
    page = workdir / _subst(cfg_slices.get("epic_page", ""), dep_id, epic)
    try:
        if page.exists():
            for line in page.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"\s*delivered\s*:\s*(.+)$", line, re.I)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
    ledger = workdir / _subst(cfg_slices.get("progress_log", ".brain/runs/{ticket}.md"), dep_id, epic)
    try:
        if ledger.exists():
            passes = [ln for ln in ledger.read_text(encoding="utf-8", errors="replace").splitlines()
                      if "merge" in ln.lower() and "pass" in ln.lower()]
            if passes:
                return passes[-1].strip()[:160]
    except Exception:
        pass
    try:
        r = _bounded(["git", "-C", str(workdir), "log", "-1", "--format=%s",
                            "--fixed-strings", f"--grep={dep_id}"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()[:160]
    except Exception:
        pass
    return "(no summary)"


def failure_signature(reason: str) -> str:
    """The same failure, whatever the run: numbers, hex ids, timestamps, temp paths and line numbers
    are normalised away before hashing (Orchestrator.inc's nudge signatures, re-done)."""
    import hashlib
    import re as _re
    t = (reason or "").lower()
    t = _re.sub(r"[0-9a-f]{7,40}", "<h>", t)
    t = _re.sub(r"\d+(\.\d+)?", "<n>", t)
    t = _re.sub(r"(/tmp|[a-z]:\\[^ ]*|/var/folders)[^ ]*", "<p>", t)
    t = _re.sub(r"\s+", " ", t).strip()[:400]
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:10]


def ticket_package(workdir: Path, ticket_id: str, resume: dict | None = None,
                   security_line: str = "", merge_mode: str = "agent") -> str:
    """The per-run ticket package injected into the manager prompt (§47). Replaces the §18
    `_ticket_block`. Returns '' for an unknown ticket. Capped at 12 KB."""
    import re as _re
    from .backlog import load_backlog
    from . import taskjson as _tj
    from .config_file import slices_settings
    try:
        bl = load_backlog(workdir / "BACKLOG.md")
    except Exception:
        return ""
    t = bl.get(ticket_id)
    if t is None:
        return ""
    cfg = slices_settings(workdir)
    epic_id = t.parent or ""
    out: list[str] = []
    sibs = None; tsum = None   # v0.23: trimmable spans (sibling list, task summary)
    out.append("## Your ticket (from the board; BACKLOG.md is NOT readable or writable for you)")
    out.append(f"{t.id} | {t.status} | {t.pri} | {t.title} | deps: {', '.join(t.deps) or '-'}")
    if t.detail:
        out += ["  " + dl for dl in t.detail.splitlines()]
    if epic_id:
        n, total = bl.slice_index(ticket_id)
        epic = bl.get(epic_id)
        out.append("")
        out.append(f"epic: {epic_id} (slice {n}/{total})")
        if epic:
            sib0 = len(out)
            for sid in epic.slices:
                s = bl.get(sid)
                mark = " <- you" if sid == ticket_id else ""
                out.append(f"  - {sid} | {s.status if s else '?'} | {s.title if s else ''}{mark}")
            sibs = (sib0, len(out))
    # dependencies
    if t.deps:
        out.append("")
        out.append("## Dependencies")
        for d in t.deps:
            dep = bl.get(d)
            status = (bl.derived_status(dep) if dep and dep.derived else (dep.status if dep else "external"))
            out.append(f"- {d}: {status} — delivered: {_delivered(workdir, d, bl, cfg)}")
    # task list
    tp = t.task_path or _subst(cfg["task_json"], ticket_id, epic_id or ticket_id)
    task_abs = (workdir / tp).resolve()
    out.append("")
    out.append(f"## Task list (edit ONLY passes/evidence): {task_abs}")
    if task_abs.exists():
        tsum = len(out)
        out.append(_tj.summary(task_abs))
    else:
        # v0.27.1: a plain ticket (not a planned slice) has no task JSON. A manager read "no task JSON" as
        # "the done-gate can never pass" and ended HANDOFF on finished work. Say what stands in for it.
        items = [l[2:].strip() for l in (t.detail or "").splitlines() if l.startswith(("- ", "* "))]
        out.append("(no task JSON for this ticket — that is expected for a ticket that is not a planned slice, and is "
                   "not a reason to hand off. The acceptance items below are the list: verify each one and give its "
                   "evidence in the progress log and the RESULT summary.)")
        for x in items:
            out.append(f"- [ ] {x}")
    head_end = len(out)
    # progress log
    plog = (workdir / _subst(cfg["progress_log"], ticket_id, epic_id or ticket_id)).resolve()
    out.append("")
    out.append(f"## Progress log: {plog}")
    # follow-ups
    fups = (workdir / _subst(cfg["followups"], ticket_id, epic_id or ticket_id)).resolve()
    out.append(f"## Follow-ups: {fups}")
    # supervisor answers / brief
    try:
        from .config_file import auto_continue_settings
        brief = workdir / auto_continue_settings(workdir)["brief_dir"] / f"{ticket_id}.md"
        if brief.exists():
            content = brief.read_text(encoding="utf-8", errors="replace")[:BRIEF_CAP]
            out.append("")
            out.append(f"## Supervisor answers / notes: {brief.resolve()}")
            out.append(content.strip())
    except Exception:
        pass
    # resume block (after a handoff)
    if resume:
        out.append("")
        out.append(f"## Resume (handoff {resume.get('handoffs', '?')}/{resume.get('cap', '?')}): "
                   f"{resume.get('reason', '')}")
        if resume.get("next"):
            out.append(f"NEXT: {resume['next']}")
        if resume.get("checkpoint"):
            out.append(f"Last checkpoint ({resume['checkpoint'].get('agent', '')}): {resume['checkpoint'].get('note', '')}")
        if resume.get("commit"):
            out.append(f"Last commit: {resume['commit']}")
        if resume.get("commits"):   # v0.80.69 the work so far, from the branch's commits
            out.append("Done so far (the ticket branch's commits, newest first):")
            out += [f"  - {c}" for c in resume["commits"][:8]]
        if resume.get("merged"):
            m = resume["merged"]
            out.append(f"MERGED ALREADY: {m.get('commit')} is in {m.get('into')} — do NOT merge "
                       f"again; finish the bookkeeping, then RESULT: COMPLETE.")
        else:
            out.append("Uncommitted work may be in the worktree — check `git status` first.")
    try:   # v0.26 plugins' read-only pointers (e.g. the shared brain) — v0.62.1: through ext
        from . import ext as _ext
        out += _ext.call("brain.package_lines", workdir, default=[]) or []
    except Exception:
        pass
    # §56.6 decision register — answers already made for this slice / its epic
    try:
        from . import decisions as _dec
        reg = _dec.active(workdir, [ticket_id, epic_id])
        decs = reg["active"]
        if decs or reg["reversals"]:
            out.append("")
            out.append("## Decisions (already answered — do NOT re-ask)")
            for r in decs[-20:]:
                out.append(f"- Q: {r.get('question','')}\n  A: {r.get('answer','')}")
            for r in reg["reversals"][-5:]:
                out.append(f"- REVERSED on {r['at']}: {r['question']} — was \"{r['was']}\", now \"{r['now']}\" (follow the new answer)")
    except Exception:
        pass
    # merge mode + security
    out.append("")
    out.append(f"## Merge mode: {merge_mode}")
    if security_line:
        out.append(f"## Security: {security_line}")
    return _fit_package(out, head_end, sibs, tsum)


def _fit_package(out: list[str], head_end: int, sibs, tsum) -> str:
    """v0.23: cap at TICKET_PACKAGE_CAP by trimming the least useful parts first — the sibling list,
    then the task summary, then the ticket head — never the tail (paths, supervisor notes, Resume,
    Decisions, merge mode, Security), which is what a resumed run needs most."""
    text = "\n".join(out)
    if len(text) <= TICKET_PACKAGE_CAP:
        return text
    out = list(out)
    if sibs:
        a, b = sibs
        mine = [ln for ln in out[a:b] if ln.endswith("<- you")]
        out[a:b] = mine + [f"  ({b - a - len(mine)} sibling slices omitted)"]
        shift = (b - a) - (len(mine) + 1)
        head_end -= shift
        if tsum is not None and tsum >= b:
            tsum -= shift
    tail = "\n".join(out[head_end:])
    if tsum is not None and len("\n".join(out)) > TICKET_PACKAGE_CAP:
        room = TICKET_PACKAGE_CAP - len(tail) - len("\n".join(out[:tsum])) - 200
        out[tsum] = out[tsum][:max(400, room)] + "\n… (task summary trimmed — read the task file)"
    head = "\n".join(out[:head_end])
    room = TICKET_PACKAGE_CAP - len(tail) - 40
    if len(head) > room:
        head = head[:max(800, room)] + "\n… (truncated)"
    return head + "\n" + tail


def epic_review_prompt(epic: str, first_commit: str, final_commit: str, integration: str,
                       epic_page: str = "") -> str:
    """Read-only whole-feature review prompt (§50)."""
    return (
        f"# Epic-end review: {epic}\n\n"
        f"You are reviewing the WHOLE feature {epic} now that its final slice has merged. "
        f"This is READ-ONLY: do not edit code, do not commit, do not merge.\n\n"
        f"## What to read\n"
        f"- The full diff since the epic began: `git diff {first_commit}..{final_commit}` "
        f"(integration branch `{integration}`, in the main checkout).\n"
        f"- The epic page" + (f" `{epic_page}`" if epic_page else "") + " and every slice's task JSON + follow-ups.\n\n"
        f"## What to report\n"
        f"- BLOCKER / MAJOR findings -> one `NEEDS HUMAN: [SEV] <finding> (<file:line>)` line each "
        f"in `.brain/runs/{epic}.md` (the user decides whether to open a fix slice).\n"
        f"- MINOR findings -> the epic's follow-ups file.\n"
        f"- End with a RESULT block (RESULT: COMPLETE, TICKET: {epic}, SUMMARY: <verdict>).\n"
    )


def timing(state: dict, created_of) -> dict | None:
    """v0.80.18: how long a ticket took — {total_s, working_s, runs}. total: its first run's start to its last recorded
    outcome (the merge, for a done ticket), waits and reruns included. working: the runs themselves added up.
    `created_of(task_id)` -> the run's start as a unix time, or None."""
    from datetime import datetime
    runs = [r for r in (state or {}).get("runs") or [] if r.get("task_id")]
    if not runs:
        return None
    seen, spans = set(), []
    for r in runs:
        tid = r["task_id"]
        try:
            end = float(r.get("t") or 0)
        except (TypeError, ValueError):
            continue
        at = (r.get("merged") or {}).get("at")
        if at:
            try:
                end = max(end, datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp())
            except ValueError:
                pass
        start = created_of(tid)
        if not start or end < start:
            continue
        if tid not in seen:                      # a run's first outcome ends its working time; a later merge does not
            spans.append((start, float(r.get("t") or end)))
            seen.add(tid)
        else:
            spans.append((end, end))
    if not spans:
        return None
    first = min(a for a, _ in spans)
    last = max(b for _, b in spans)
    for r in runs:
        at = (r.get("merged") or {}).get("at")
        if at:
            try:
                last = max(last, datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp())
            except ValueError:
                pass
    working = sum(max(0.0, b - a) for a, b in spans)
    return {"total_s": int(last - first), "working_s": int(min(working, last - first)), "runs": len(seen)}
