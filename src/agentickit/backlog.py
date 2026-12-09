"""BACKLOG.md parser/writer — same format as the backlog-kit.

Format:
  ## <EPIC-ID> — <Epic title>
  - <TICKET-ID> | <status> | <P0|P1|P2> | <title> | deps: <id,id or ->
    (title: one line, 80 chars or less — the spec goes in indented detail lines below it)

Statuses: todo | in_progress | done | blocked (aliases normalized).
Prose and <!-- comments --> are preserved verbatim on writes.
"""
from __future__ import annotations
from .fsutil import read_text as _fsread, replace as _fsreplace

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

ALIAS = {"wip": "in_progress", "doing": "in_progress", "in-progress": "in_progress",
         "in progress": "in_progress", "progress": "in_progress",
         "complete": "done", "completed": "done", "merged": "done",
         # UPGRADES §44: HANDOFF is a first-class state (a slice run that stopped short
         # and was re-queued). Aliases so an agent's wording still parses.
         "hand-off": "handoff", "handed_off": "handoff", "handed-off": "handoff"}
VALID = ("todo", "in_progress", "done", "blocked", "handoff")

TICKET_RE = re.compile(r"^(\s*[-*]\s+)(.+)$")
EPIC_RE = re.compile(r"^##\s+(.+)$")


SAFE_ID_RE = re.compile(r"^(?:\[[ xX]\]\s+)?[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")   # a leading checkbox is tolerated (old boards)

def norm_status(s: str) -> str:
    s = (s or "").strip().lower()
    s = ALIAS.get(s, s)
    return s if s in VALID else "todo"


@dataclass
class Ticket:
    id: str
    status: str
    pri: str = ""
    title: str = ""
    deps: list[str] = field(default_factory=list)
    epic: str = ""
    line_no: int = -1   # index into the file's lines (for in-place updates)
    detail: str = ""    # indented lines under the ticket (acceptance criteria etc.)
    module: str = ""    # from a "module: <name>" detail line
    # --- UPGRADES §44: epics / slices ---
    parent: str = ""        # epic id for a slice (from "<EPIC>.<n>" id or an "epic: <ID>" line)
    slices: list[str] = field(default_factory=list)  # slice ids (epics only), derived order
    derived: bool = False   # True for an epic whose status is computed from its slices
    task_path: str = ""     # "task: <path>" detail line — the slice's task JSON
    final: bool = False     # "final: true" — the last slice of the epic (triggers §50)
    kind: str = ""          # "kind: bug" etc.
    tier: str = ""          # "tier: light|standard|full" (v0.73.1: read for the lane rule)
    lane: str = ""          # "lane: main|small" — auto-continue's lane, decided when the ticket is created (v0.73.1)
    handoffs: int = 0        # filled from slice state by the daemon (not parsed)
    last_reason: str = ""    # filled from slice state by the daemon


SMALL_KINDS = {"docs", "doc", "chore"}


def decide_lane(tier: str, kind: str, open_deps) -> str:
    """v0.73.1 auto-continue lane for a new ticket: small runs next to main, so only light work goes there — tier
    `light`, or a docs / chore ticket that isn't `full` — and only when it waits on nothing unfinished. A bug or UI
    change goes small only when it's light (some bugs take an afternoon). Everything else: main."""
    tier, kind = (tier or "").lower(), (kind or "").lower()
    if open_deps:
        return "main"
    if tier == "light" or (kind in SMALL_KINDS and tier != "full"):
        return "small"
    return "main"


def queue_ticket(workdir, tid: str, lane: str, only_if_auto: bool = False) -> bool:
    """Append a ticket to an auto-continue lane (once). only_if_auto: only when auto_continue.queue_new is on."""
    from .config_file import auto_continue_settings, set_section_option
    from pathlib import Path as _P
    ac = auto_continue_settings(_P(workdir))
    if only_if_auto and not ac.get("queue_new"):
        return False
    lanes = {"main": list(ac["lanes"]["main"]), "small": list(ac["lanes"]["small"])}
    if tid in lanes["main"] or tid in lanes["small"]:
        return False
    ln = lanes["small" if lane == "small" else "main"]
    # v0.75.1: by priority — after every ticket of the same or a higher priority, before the first lower one. The
    # order of what is already in the lane (yours) never changes.
    try:
        bl = load_backlog(_P(workdir) / "BACKLOG.md")
        pr = {t.id: pri_rank(t.pri) for t in bl.tickets}
        mine = pr.get(tid, 2)
        at = next((i for i, x in enumerate(ln) if pr.get(x, 2) > mine), len(ln))
    except Exception:
        at = len(ln)
    ln.insert(at, tid)
    set_section_option(_P(workdir), "auto_continue", "lanes", lanes)
    return True


