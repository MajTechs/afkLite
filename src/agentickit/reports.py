"""Agent report files — the handoff medium between agents, orchi, and you.

Every agent run writes .brain/reports/<TICKET>/NN-<agent>.md with YAML front-matter
(machine-readable: status, next_suggested) and a human-readable body. Orchi reads the
front-matter to decide/propose; you read the body to backtrack.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPORTS_DIR = ".brain/reports"

STATUSES = ("DESIGNED", "BUILT", "PASSED", "FAILED", "CLEAN", "ISSUES",
            "MERGED", "BLOCKED", "PASS", "BLOCK")
TERMINAL_BAD = ("FAILED", "ISSUES", "BLOCKED", "BLOCK")   # orchi escalates on these


# ---- the template agents are told to follow ----

REPORT_TEMPLATE = """---
ticket: {ticket}
agent: {agent}
run: {run:02d}
status: <one of DESIGNED|BUILT|PASSED|FAILED|CLEAN|ISSUES|MERGED|BLOCKED>
branch: <branch name or ->
ts: {ts}
next_suggested: <the specialist that should run next, or - if none/done>
---

## What I did
<two or three sentences, plain language>

## Changed
- <path> — <what changed>

## Verification
<tests run + results, or "n/a">

## Notes / risks
<anything the next agent or the human should know>

## Handoff
<exactly what the next agent should do>
"""


def report_instruction(ticket: str, agent: str, run: int) -> str:
    """The block appended to an agent's prompt telling it to write a report."""
    rel = f"{REPORTS_DIR}/{ticket}/{run:02d}-{agent}.md"
    return (
        f"\n\n## Required: write your report\n"
        f"Before your final line, write a report to `{rel}` using EXACTLY this format:\n\n"
        f"{REPORT_TEMPLATE}\n"
        f"Fill every field. `status` and `next_suggested` must be accurate — orchi reads "
        f"them to decide what happens next. Then end your message with your FINAL: line."
    )


# ---- parsing ----

@dataclass
class Report:
    path: Path
    ticket: str = ""
    agent: str = ""
    run: int = 0
    status: str = ""
    branch: str = ""
    ts: str = ""
    next_suggested: str = ""
    what: str = ""
    changed: list[str] = field(default_factory=list)
    verification: str = ""
    notes: str = ""
    handoff: str = ""
    raw: str = ""

    @property
    def is_bad(self) -> bool:
        return self.status.upper() in TERMINAL_BAD

    @property
    def is_done(self) -> bool:
        return self.next_suggested.strip() in ("", "-", "none", "done")


def parse_report(path: Path) -> Report:
    raw = path.read_text(encoding="utf-8")
    r = Report(path=path, raw=raw)
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    body = raw
    if m:
        fm, body = m.group(1), m.group(2)
        for line in fm.splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip()
            if k == "ticket": r.ticket = v
            elif k == "agent": r.agent = v
            elif k == "run": r.run = int(v) if v.isdigit() else 0
            elif k == "status": r.status = v
            elif k == "branch": r.branch = v
            elif k == "ts": r.ts = v
            elif k == "next_suggested": r.next_suggested = v

    def sect(name: str) -> str:
        mm = re.search(rf"^##\s+{re.escape(name)}\s*\n(.*?)(?=^##\s|\Z)", body, re.S | re.M)
        return mm.group(1).strip() if mm else ""

    r.what = sect("What I did")
    r.changed = [l.lstrip("-* ").strip() for l in sect("Changed").splitlines()
                 if l.strip().startswith(("-", "*"))]
    r.verification = sect("Verification")
    r.notes = sect("Notes / risks") or sect("Notes")
    r.handoff = sect("Handoff")
    return r


# ---- chat summary (one-line status + changed list + suggested next) ----

def summarize_for_chat(r: Report, autonomous: bool) -> str:
    icon = "✗" if r.is_bad else "✓"
    head = f"{icon} {r.ticket} · {r.agent} {r.status}"
    lines = [head]
    if r.verification:
        v = r.verification.replace("\n", " ")
        lines.append(f"   {v[:120]}")
    if r.changed:
        lines.append("   changed:")
        for c in r.changed[:6]:
            lines.append(f"     • {c}")
        if len(r.changed) > 6:
            lines.append(f"     • +{len(r.changed)-6} more")
    if r.is_bad:
        lines.append(f"   ⚠ needs your call — details in {r.path.as_posix()}")
    elif r.is_done:
        lines.append(f"   ticket complete." + ("" if autonomous else " Approve close? [y]"))
    else:
        nxt = r.next_suggested
        if autonomous:
            lines.append(f"   → dispatching {nxt} next")
        else:
            lines.append(f"   suggests: {nxt} next. [y / redirect]")
    return "\n".join(lines)


# ---- per-ticket index maintainer ----

def update_index(workdir: Path, ticket: str) -> Path:
    tdir = workdir / REPORTS_DIR / ticket
    tdir.mkdir(parents=True, exist_ok=True)
    runs = sorted(p for p in tdir.glob("*.md") if p.name != "_index.md")
    rows = []
    last_status = "—"
    for p in runs:
        try:
            r = parse_report(p)
            rows.append(f"| {r.run:02d} | {r.agent} | {r.status} | {r.next_suggested or '-'} | "
                        f"[{p.name}]({p.name}) |")
            last_status = r.status
        except Exception:
            rows.append(f"| ?? | ? | (unparseable) | - | [{p.name}]({p.name}) |")
    idx = tdir / "_index.md"
    idx.write_text(
        f"# {ticket} — run log\n\n"
        f"_last status: **{last_status}** · {len(runs)} run(s) · "
        f"updated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}_\n\n"
        f"| run | agent | status | next | report |\n"
        f"|----|-------|--------|------|--------|\n"
        + ("\n".join(rows) if rows else "| — | — | — | — | — |") + "\n",
        encoding="utf-8")
    return idx


def next_run_number(workdir: Path, ticket: str) -> int:
    tdir = workdir / REPORTS_DIR / ticket
    if not tdir.exists():
        return 1
    nums = [int(m.group(1)) for p in tdir.glob("*.md")
            if (m := re.match(r"(\d+)-", p.name))]
    return (max(nums) + 1) if nums else 1


def latest_report(workdir: Path, ticket: str) -> Report | None:
    tdir = workdir / REPORTS_DIR / ticket
    if not tdir.exists():
        return None
    runs = sorted((p for p in tdir.glob("*.md") if p.name != "_index.md"),
                  key=lambda p: p.name)
    return parse_report(runs[-1]) if runs else None