def pri_rank(p) -> int:
    m = re.match(r"\s*P?(\d)", str(p or ""), re.I)
    return int(m.group(1)) if m else 2


def lane_of(t: "Ticket", bl: "Backlog | None" = None) -> str:
    """The ticket's lane: its `lane:` line when it has one (yours wins), else the rule on its tier / kind / deps."""
    if t.lane in ("main", "small"):
        return t.lane
    open_deps = [d for d in t.deps if not bl or bl.get(d) is None or bl.get(d).status != "done"] if bl else list(t.deps)
    return decide_lane(t.tier, t.kind, open_deps)



TITLE_MAX = 80   # v0.73.7: a ticket title is one short line; the spec goes in its detail lines
_BOUND = re.compile(r"(?:[.;](?=\s+[A-Z0-9(\"'`])|:(?=\s)|\s[—–](?=\s)|\s-(?=\s))")


def split_title(text: str, limit: int = TITLE_MAX) -> tuple[str, list[str]]:
    """v0.73.7: a title over `limit` chars → (short title, detail lines), losing nothing. The title is the text up to
    the first sentence / clause end (`. ` `; ` `: ` ` — `) that falls between 25 chars and the limit; the rest becomes
    detail lines, one per sentence. No such break → the title is cut at a word and the detail keeps the full text.
    By rule only (no model call)."""
    t = " ".join(str(text or "").split())
    if len(t) <= limit:
        return t, []
    cut = next((m for m in _BOUND.finditer(t) if 25 <= m.start() <= limit), None)
    if cut:
        title, rest = t[:cut.start()].rstrip(" .;:"), t[cut.end():].strip()
    else:
        sp = t.rfind(" ", 0, limit - 1)
        title, rest = t[:sp if sp > 25 else limit - 1].rstrip(" ,;:(") + "…", t
    lines = [x.strip() for x in re.split(r"(?<=[.;])\s+(?=[A-Z(])", rest) if x.strip()]
    return title, lines


META_KEYS = ("module", "lane", "tier", "kind", "effort", "merge", "source", "task", "epic", "human_hours", "deps", "model",
             "heavy", "branch", "slices", "parent", "skills", "skill")
_META = re.compile(r"^\s*(?:%s)\s*:" % "|".join(META_KEYS), re.I)
_OPTION = re.compile(r"^\s*(?:%s)\s*:" % "|".join(META_KEYS + ("worktree", "agent", "provider", "auto", "status", "pri")), re.I)


def _id_highwater(backlog_path: Path, epic: str, seen: int, save: bool = False) -> int:
    """max(seen, the highest ticket number ever given in `epic`); with save, remember `seen`."""
    import json
    p = Path(backlog_path).parent / ".agentickit" / "ticket_ids.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    hw = max(int(seen), int(d.get(epic) or 0))
    if save and int(d.get(epic) or 0) != hw:
        d[epic] = hw
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            _fsreplace(tmp, p)
        except OSError:
            pass
    return hw


def looks_like_option(line: str) -> bool:
    """v0.80: text from outside (an issue, a Jira item, a Notion page) that reads as a ticket option line —
    `merge: auto`, `tier: light`, `skills: x`, `worktree: main` — would switch gates off. Importers drop such bullets."""
    return bool(_OPTION.match(str(line or "").replace("**", "").replace("`", "")))


def ticket_skills(text: str) -> dict[str, list[str]]:
    """v0.73.13: a ticket's `skills:` line — `skills: a, b` (every stage) or `skills: coder=a, b; reviewer=c` (per stage,
    mixed allowed). {"*": [...], "<role>": [...]}."""
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"(?im)^\s*(?:[-*•]\s*)?skills?\s*:\s*(.+)$", text or ""):
        for part in re.split(r"\s*;\s*", m.group(1).strip()):
            role, _, names = part.partition("=") if "=" in part else ("*", "", part)
            role = role.strip().lower() or "*"
            for n in re.split(r"[\s,]+", names.strip()):
                n = n.strip().strip("`'\"")
                if re.match(r"^[A-Za-z0-9][\w.:-]{0,63}$", n) and n not in out.setdefault(role, []):
                    out[role].append(n)
    return {k: v for k, v in out.items() if v}


def skills_for(text: str, role: str) -> list[str]:
    sk = ticket_skills(text)
    fam = "reviewer" if role.startswith("lang-") or role in ("security-auditor",) else role
    return list(dict.fromkeys(sk.get("*", []) + sk.get(role, []) + (sk.get(fam, []) if fam != role else [])))


def content_lines(detail: str) -> list[str]:
    """v0.73.9: the ticket's detail lines that say something (not module: / lane: / tier: … metadata)."""
    return [x.strip() for x in (detail or "").splitlines() if x.strip() and not _META.match(x)]


def ticket_warnings(t: "Ticket", installed: set | None = None) -> list[str]:
    """v0.73.9: what makes a ticket a weak prompt — warn only, never blocks. Done / derived tickets are left alone.
    v0.73.13: with `installed` (skill names), a `skills:` name that isn't installed is flagged."""
    if t is None or t.status == "done" or getattr(t, "derived", False):
        return []
    out = []
    if installed is not None:
        miss = sorted({n for v in ticket_skills(t.detail).values() for n in v} - set(installed))
        if miss:
            out.append("unknown skill: " + ", ".join(miss[:4]))
    if len(t.title) > TITLE_MAX:
        out.append("long title")
    lines = content_lines(t.detail)
    if not lines:
        out.append("no acceptance lines")
    elif len(lines) < 2:
        out.append("one detail line")
    return out


def merge3(base: list[str], ours: list[str], theirs: list[str]) -> list[str] | None:
    """Apply ours' changes (relative to base) onto theirs. None when a changed region of ours was also changed in
    theirs (or can't be located there)."""
    import difflib
    if ours == base:
        return list(theirs)
    m2 = {}
    for a, b, n in difflib.SequenceMatcher(None, base, theirs, autojunk=False).get_matching_blocks():
        for k in range(n):
            m2[a + k] = b + k
    out = list(theirs)
    ops = [o for o in difflib.SequenceMatcher(None, base, ours, autojunk=False).get_opcodes() if o[0] != "equal"]
    for tag, i1, i2, j1, j2 in reversed(ops):
        if i2 > i1:   # replace / delete: every base line in the region must still be there, together
            idx = [m2.get(i) for i in range(i1, i2)]
            if None in idx or idx != list(range(idx[0], idx[0] + len(idx))):
                return None
            out[idx[0]:idx[-1] + 1] = ours[j1:j2]
        else:         # insert before base line i1 (or at the end)
            if i1 < len(base):
                if i1 not in m2:
                    return None
                at = m2[i1]
            else:
                at = len(out) if not base or (len(base) - 1) in m2 else None
                if at is None:
                    return None
                if base and m2[len(base) - 1] != len(theirs) - 1:
                    at = m2[len(base) - 1] + 1
            out[at:at] = ours[j1:j2]
    return out


class _file_lock:
    """A lock file next to BACKLOG.md (O_EXCL), so two writers don't interleave; a lock older than 30 s is stale."""

    def __init__(self, path: Path, wait: float = 10.0):
        self.lock = Path(str(path) + ".lock")
        self.wait = wait
        self.fd = None

    def __enter__(self):
        import time as _t
        end = _t.time() + self.wait
        while True:
            try:
                self.fd = os.open(str(self.lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if _t.time() - self.lock.stat().st_mtime > 30:
                        self.lock.unlink()
                        continue
                except OSError:
                    pass
                if _t.time() > end:
                    return self   # never block the kit forever on a stuck lock: write anyway
                _t.sleep(0.05)
            except OSError:
                return self       # read-only folder etc.: carry on without the lock

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                os.close(self.fd)
                self.lock.unlink()
            except OSError:
                pass
        return False


@dataclass
class Backlog:
    path: Path
    lines: list[str]
    tickets: list[Ticket]

    def get(self, ticket_id: str) -> Ticket | None:
        for t in self.tickets:
            if t.id == ticket_id:
                return t
        return None

    def for_module(self, module: str | None) -> "Backlog":
        """View filtered to a module (tickets tagged module: X). None = all."""
        if not module:
            return self
        kept = [t for t in self.tickets if t.module == module.lower()]
        return Backlog(path=self.path, lines=self.lines, tickets=kept)

    def by_status(self, status: str) -> list[Ticket]:
        return [t for t in self.tickets if t.status == status]

    def deps_met(self, t: Ticket) -> bool:
        """True if all id-like deps are done. Free-text deps (e.g. 'account approval')
        are treated as external blockers -> not met unless status is manually changed.
        §44: a dep on an EPIC is met only when the epic is derived-done."""
        for d in t.deps:
            dep = self.get(d)
            if dep is None:
                return False  # free-text/external dep — human must unblock
            if dep.derived:
                if self.derived_status(dep) != "done":
                    return False
            elif dep.status != "done":
                return False
        return True

    def next_workable(self) -> Ticket | None:
        """Highest-priority todo ticket whose deps are met. P0 < P1 < P2 < none.
        §44: epic rows are never started (they are worked as their slices)."""
        def pri_key(t: Ticket) -> int:   # v0.77.6 the one priority rule (a ticket with no priority counts as P2)
            return pri_rank(t.pri)
        candidates = [t for t in self.by_status("todo")
                      if not t.derived and self.deps_met(t)]
        candidates.sort(key=pri_key)
        return candidates[0] if candidates else None

    # --- UPGRADES §44: epics / slices ---

    def slice_index(self, slice_id: str) -> tuple[int, int]:
        """(n, total) position of a slice within its epic (1-based); (0, 0) if not a slice."""
        t = self.get(slice_id)
        if not t or not t.parent:
            return (0, 0)
        epic = self.get(t.parent)
        order = epic.slices if epic else [s.id for s in self.tickets if s.parent == t.parent]
        try:
            return (order.index(slice_id) + 1, len(order))
        except ValueError:
            return (0, len(order))

    def derived_status(self, epic: Ticket | str) -> str:
        """Epic status computed from its slices:
          done        when every slice is done
          in_progress when any slice is in_progress/handoff, or some are done
          blocked     when any slice is blocked and none is live
          else        todo"""
        e = self.get(epic) if isinstance(epic, str) else epic
        if e is None:
            return "todo"
        kids = [s for s in self.tickets if s.parent == e.id]
        if not kids:
            return e.status
        states = [s.status for s in kids]
        if all(s == "done" for s in states):
            return "done"
        live = any(s in ("in_progress", "handoff") for s in states)
        some_done = any(s == "done" for s in states)
        if live or some_done:
            return "in_progress"
        if any(s == "blocked" for s in states):
            return "blocked"
        return "todo"

    def sync_epics(self, hold: set[str] | None = None) -> list[str]:
        """Rewrite epic rows whose status differs from their derived status. `hold` = epic
        ids that must stay in_progress (waiting for the epic-end review, §50). Returns the
        ids rewritten."""
        hold = hold or set()
        changed = []
        for t in self.tickets:
            if not t.derived:
                continue
            want = "in_progress" if t.id in hold else self.derived_status(t)
            if want != t.status:
                if self.set_status(t.id, want):
                    changed.append(t.id)
        return changed

    def set_status(self, ticket_id: str, status: str) -> bool:
        """Update a ticket's status in-place in the raw line. Returns success."""
        t = self.get(ticket_id)
        if not t or t.line_no < 0:
            return False
        status = norm_status(status)
        line = self.lines[t.line_no]
        m = TICKET_RE.match(line)
        if not m:
            return False
        prefix, body = m.group(1), m.group(2)
        parts = [p.strip() for p in body.split("|")]
        if len(parts) < 2:
            return False
        parts[1] = status
        self.lines[t.line_no] = prefix + " | ".join(parts)
        t.status = status
        return True

    def update_ticket(self, ticket_id: str, title: str | None = None,
                      detail: str | None = None) -> bool:
        """Edit a ticket's title and/or detail lines in place (dashboard ticket editor,
        UPGRADES §21). Format rules kept so the parser re-reads it identically:
          - title: single line, no '|' (field separator)
          - detail: each line written as '  <text>' (2-space indent); a leading '- '/'* '
            bullet becomes '• ' (an indented dash line is parsed as a ticket line and
            silently detaches the rest of the criteria); leading '#' is stripped (would
            become an epic heading); blank lines dropped
          - the ticket's existing 'module: X' line is preserved as the first detail line
            unless the new detail carries its own module line
        Returns False if the ticket line cannot be found/parsed."""
        t = self.get(ticket_id)
        if not t or t.line_no < 0:
            return False
        line = self.lines[t.line_no]
        m = TICKET_RE.match(line)
        if not m:
            return False
        prefix, body = m.group(1), m.group(2)
        parts = [p.strip() for p in body.split("|")]
        if title is not None:
            new_title = " ".join(title.replace("|", "/").split())
            if not new_title:
                return False
            idx = next((i for i, f in enumerate(parts[2:], start=2)
                        if not re.match(r"^[Pp][0-3]$", f) and not re.match(r"^deps?:", f, re.I)),
                       None)
            if idx is None:
                parts.append(new_title)
            else:
                parts[idx] = new_title
            self.lines[t.line_no] = prefix + " | ".join(parts)
            t.title = new_title
        if detail is not None:
            out: list[str] = []
            has_module = False
            for raw in detail.splitlines():
                s = raw.strip()
                if not s:
                    continue
                s = re.sub(r"^[-*]\s+", "• ", s)
                s = s.lstrip("#").strip() or s
                if re.match(r"^module\s*:\s*\S+\s*$", s, re.I):
                    has_module = True
                out.append("  " + s)
            if t.module and not has_module:
                out.insert(0, f"  module: {t.module}")
            # Existing detail block = consecutive indented/blank lines after the ticket
            # line; trailing blank lines stay outside the block.
            end = t.line_no
            j = t.line_no + 1
            while j < len(self.lines):
                ln = self.lines[j]
                if ln.strip() == "":
                    j += 1
                    continue
                if ln.startswith((" ", "\t")) and not TICKET_RE.match(ln):
                    end = j
                    j += 1
                    continue
                break
            self.lines[t.line_no + 1:end + 1] = out
            t.detail = "\n".join(x.strip() for x in out)
        return True

    def add_ticket(self, title: str, epic: str = "ADHOC", pri: str = "P1", deps: list[str] | None = None,
                   detail: list[str] | None = None, epic_title: str = "Dashboard tasks") -> str:
        """v0.34: append a ticket to an epic (created at the end of the file if missing). Returns the new id
        (<EPIC>-T<n>, one past the highest in that epic). Detail lines are written 2-space indented."""
        title = " ".join(str(title).replace("|", "/").split())
        if not title:
            raise ValueError("title required")
        title, extra = split_title(title)   # v0.73.7: a long title keeps its first clause; the rest moves to detail
        detail = extra + list(detail or [])
        epic = re.sub(r"[^A-Za-z0-9-]", "", epic or "ADHOC") or "ADHOC"
        pri = pri.upper() if re.match(r"^[Pp][0-3]$", pri or "") else "P1"
        nums = [int(m.group(1)) for t in self.tickets for m in [re.match(rf"^{re.escape(epic)}-T(\d+)$", t.id)] if m]
        # v0.80.5 ids are not reused: a deleted E1-T7 used to give the next ticket the same id — and with it the old
        # one's ledger, branch, slice state and outcome. The highest number ever given per epic is remembered.
        hw = _id_highwater(self.path, epic, max(nums, default=0))
        tid = f"{epic}-T{hw + 1}"
        _id_highwater(self.path, epic, hw + 1, save=True)
        dl = []
        for raw in detail or []:
            x = re.sub(r"^[-*]\s+", "• ", str(raw).strip()).lstrip("#").strip()
            if x:
                dl.append("  " + x)
        if not any(re.match(r"^\s*lane\s*:", x, re.I) for x in dl):   # v0.73.1: the lane is decided when it's created
            kv = {m.group(1).lower(): m.group(2).lower() for x in dl for m in [re.match(r"^\s*(tier|kind)\s*:\s*(\S+)", x, re.I)] if m}
            open_deps = [d for d in (deps or []) if d and (self.get(d) is None or self.get(d).status != "done")]
            dl.append("  lane: " + decide_lane(kv.get("tier", ""), kv.get("kind", ""), open_deps))
        row = f"- {tid} | todo | {pri} | {title} | deps: {','.join(d for d in (deps or []) if d) or '-'}"
        try:   # v0.73.1: auto_continue.queue_new — off by default: nothing starts that you didn't put in a lane
            lane = next(m.group(1).lower() for x in dl for m in [re.match(r"^\s*lane\s*:\s*(main|small)", x, re.I)] if m)
            queue_ticket(self.path.parent, tid, lane, only_if_auto=True)
        except Exception:
            pass
        head = next((i for i, ln in enumerate(self.lines)
                     if EPIC_RE.match(ln) and (re.sub(r"\s*[—\-|].*$", "", EPIC_RE.match(ln).group(1)).strip() == epic)), None)
        if head is None:
            while self.lines and self.lines[-1].strip() == "":
                self.lines.pop()
            self.lines += ["", f"## {epic} — {epic_title}", row, *dl, ""]
        else:
            end = next((i for i in range(head + 1, len(self.lines)) if EPIC_RE.match(self.lines[i])), len(self.lines))
            while end - 1 > head and self.lines[end - 1].strip() == "":
                end -= 1
            self.lines[end:end] = [row, *dl]
        return tid

    EDIT_META = ("module", "kind", "tier", "effort", "merge", "lane", "skills")

    def dep_cycle(self, ticket_id: str, deps: list[str]) -> list[str]:
        """v0.76.4: the loop `ticket_id` would join if it waited on `deps` ([] = none), e.g. [A, B, A]."""
        graph = {t.id: list(t.deps) for t in self.tickets}
        graph[ticket_id] = list(deps)
        stack = [(d, [ticket_id, d]) for d in deps]
        seen: set[str] = set()
        while stack:
            node, path = stack.pop()
            if node == ticket_id:
                return path
            if node in seen:
                continue
            seen.add(node)
            stack += [(n, path + [n]) for n in graph.get(node, [])]
        return []

    def edit_full(self, ticket_id: str, title: str, body: str, meta: dict, pri: str | None = None,
                  deps: list[str] | None = None, epic: str | None = None) -> str:
        """v0.76.4 board editor: everything the new-ticket form sets. `meta` holds module / kind / tier / effort / merge /
        lane / skills ('' or 'auto' = drop the line); `body` is the acceptance text without those lines. A new `epic`
        moves the row (and its detail block) under that ## section and keeps the id, so other tickets' deps still point
        at it. Returns '' or the reason it was refused."""
        t = self.get(ticket_id)
        if not t or t.line_no < 0:
            return f"{ticket_id} not found"
        if deps is not None:
            deps = [d for d in dict.fromkeys(x.strip() for x in deps) if d]
            bad = [d for d in deps if d == ticket_id or self.get(d) is None]
            if bad:
                return "unknown or self dependency: " + ", ".join(bad)
            loop = self.dep_cycle(ticket_id, deps)
            if loop:
                return "that makes a loop — " + " → ".join(loop) + " (neither could ever start)"
        m = TICKET_RE.match(self.lines[t.line_no])
        if not m:
            return f"could not parse the {ticket_id} row"
        prefix, parts = m.group(1), [p.strip() for p in m.group(2).split("|")]
        if pri is not None and re.match(r"^[Pp][0-3]$", pri):
            i = next((i for i, f in enumerate(parts[2:], start=2) if re.match(r"^[Pp][0-3]$", f)), None)
            if i is None:
                parts.insert(2, pri.upper())
            else:
                parts[i] = pri.upper()
        if deps is not None:
            i = next((i for i, f in enumerate(parts) if re.match(r"^deps?:", f, re.I)), None)
            cell = "deps: " + (",".join(deps) or "-")
            if i is None:
                parts.append(cell)
            else:
                parts[i] = cell
            t.deps = deps
        self.lines[t.line_no] = prefix + " | ".join(parts)
        keys = re.compile(r"^\s*(?:%s)\s*:" % "|".join(self.EDIT_META), re.I)
        lines = [f"{k}: {' '.join(str(meta.get(k) or '').split())[:300]}" for k in self.EDIT_META
                 if str(meta.get(k) or "").strip() and str(meta.get(k)).strip().lower() != "auto"]
        lines += [x for x in str(body or "").splitlines() if x.strip() and not keys.match(x)]
        t.module = str(meta.get("module") or "")
        if not self.update_ticket(ticket_id, title=title, detail="\n".join(lines)):
            return "empty title or unparseable row"
        epic = re.sub(r"[^A-Za-z0-9-]", "", epic or "")
        if epic and epic != t.epic:
            start, end = t.line_no, t.line_no
            while end + 1 < len(self.lines) and self.lines[end + 1].startswith((" ", "\t")) and not TICKET_RE.match(self.lines[end + 1]):
                end += 1
            block = self.lines[start:end + 1]
            del self.lines[start:end + 1]
            head = next((i for i, ln in enumerate(self.lines)
                         if EPIC_RE.match(ln) and re.sub(r"\s*[—\-|].*$", "", EPIC_RE.match(ln).group(1)).strip() == epic), None)
            if head is None:
                while self.lines and self.lines[-1].strip() == "":
                    self.lines.pop()
                self.lines += ["", f"## {epic} — {epic}", *block, ""]
            else:
                e = next((i for i in range(head + 1, len(self.lines)) if EPIC_RE.match(self.lines[i])), len(self.lines))
                while e - 1 > head and self.lines[e - 1].strip() == "":
                    e -= 1
                self.lines[e:e] = block
        return ""

    def long_titles(self, only_todo: bool = True) -> list[str]:
        """v0.73.7: tickets whose title is over TITLE_MAX (todo only by default — done ones are left alone)."""
        return [t.id for t in self.tickets if len(t.title) > TITLE_MAX and not getattr(t, "derived", False)
                and t.line_no >= 0 and (t.status == "todo" or not only_todo)]

    def shorten(self, ids: list[str] | None = None) -> list[str]:
        """v0.73.7: split long titles (split_title) into a short title + detail lines, above the existing ones.
        ids=None → every todo ticket with a long title. Returns the ids changed."""
        done = []
        for tid in (ids if ids is not None else self.long_titles()):
            t = self.get(tid)
            if not t or len(t.title) <= TITLE_MAX or t.status != "todo":
                continue
            title, extra = split_title(t.title)
            if self.update_ticket(tid, title=title, detail="\n".join(extra + (t.detail.splitlines() if t.detail else []))):
                done.append(tid)
        return done

    def save(self) -> None:
        """v0.77.6: under a lock file, and when BACKLOG.md changed since this copy was read (another writer saved in
        between), this copy's line changes are merged onto the newer file instead of overwriting it. A change that
        can't be placed cleanly falls back to this copy (the old behaviour) with a warning."""
        with _file_lock(self.path):
            lines = self.lines
            base = getattr(self, "_base", None)
            try:
                now = _fsread(self.path).split("\n") if self.path.exists() else []   # v0.85.5 retried on Windows
            except OSError:
                now = None
            if base is not None and now is not None and now != base:
                merged = merge3(base, self.lines, now)
                if merged is None:
                    print(f"[backlog] {self.path.name} changed while this copy was edited; the changes overlap — this copy wins")
                else:
                    lines = merged
            text = "\n".join(lines)
            text += "\n" if lines and lines[-1] else ""
            tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
            tmp.write_text(text, encoding="utf-8")
            _fsreplace(tmp, self.path)
            self.lines = lines
            self._base = list(lines)

    def summary(self) -> str:
        """Compact text view for prompts."""
        out = []
        epic = None
        for t in self.tickets:
            if t.epic != epic:
                epic = t.epic
                out.append(f"\n[{epic}]")
            deps = f" deps:{','.join(t.deps)}" if t.deps else ""
            pri = f" {t.pri}" if t.pri else ""
            mod = f" [module:{t.module}]" if t.module else ""
            out.append(f"  {t.id} | {t.status}{pri} | {t.title}{deps}{mod}")
            if t.detail:
                for dl in t.detail.splitlines():
                    out.append(f"      {dl}")
        return "\n".join(out).strip()


def load_backlog(path: Path | str) -> Backlog:
    path = Path(path)
    raw = _fsread(path) if path.exists() else ""   # v0.85.5 a writer swapping the file in (Windows) is retried, not fatal
    lines = raw.split("\n")

    # Track comment blocks so tickets inside <!-- --> are ignored
    in_comment = False
    epic = ""
    tickets: list[Ticket] = []

    for i, line in enumerate(lines):
        stripped = line.strip()
        if "<!--" in stripped and "-->" not in stripped:
            in_comment = True
            continue
        if in_comment:
            if "-->" in stripped:
                in_comment = False
            continue
        if "<!--" in stripped and "-->" in stripped:
            continue

        m = EPIC_RE.match(line)
        if m:
            epic = re.sub(r"\s*[—\-|].*$", "", m.group(1)).strip() or m.group(1).strip()
            continue

        m = TICKET_RE.match(line)
        if not m:
            continue
        body = m.group(2).replace("**", "")
        if "|" not in body:
            continue
        parts = [p.strip() for p in body.split("|")]
        if not SAFE_ID_RE.match(parts[0]):   # v0.80: an id is letters, digits, . _ - only — it lands in pages, branch names and paths
            continue

        raw_status = parts[1] if len(parts) > 1 else "todo"
        status = norm_status(raw_status)
        pri = title = ""
        deps: list[str] = []
        for f in parts[2:]:
            if re.match(r"^[Pp][0-3]$", f):
                pri = f.upper()
            elif re.match(r"^deps?:", f, re.I):
                d = re.sub(r"^deps?:", "", f, flags=re.I).strip()
                if d and d != "-":
                    deps = [x.strip() for x in d.split(",") if x.strip()]
            elif not title:
                title = f
        tickets.append(Ticket(id=parts[0], status=status, pri=pri, title=title,
                              deps=deps, epic=epic, line_no=i))

    # Second pass: attach indented detail lines to the ticket above them
    by_line = {t.line_no: t for t in tickets}
    current: Ticket | None = None
    in_comment = False
    for i, line in enumerate(lines):
        s = line.strip()
        if "<!--" in s and "-->" not in s: in_comment = True; continue
        if in_comment:
            if "-->" in s: in_comment = False
            continue
        if i in by_line:
            current = by_line[i]; continue
        if current is None: continue
        if s == "": continue
        # v0.27.1: an INDENTED bullet that is not a ticket row (no `id | status | ...`, so not in by_line) is
        # an acceptance item of the ticket above — it used to end the detail block, so the README's own
        # ticket format lost every acceptance line before it reached the agents.
        if EPIC_RE.match(line) or (TICKET_RE.match(line) and not line.startswith((" ", "\t"))):
            current = by_line.get(i); continue
        if line.startswith((" ", "\t")):
            m = re.match(r"^\s*module\s*:\s*(\S+)\s*$", line, re.I)
            if m:
                current.module = m.group(1).lower()
            m = re.match(r"^\s*epic\s*:\s*(\S+)\s*$", line, re.I)
            if m:
                current.parent = m.group(1)
            m = re.match(r"^\s*task\s*:\s*(\S+)\s*$", line, re.I)
            if m:
                current.task_path = m.group(1)
            m = re.match(r"^\s*final\s*:\s*(\S+)\s*$", line, re.I)
            if m and m.group(1).strip().lower() in ("true", "yes", "1"):
                current.final = True
            m = re.match(r"^\s*kind\s*:\s*(\S+)\s*$", line, re.I)
            if m:
                current.kind = m.group(1).lower()
            m = re.match(r"^\s*tier\s*:\s*(\S+)\s*$", line, re.I)
            if m:
                current.tier = m.group(1).lower()
            m = re.match(r"^\s*lane\s*:\s*(main|small)\s*$", line, re.I)
            if m:
                current.lane = m.group(1).lower()
            current.detail = (current.detail + "\n" + s).strip()
        else:
            current = None

    # --- UPGRADES §44: wire slices to epics ---
    # A slice is a row whose id is "<EPIC>.<n>" or whose detail carries "epic: <ID>".
    by_id = {t.id: t for t in tickets}
    for t in tickets:
        if not t.parent:
            m = re.match(r"^(.+)\.\d+$", t.id)
            if m and m.group(1) in by_id:
                t.parent = m.group(1)
    # epics = rows named as someone's parent; they become derived.
    for t in tickets:
        kids = [s for s in tickets if s.parent == t.id]
        if kids:
            t.derived = True
            t.slices = [s.id for s in kids]
    bl = Backlog(path=path, lines=lines, tickets=tickets)
    bl._base = list(lines)   # v0.77.6 what the file said when read: save() merges onto a newer file instead of overwriting it
    return bl
