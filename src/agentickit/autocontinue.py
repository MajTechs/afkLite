"""Auto-continue (UPGRADES §39): start the next planned ticket when the fleet is idle.

A background loop (driven by the daemon) that, while enabled and inside its hours window,
keeps at most one `main`-lane ticket and one `small`-lane ticket running, picking the next
eligible ticket from two ordered lists in the config.

How a watched run's end is settled (2026-10-17, so the fleet pauses only for real owner
decisions):
- merged -> done; resets the failure streak.
- completed with its kit merge gate pending -> still in flight: the LANE is freed (the next
  ticket may start) but the ticket's MODULE stays reserved until the gate settles, so nothing
  else lands in that module first. Gate lands -> merged; rejected / withdrawn / failed / lost
  -> parked as "not merged".
- HANDOFF under its cap -> the kit re-queued it (board `handoff`); neutral.
- BLOCKED, HANDOFF at its cap (escalated), or not merged -> PARKED: board row `blocked`, a
  notice (and an [INFO] NEEDS HUMAN card when the run left none), then the next ticket.
- failed with a result block -> parked as a failed run.
It STOPS (and stays stopped until the user re-enables or resumes) after
`max_consecutive_failures` parked-or-failed runs in a row, on an infra failure (usage limit,
backend unavailable, a run that failed with no result block), on a cancel, or when a start is
refused — so a broken fleet never cascades into more auto-starts. A run a daemon restart cut off is
not a cancel: its ticket goes back to todo, and auto-continue HOLDS with one NEEDS YOU card ("resume?") —
nothing restarts without you, because a restart may be you stopping the fleet on purpose (v0.58.3).

The daemon injects the few things this needs as callables, so the module stays decoupled:
cfg (auto_continue_settings), backlog loader, task lookups, the shared start_native, the
live-run test, queue-paused, the verify-red hold (§39 addendum), the gate registry and the
park action.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .models import Event, EventType

_LOUD = {"started", "stopped", "no_eligible", "stale", "verify_red", "parked", "no_lanes"}


APPROVED_GRACE_S = 300   # v0.70.2: an approved kit gate's merge may still be running


class StartRefused(Exception):
    def __init__(self, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(detail)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def module_parts(module: str) -> set:
    """v0.73.2: `backend+frontend` (or `backend, frontend`) is both modules. Exact-string matching let a
    `backend+frontend` ticket run next to a `backend` one, both writing to backend."""
    return {p for p in re.split(r"[+,&/\s]+", (module or "").lower()) if p}


def _holder(module: str, mapping: dict) -> str:
    """The ticket in `mapping` (module → ticket) whose module overlaps `module`, or ''."""
    mine = module_parts(module)
    for m, tid in (mapping or {}).items():
        if mine & module_parts(m):
            return tid
    return ""


OVERLAP_LOG = "lane-overlap.jsonl"


def _log_overlap(workdir: Path, entry: dict) -> None:
    try:
        with open(Path(workdir) / ".agentickit" / OVERLAP_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def overlap_report(workdir: Path) -> dict:
    """v0.73.2: how tickets fared when the two lanes ran at the same time — the data for deciding on more parallel
    slots. Per started-together ticket: merged with no rework, merged after rework, reverted, or not merged yet."""
    w = Path(workdir)
    rows = []
    try:
        for ln in (w / ".agentickit" / OVERLAP_LOG).read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                pass
    except OSError:
        pass
    try:
        from .outcomes import load as _load, _reverted
        recs = _load(w)
        rev = _reverted(w, recs) if recs else set()
    except Exception:
        recs, rev = {}, set()
    seen, out = set(), {"together": 0, "clean": 0, "reworked": 0, "reverted": 0, "open": 0, "tickets": []}
    for r in rows:
        t = r.get("ticket")
        if not t or t in seen:
            continue
        seen.add(t)
        o = recs.get(t)
        state = "open" if not o else ("reverted" if t in rev else ("reworked" if int(o.get("rework") or 0) > 0 else "clean"))
        out["together"] += 1
        out[state] += 1
        out["tickets"].append({"ticket": t, "lane": r.get("lane"), "alongside": r.get("alongside"), "state": state})
    out["tickets"] = out["tickets"][-50:]
    return out


class AutoContinue:
    def __init__(self, log, workdir: Path, fleet, *, cfg_fn, backlog_fn, list_tasks_fn,
                 get_task_fn, start_fn, is_live_fn, queue_paused_fn, merge_landed_fn,
                 sync_board_fn, verify_red_fn=None, gate_fn=None, park_fn=None, questions_fn=None, limit_fn=None):
        self.log = log
        self.workdir = Path(workdir)
        self.fleet = fleet
        self.cfg_fn = cfg_fn                      # () -> auto_continue_settings dict
        self.backlog_fn = backlog_fn              # () -> Backlog
        self.list_tasks_fn = list_tasks_fn        # (statuses) -> [Task]
        self.get_task_fn = get_task_fn            # (task_id) -> Task|None
        self.start_fn = start_fn                  # (title, prompt, module) -> Task  (raises StartRefused)
        self.is_live_fn = is_live_fn              # (Task) -> bool
        self.queue_paused_fn = queue_paused_fn    # () -> bool
        self.merge_landed_fn = merge_landed_fn    # (ticket, task) -> bool
        self.sync_board_fn = sync_board_fn        # (ticket) -> None  (flip a lagging row to done)
        self.verify_red_fn = verify_red_fn or (lambda: "")
        self.limit_fn = limit_fn or (lambda: "")      # v0.80.50 a usage-limit hold is its own state, not "verify red"
        self.questions_fn = questions_fn or (lambda: set())   # v0.80.17 () -> tickets with an open question for you
        self.gate_fn = gate_fn                    # (gate id) -> gate dict | None  (GateStore.get)
        self.park_fn = park_fn                    # (ticket, card_note) -> None  (board -> blocked)
        self.epoch = f"{int(time.time())}"
        self._feed: list[dict] = []
        self._feed_n = 0
        self._last_start = 0.0
        self._quota_warned: set = set()
        self._wait_noticed: set = set()           # v0.80.2 one notice per (ticket, hold)
        self.state_path = self.workdir / ".agentickit" / "auto_continue_state.json"
        self.state = self._load_state()
        self._last_notice_state = self.state.get("last_state", "")

    # ---------- state ----------
    def _load_state(self) -> dict:
        try:
            s = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            s = {}
        s.setdefault("stopped", False)
        s.setdefault("stopped_reason", "")
        s.setdefault("stopped_at", None)
        s.setdefault("stopped_ticket", None)
        s.setdefault("stops", [])
        s.setdefault("started_log", [])
        s.setdefault("watched", [])
        s.setdefault("pending_merge", {})         # task_id -> {ticket, gate, module, lane, since}
        s.setdefault("parked", [])                # recent parks [{at, ticket, task, reason}]
        s.setdefault("failure_streak", [])        # tickets parked/failed in a row (reset by a merge)
        s.setdefault("last_state", "")
        s.setdefault("known", None)               # v0.73.6: ticket ids already on the board (None until the first look)
        s.setdefault("agent_added", [])           # ids an agent wrote into BACKLOG.md (its Edit / Write tool call)
        return s

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
            tmp.replace(self.state_path)
        except Exception:
            pass

    # ---------- feed / events ----------
    def _notice(self, kind: str, text: str, **extra) -> None:
        self._feed_n += 1
        n = {"seq": self._feed_n, "epoch": self.epoch, "kind": kind, "text": text,
             "loud": kind in _LOUD, "at": _now()}
        n.update(extra)
        self._feed.append(n)
        if len(self._feed) > 500:
            self._feed = self._feed[-500:]

    def feed(self, since: int = 0, epoch: str = "") -> dict:
        if epoch and epoch != self.epoch:
            since = 0
        return {"epoch": self.epoch, "notices": [n for n in self._feed if n["seq"] > since],
                "last": self._feed_n}

    def _emit(self, task_id: str, etype: EventType, data: dict) -> None:
        self.log.append(Event(task_id=task_id, type=etype, data=data))

    # ---------- git ----------
    def _integration(self) -> tuple[str, str]:
        from .config_file import git_policy
        gp = git_policy(self.workdir)
        br = gp["integration_branch"]
        import os
        env = dict(os.environ); env["GIT_OPTIONAL_LOCKS"] = "0"
        if not br:   # v0.77.6 the same rule as everywhere: the repo's default branch, then the current one
            from .branches import default_branch, current_branch
            br = default_branch(self.workdir) or current_branch(self.workdir) or "main"
        try:   # v0.80.55 bounded: this runs on the dashboard's main loop
            from .proc import run as _bounded
            r = _bounded(["git", "-C", str(self.workdir), "rev-parse", "--short",
                          br if br else "HEAD"], capture_output=True, text=True, env=env, timeout=20)
        except subprocess.TimeoutExpired:
            r = subprocess.CompletedProcess([], 1, "", "")
        head = (r.stdout or "").strip() or "?"
        return br, head

    # ---------- eligibility ----------
    def _live_tasks(self):
        from .models import TaskStatus
        out = []
        for t in self.list_tasks_fn([TaskStatus.running, TaskStatus.awaiting_approval]):
            out.append(t)
        return out

    def _lane_of(self, ticket: str, cfg: dict) -> str:
        return "small" if ticket in cfg["lanes"]["small"] else "main"

    def _occupancy(self, cfg: dict):
        """Return (occupied lanes, modules in use, stale_only flag, live-by-lane)."""
        from .native import _extract_ticket_id
        occ = {"main": None, "small": None}
        modules = {}
        any_stale = False
        for t in self._live_tasks():
            tid = _extract_ticket_id(t.title) or ""
            live = self.is_live_fn(t)
            lane = self._lane_of(tid, cfg) if tid else "main"
            if not live:
                any_stale = True
            occ[lane] = occ[lane] or {"ticket": tid, "task": t.id, "live": live,
                                      "module": t.module}
            if t.module:
                modules[t.module] = tid or t.id
        return occ, modules, any_stale

    def _eligible(self, ticket: str, cfg: dict, bl, occ, modules, reserve_module=None):
        """(ok, reason, ticket_obj). Reason is the human string when not ok."""
        t = bl.get(ticket)
        if t is None:
            return False, "not on the board", None
        if t.status == "done":
            return False, "done", t
        if t.status == "blocked":
            return False, "board status blocked", t
        if t.status == "in_progress" and not any(
                (self.is_live_fn(x)) for x in self._live_tasks()
                if (x.title.split(":")[0].strip() == ticket)):
            return False, "board status in_progress with no live run (set it back to todo to restart it)", t
        try:   # v0.80.17: a ticket that asked you something is not run again until you answer — seen live: a run ended
            # "answer the NEEDS YOU card, then the next run continues" and the next run started 10 s later, to ask again
            if ticket in (self.questions_fn() or ()):
                return False, "waits for your answer in NEEDS YOU", t
        except Exception:
            pass
        try:   # v0.80.2 a ticket that waits for something (a free folder, a plan reset…) is skipped until that is gone
            from . import holds as _holds
            _ok, _why = _holds.due(self.workdir, ticket)
            if not _ok:
                return False, _why, t
        except Exception:
            pass
        if not t.module:
            # v0.80.5: a module names the shared worktree a ticket runs in. With a worktree per ticket, or reused
            # worktrees, there is none to share — the ticket needs no `module:` line (it used to be skipped for ever).
            if not self._own_folder():
                return False, "no `module:` line on the board (needed while tickets share a module worktree)", t
        # deps
        for d in t.deps:
            dep = bl.get(d)
            if dep is None or dep.status != "done":
                st = dep.status if dep else "unknown"
                return False, f"deps not done: {d} ({st})", t
        # live run of this ticket?
        for x in self._live_tasks():
            if x.title.split(":")[0].strip() == ticket and self.is_live_fn(x):
                return False, "already has a live run", t
        # module busy by the other lane?
        busy_by = _holder(t.module, {m: x for m, x in modules.items() if x != ticket}) if t.module else ""   # v0.73.2: overlapping modules too
        if busy_by:
            return False, f"module '{t.module}' busy ({busy_by})", t
        held = _holder(t.module, {m: x for m, x in self._reserved_modules().items() if x != ticket}) if t.module else ""
        if held:
            return False, f"module '{t.module}' reserved: {held} kit merge pending", t
        ahead = _holder(t.module, {m: x for m, x in (reserve_module or {}).items() if x != ticket}) if t.module else ""
        if ahead:
            return False, f"module '{t.module}' goes to {ahead} (the main lane starts first)", t
        try:   # v0.80.73 the 5-hour window: a ticket that isn't small waits when it may not fit; small / docs ones start
            from .quota import session_hold as _shold
            from . import pipeline as _plq
            _own = f"{t.title}\n{t.detail or ''}"
            _pcfg = _plq.settings(self.workdir)
            _small = (_plq.ticket_kind(_own) in [str(k).lower() for k in (_pcfg.get("lean_kinds") or [])]
                      or _plq.small_ticket(_own, _pcfg)) and not _plq.risk_words(_own)
            _why5 = _shold(self.workdir, _small)
            if _why5:
                if f"{ticket}|5h" not in self._quota_warned:
                    self._quota_warned.add(f"{ticket}|5h")
                    from .kitlog import record as _kl
                    _kl(self.workdir, "quota", "held", _why5, ticket)
                return False, _why5, t
        except Exception:
            pass
        try:   # v0.52 quota scheduler: keep the weekly reserve, big tickets after the reset (warn-first)
            from .quota import hold as _qhold
            mode, why = _qhold(self.workdir, _tier_of(t.detail or ""))
            if why:
                if mode == "on":
                    if f"{ticket}|held|{why.split(' — ')[0]}" not in self._quota_warned:
                        self._quota_warned.add(f"{ticket}|held|{why.split(' — ')[0]}")
                        from .kitlog import record as _kl
                        _kl(self.workdir, "quota", "held", why, ticket)
                    return False, why, t
                key = f"{ticket}|{why.split(' — ')[0]}"
                if key not in self._quota_warned:
                    self._quota_warned.add(key)
                    self._notice("quota", f"auto-continue: would hold {ticket} (plan.schedule: on) — {why}")
                    from .kitlog import record as _kl
                    _kl(self.workdir, "quota", "would hold (warn)", why, ticket)
        except Exception:
            pass
        return True, "", t

    def _own_folder(self) -> bool:
        """Does every ticket get a folder of its own (worktree.per_ticket, or reused worktrees)?"""
        try:
            from .config_file import load_config
            w = (load_config(self.workdir).get("worktree") or {})
            return bool(w.get("per_ticket", True)) or str(w.get("mode") or "") == "reused"
        except Exception:
            return False

    def _reserved_modules(self) -> dict:
        """module -> ticket for completed runs whose kit merge is still pending. Their lane is
        free, but nothing else may start (and later merge) in that module until the gate settles."""
        return {p["module"]: p["ticket"] for p in self.state.get("pending_merge", {}).values()
                if p.get("module")}

    def plan(self, cfg: dict):
        """Compute next main + next small + per-ticket skip reasons."""
        bl = self.backlog_fn()
        occ, modules, any_stale = self._occupancy(cfg)
        skipped = []
        nxt = {"main": None, "small": None}
        reserve = {}
        try:   # v0.80.49 tickets stopped with "pause now" go first on resume (each keeps its lane)
            from .pausenow import tickets as _pnt
            _first = set(_pnt(self.workdir))
        except Exception:
            _first = set()
        _ord = lambda ids: [x for x in ids if x in _first] + [x for x in ids if x not in _first]   # noqa: E731
        # main lane first
        if not occ["main"]:
            for tid in _ord(cfg["lanes"]["main"]):
                ok, why, t = self._eligible(tid, cfg, bl, occ, modules)
                if ok:
                    nxt["main"] = {"id": tid, "title": t.title, "module": t.module}
                    if t.module:
                        reserve[t.module] = tid     # small lane must not take this module
                    break
                skipped.append({"id": tid, "lane": "main", "reason": why})
        # small lane, honouring the main lane's reservation
        if not occ["small"]:
            for tid in _ord(cfg["lanes"]["small"]):
                ok, why, t = self._eligible(tid, cfg, bl, occ, modules, reserve_module=reserve)
                if ok:
                    nxt["small"] = {"id": tid, "title": t.title, "module": t.module}
                    break
                skipped.append({"id": tid, "lane": "small", "reason": why})
        return occ, nxt, skipped, any_stale

    # ---------- hours / state label ----------
    def _in_hours(self, cfg: dict) -> bool:
        try:   # v0.53 ToS-safe on: nothing new starts during the rest hours
            from . import ext as _ext
            if _ext.call("pace.resting", self.workdir, default=False):
                return False
        except Exception:
            pass
        now = datetime.now().hour * 60 + datetime.now().minute
        s, e = cfg["hours"]["start_min"], cfg["hours"]["end_min"]
        if s == e:
            return True                         # all day
        if s < e:
            return s <= now < e
        return now >= s or now < e              # overnight window

    def compute(self) -> dict:
        cfg = self.cfg_fn()
        paused = self.queue_paused_fn()
        vr = self.verify_red_fn()
        lim = self.limit_fn()
        if not cfg["enabled"]:
            state = "off"
        elif self.state["stopped"]:
            state = "stopped"
        elif paused:
            state = "paused"
        elif vr:
            state = "verify_red"
        elif lim:
            state = "waiting_limit"
        elif not self._in_hours(cfg):
            state = "waiting_hours"
        else:
            state = "active"
        return {"cfg": cfg, "state": state, "verify_red_reason": vr, "limit_reason": lim, "paused": paused}

    # ---------- the loop ----------
    def note_agent_edit(self, path=None) -> list[str]:
        """v0.73.6: an agent just edited a BACKLOG.md (the main one, or its worktree's copy that merges later) — the ids
        it added are agent-added (queued only with queue_agent)."""
        try:
            from .backlog import load_backlog
            ids = {t.id for t in (load_backlog(path) if path else self.backlog_fn()).tickets}
        except Exception:
            return []
        known = set(self.state.get("known") or [])
        new = sorted(ids - known - set(self.state.get("agent_added") or []))
        if new and self.state.get("known") is not None:
            self.state["agent_added"] = (list(self.state.get("agent_added") or []) + new)[-500:]
            self._save()
        return new

    def watch_new(self, cfg: dict) -> list[str]:
        """v0.73.6: tickets that appeared on the board since the last look (written by hand, or by an agent) join their
        lane when auto_continue.queue_new is on — agent-added ones only with queue_agent too. Board-only: the kit's own
        routes queue theirs when they create them."""
        from .backlog import lane_of, queue_ticket
        try:
            bl = self.backlog_fn()
        except Exception:
            return []
        ids = [t.id for t in bl.tickets]
        if self.state.get("known") is None:          # first look: what's there already is not "new"
            self.state["known"] = ids
            self._save()
            return []
        known = set(self.state["known"])
        fresh = [t for t in bl.tickets if t.id not in known]
        if not fresh:
            return []
        agent = set(self.state.get("agent_added") or [])
        queued = []
        for t in fresh:
            if t.status != "todo" or getattr(t, "derived", False) or not t.module:
                continue
            if not cfg.get("queue_new") or (t.id in agent and not cfg.get("queue_agent")):
                continue
            try:
                if queue_ticket(self.workdir, t.id, lane_of(t, bl)):
                    queued.append(t.id)
            except Exception:
                pass
        self.state["known"] = (list(self.state["known"]) + [t.id for t in fresh])[-5000:]
        self._save()
        if queued:
            self._notice("settings", f"auto-continue: new ticket(s) queued — {', '.join(queued[:8])}", loud=False)
        return queued

    def tick(self) -> None:
        self._check_watch()                     # always: a watched run may have ended
        try:
            self.watch_new(self.cfg_fn())
        except Exception as ex:
            print(f"[auto-continue] new-ticket watch: {ex}")
        c = self.compute()
        cfg = c["cfg"]
        if c["state"] in ("off", "stopped", "paused", "waiting_hours", "verify_red", "waiting_limit"):
            self._note_state(c["state"], c)
            return
        # due to attempt a start?
        if (time.time() - self._last_start) < cfg["poll_seconds"]:
            return
        self._last_start = time.time()
        if cfg.get("auto_fill") and self._lanes_dry(cfg) and self._auto_fill(cfg):
            c = self.compute(); cfg = c["cfg"]          # v0.80.15: the lanes ran dry and you chose to keep them filled
        if not (cfg["lanes"]["main"] or cfg["lanes"]["small"]):
            self._note_state("no_lanes", c)   # v0.73: nothing is started that you didn't put in a lane — say so
            return
        occ, nxt, skipped, any_stale = self.plan(cfg)
        if not nxt["main"] and not nxt["small"]:
            if any_stale and not (occ["main"] or occ["small"] and False):
                self._note_state("stale_run", c, extra="a running row has no live session — "
                                 "settle it with stop")
            else:
                self._note_state("no_eligible", c, skipped=skipped)
            return
        base_br, base_head = self._integration()
        for lane in ("main", "small"):
            if not nxt[lane]:
                continue
            try:   # v0.71: other projects on this PC — a shared cap on runs and a priority order (plugin)
                from . import ext as _ext
                why = _ext.call("runs.auto_hold", self.workdir, default="")
            except Exception as e:
                why = ""
                print(f"[auto-continue] PC-wide check skipped: {e}")
            self._pc_held = (why, time.time()) if why else None   # v0.80.26 the stopped line names it
            if why:
                if self._last_notice_state != "coord_held:" + why.split(" — ")[0][:60]:
                    self._last_notice_state = "coord_held:" + why.split(" — ")[0][:60]
                    self._notice("held", f"auto-continue waits: {why}", loud=False)
                break
            self._start(nxt[lane], lane, cfg, base_br, base_head)
            # re-plan after a main start so small honours the new occupancy
            if lane == "main":
                occ, nxt, skipped, any_stale = self.plan(cfg)

    def _lanes_dry(self, cfg: dict) -> bool:
        """No ticket in a lane is still to do (empty lanes, or everything in them done / parked)."""
        try:
            tk = {t.id: t.status for t in self.backlog_fn().tickets}
        except Exception:
            return False
        return not any(tk.get(i) in ("todo", "handoff", "in_progress") for i in cfg["lanes"]["main"] + cfg["lanes"]["small"])

    def _auto_fill(self, cfg: dict) -> bool:
        """v0.80.15 (auto_continue.auto_fill, off unless you turn it on): the lanes ran dry — add the next tickets from the
        backlog (priority first, only ones whose deps are done), a few at a time, at most auto_fill_daily a day."""
        day = time.strftime("%Y-%m-%d")
        af = self.state.get("auto_fill") or {}
        used = int(af.get("n") or 0) if af.get("day") == day else 0
        left = int(cfg.get("auto_fill_daily") or 10) - used
        if left <= 0:
            if self._last_notice_state != "fill_cap":
                self._last_notice_state = "fill_cap"
                self._notice("held", f"auto-continue: the lanes are empty and today's auto-fill limit ({cfg.get('auto_fill_daily') or 10} "
                                     "tickets) is used — fill the lanes yourself, or raise the limit", loud=True)
            return False
        cand = self.fill_candidates(cfg)
        try:
            bl = self.backlog_fn()
            st = {t.id: t.status for t in bl.tickets}
            ready = [i for i in cand["ids"] if all(st.get(d) == "done" for d in (bl.get(i).deps or []))]
        except Exception:
            ready = list(cand["ids"])
        pick = ready[:min(left, 3)]
        if not pick:
            return False
        r = self.fill_lane("both", pick)
        if not r.get("added"):
            return False
        self.state["auto_fill"] = {"day": day, "n": used + len(r["added"])}
        self._save()
        self._notice("settings", f"auto-continue filled its lanes itself (auto-fill): {', '.join(r['added'])}", loud=False)
        return True

    def _note_state(self, state: str, c: dict, skipped=None, extra: str = "") -> None:
        if state == self._last_notice_state:
            return                              # one notice per state transition
        self._last_notice_state = state
        self.state["last_state"] = state
        self._save()
        msgs = {"no_eligible": "auto-continue: nothing eligible to start right now",
                "no_lanes": "auto-continue: no tickets in its lanes — it starts only the tickets you put there. "
                            "Fill the main lane from the backlog (dashboard strip), or list them in Settings → Auto-continue",
                "stale_run": "auto-continue: a stale running row holds a lane",
                "waiting_hours": "auto-continue: outside working hours",
                "paused": "auto-continue: queue paused",
                "verify_red": f"auto-continue holding: post-merge verify red ({c.get('verify_red_reason','')})",
                "waiting_limit": f"auto-continue waiting: {c.get('limit_reason','')} — it goes on by itself then"}
        if state in ("no_eligible", "stale_run", "verify_red", "no_lanes", "waiting_limit"):
            kind = {"no_eligible": "no_eligible", "stale_run": "stale", "verify_red": "verify_red", "no_lanes": "no_lanes",
                    "waiting_limit": "waiting"}[state]
            txt = msgs[state] + (f" — {extra}" if extra else "")
            if skipped:
                txt += " · " + "; ".join(f"{s['id']}: {s['reason']}" for s in skipped[:4])
            self._notice(kind, txt, skipped=skipped or [])
            self._emit("auto-continue", EventType.auto_continue_waiting,
                       {"kind": kind, "skipped": skipped or [], "reason": extra})
        elif state in ("waiting_hours", "paused"):
            self._notice(state, msgs[state])

    def _not_ready(self, tid: str, t) -> str:
        """v0.80.57 what this ticket waits for that only you can give ('' = it can run). A handoff's next step is checked
        too: on a live project a third of the spend went on runs that hit "after <the owner> marks…" and handed off again."""
        try:
            from . import ext
            nxt = ""
            if t is not None and (t.status or "") == "handoff":
                from .slices import SliceState
                from .config_file import slices_settings
                runs = SliceState(self.workdir, tid, slices_settings(self.workdir)["state_dir"]).data.get("runs") or []
                nxt = str((runs[-1] or {}).get("next") or "") if runs else ""
            text = f"{getattr(t, 'title', '')}\n{getattr(t, 'detail', '')}" if t is not None else ""
            r = ext.call("ready.check", self.workdir, tid, text, nxt, default=None)
            return "" if not r or r.get("ready") else (r.get("why") or "it needs something from you first")
        except Exception as e:
            print(f"[auto-continue] ready check for {tid} skipped: {e}")
            return ""

    def _start(self, item: dict, lane: str, cfg: dict, base_br: str, base_head: str) -> None:
        tid, title, module = item["id"], item["title"], item["module"]
        bl = self.backlog_fn()
        t = bl.get(tid)
        why = self._not_ready(tid, t)
        if why:   # parked before any run is spent; not a failure (doesn't count toward stopping auto-continue)
            park_ticket(self.workdir, tid, f"waits for you before it can run: {why}. Do that, then set it back to to do "
                                           f"(it won't be held again for the same text)")
            try:
                from . import ext
                ext.call("ready.mark_parked", self.workdir, tid)
            except Exception:
                pass
            self.state["parked"] = (self.state["parked"] + [{"at": _now(), "ticket": tid, "task": "", "reason": why}])[-50:]
            self._save()
            self._notice("held", f"{tid} held before starting — {why}", ticket=tid, loud=True)
            self._emit("auto-continue", EventType.auto_continue_waiting, {"kind": "not_ready", "ticket": tid, "reason": why})
            return
        tier = _tier_of(t.detail if t else "")
        prompt = (
            f"Work ONLY ticket {tid} — {title}.\n"
            f"Follow the acceptance criteria and the board conventions. Do not pick any other ticket.\n"
            f"AUTO-CONTINUE START. Base: current {base_br} HEAD {base_head}. "
            + (f"Start a fresh branch from {base_br} in the module-{module} worktree (it may be on an older merged branch; leave "
               f"stale untracked files uncommitted).\n" if module else f"Work on the ticket's own branch, started from {base_br}.\n") +
            f"Tier: {tier}.")
        prompt += self._briefs(tid, cfg)
        try:
            task = self.start_fn(f"{tid}: {title}", prompt, module or None)
        except StartRefused as e:
            if e.status == 409:
                self._notice("skip_409", f"{tid}: raced a manual start (409), will retry", loud=False)
                return                          # retry next pass
            if e.status == 423:                 # v0.80.2: it waits for something that clears by itself — the lane moves on
                self._waiting(tid, "", getattr(e, "wait", None) or {"kind": "wait", "reason": str(e.detail)})
                return
            if e.status == 451:                 # v0.68: held by a routing rule — parked with the reason, the lane moves on
                park_ticket(self.workdir, tid, str(e.detail))
                self._notice("held", f"{tid} held: {e.detail}", ticket=tid)
                return
            self._stop(f"{tid} start refused: {e.detail}")
            return
        self._watch(task.id)
        try:   # v0.73.2: started while the other lane runs → logged, to measure how parallel runs fare
            from .native import _extract_ticket_id
            along = [{"ticket": _extract_ticket_id(x.title) or "", "module": x.module} for x in self._live_tasks()
                     if x.id != task.id and self.is_live_fn(x)]
            if along:
                _log_overlap(self.workdir, {"at": _now(), "ticket": tid, "lane": lane, "module": module, "alongside": along})
        except Exception:
            pass
        entry = {"at": _now(), "ticket": tid, "title": title, "lane": lane, "task": task.id,
                 "module": module, "base": f"{base_br}@{base_head}", "outcome": "running"}
        self.state["started_log"] = (self.state["started_log"] + [entry])[-200:]
        self._save()
        self._emit(task.id, EventType.auto_continue_started,
                   {"ticket": tid, "lane": lane, "module": module, "base": f"{base_br}@{base_head}"})
        self._notice("started", f"auto-started {tid} ({lane} lane) — {title}", ticket=tid)

    def _briefs(self, tid: str, cfg: dict) -> str:
        """v0.23: a pointer, not a paste. The standing-rules file used to be inlined (≤ 16 KB) on every
        auto-start and the ticket's brief twice (here and in the ticket package); the package now
        carries the brief and the rules file is read on demand (better: move it into .brain/wiki/rules/)."""
        rules = self.workdir / cfg["brief_rules"]
        if rules.exists():
            return (f"\n\nStanding rules for auto-started runs: `{cfg['brief_rules']}` — read it before the first "
                    f"stage (it is not pasted here).")
        return ""

    # ---------- watch / stop ----------
    def _watch(self, task_id: str) -> None:
        if task_id not in self.state["watched"]:
            self.state["watched"].append(task_id)
            self._save()

    def _check_watch(self) -> None:
        from .models import TaskStatus
        still = []
        for task_id in self.state.get("watched", []):
            t = self.get_task_fn(task_id)
            if t is None:
                continue
            if t.status in (TaskStatus.running, TaskStatus.awaiting_approval):
                still.append(task_id)
                continue
            # the run ENDED — read the task row (final, written after the §19/§33 board sync)
            from .native import _extract_ticket_id
            tid = _extract_ticket_id(t.title) or t.title
            res = (t.artifacts or {}).get("result") or {}
            if not (t.status == TaskStatus.cancelled and (t.artifacts or {}).get("interrupted")):
                self.state.setdefault("interrupted", {}).pop(tid, None)   # restart cut-offs count only in a row
            if t.status == TaskStatus.failed and res.get("outcome") == "paused" and res.get("reason") == "model rejected":
                # v0.80.54 a rejected-model hold is not a failure: the hold (waiting_limit) keeps new starts back for a few
                # minutes and its release puts the ticket back — auto-continue stopping here needed you to resume it by hand
                self._notice("waiting", f"{tid} paused: {res.get('reason') or 'hold'} — it continues by itself "
                                        f"{'at ' + str(res['reset_at'])[11:16] if res.get('reset_at') else 'after the hold'}", loud=False)
            elif t.status == TaskStatus.failed:
                infra = _infra_failure(t)
                if infra:
                    self._stop(f"{tid} failed: {infra}", task_id)
                else:
                    self._park(tid, task_id, f"run failed — {res.get('reason') or res.get('outcome')}", card=True)
            elif t.status == TaskStatus.cancelled and (t.artifacts or {}).get("interrupted"):
                self._requeued(tid, task_id, (t.artifacts or {})["interrupted"])
            elif t.status == TaskStatus.cancelled and (t.artifacts or {}).get("waiting"):   # v0.80.2 a hold, not a cancel by you
                self._waiting(tid, task_id, (t.artifacts or {})["waiting"])
            elif t.status == TaskStatus.cancelled:
                self._stop(f"{tid} cancelled", task_id)
            elif t.status == TaskStatus.completed:
                if self.merge_landed_fn(tid, t):
                    self._merged(tid, task_id)
                elif (res.get("merge") or {}).get("pending"):
                    self._pend(tid, task_id, t, res)       # in flight until the gate settles
                elif res.get("outcome") == "handoff":
                    # under its cap: the kit re-queued it (board `handoff`), the next pass resumes it
                    self._mark_started(task_id, "handoff")
                    self._notice("handoff", f"{tid} handed off ({res.get('handoffs', '?')}/"
                                            f"{res.get('cap', '?')}): {res.get('reason', '')}",
                                 loud=False, ticket=tid)
                elif res.get("outcome") == "blocked":
                    why = (f"escalated after {res.get('handoffs')} handoffs: {res.get('reason', '')}"
                           if res.get("escalated") else f"BLOCKED: {res.get('reason', '')}")
                    self._park(tid, task_id, why, card=False)   # its NEEDS HUMAN cards stay up
                else:   # v0.77.6 say what the kit saw, so the card is actionable (it used to read only "completed but not merged")
                    mg = res.get("merge") or {}
                    seen = f"outcome: {res.get('outcome') or 'none'}" + (f", merge: {mg.get('error') or mg.get('failed') or 'not attempted'}" if mg else ", no merge recorded")
                    self._park(tid, task_id, f"completed but not merged ({seen}) — open the run's log; unblock to try again", card=True)
            # dropped from watched either way (ended)
        self.state["watched"] = still
        self._check_pending()
        self._save()

    # ---------- kit merge pending (lane freed, module reserved) ----------
    def _pend(self, tid: str, task_id: str, t, res: dict) -> None:
        gate = (res.get("merge") or {}).get("gate") or ""
        lane = next((e.get("lane") for e in self.state["started_log"] if e.get("task") == task_id), "")
        self.state["pending_merge"][task_id] = {"ticket": tid, "gate": gate, "module": t.module or "",
                                                "lane": lane, "since": _now()}
        self._mark_started(task_id, "merge pending")
        if (res.get("merge") or {}).get("pending") == "pr":
            self._notice("merge_pending", f"{tid} completed — PR #{res['merge'].get('pr', '?')} open, merges when CI "
                                          f"is green; {lane or 'its'} lane freed", loud=False, ticket=tid)
            return
        self._notice("merge_pending", f"{tid} completed — kit merge gate {gate or '?'} pending; "
                                      f"{lane or 'its'} lane freed, module '{t.module}' reserved",
                     loud=False, ticket=tid)

    def _board_status(self, tid: str) -> str:
        try:
            t = self.backlog_fn().get(tid)
            return str(getattr(t, "status", "") or "") if t else ""
        except Exception:
            return ""

    def _check_pending(self) -> None:
        """Settle completed runs whose kit merge gate was pending: landed -> merged; rejected,
        withdrawn, failed or gone -> parked (not merged). Still pending -> keep waiting."""
        for task_id, p in list(self.state.get("pending_merge", {}).items()):
            tid = p.get("ticket", "")
            t = self.get_task_fn(task_id)
            if t is None:
                self.state["pending_merge"].pop(task_id, None)
                continue
            merge = ((t.artifacts or {}).get("result") or {}).get("merge") or {}
            if (merge.get("commit") and not merge.get("pending")) or self.merge_landed_fn(tid, t):
                self.state["pending_merge"].pop(task_id, None)
                self._merged(tid, task_id)
                continue
            if merge.get("pending") == "pr":
                continue                         # v0.25: the PR watcher settles it
            if merge.get("failed") == "pr-rework":
                # v0.25: CI failed / changes requested — the kit handed it back; the next pass resumes it
                self.state["pending_merge"].pop(task_id, None)
                self._mark_started(task_id, "handoff")
                self._notice("handoff", f"{tid} back for PR fixes: {merge.get('error', '')}", loud=False, ticket=tid)
                continue
            if merge.get("failed") == "pr-blocked":
                self.state["pending_merge"].pop(task_id, None)
                self._park(tid, task_id, f"PR: {merge.get('error', '')}", card=False)   # its NEEDS YOU card is up
                continue
            if merge.get("failed") and self._board_status(tid) in ("handoff", "todo"):
                # v0.80.17: the kit sent it back to its branch (a conflict to resolve, or your note on a rejected merge) —
                # the next pass resumes it. Seen live: it was parked "not merged" and the note was never worked on.
                self.state["pending_merge"].pop(task_id, None)
                self._mark_started(task_id, "handoff")
                self._notice("handoff", f"{tid} back on its branch: {str(merge.get('error', ''))[:160]}", loud=False, ticket=tid)
                continue
            if merge.get("failed") == "rejected":   # v0.80.3: the merge coordinator already blocked it with your reason
                self.state["pending_merge"].pop(task_id, None)
                self._park(tid, task_id, f"merge rejected: {merge.get('error', '')}", card=False)
                continue
            if merge.get("failed"):
                why = (f"kit merge {merge['failed']}" if not str(merge["failed"]).startswith("pr-") else str(merge["failed"])) \
                      + (f": {merge.get('error')}" if merge.get("error") else "")
            elif self.gate_fn is None:
                continue                         # no registry to ask: wait for the merge itself
            else:
                g = self.gate_fn(p.get("gate", "")) if p.get("gate") else None
                if g is not None and g.get("task_id") not in (None, "", task_id):
                    g = None                     # gate ids restart with the daemon: not our gate
                if g is None:
                    why = (f"kit merge gate {p.get('gate') or '?'} is gone (daemon restarted?) — "
                           f"re-run checks/merge from the task, or set the row back to todo")
                elif g.get("status") == "pending":
                    continue
                elif g.get("status") == "approved":
                    # v0.70.2: approved = the kit merge is running right now (seen live: parked 0.3 s before the merge
                    # landed). Give it a few minutes before calling it lost.
                    seen = p.setdefault("approved_seen", time.time())
                    if time.time() - float(seen) < APPROVED_GRACE_S:
                        continue
                    why = f"kit merge gate {g['id']} approved but the merge did not land"
                else:
                    why = (f"kit merge gate {g.get('id')} {g.get('status')}"
                           + (f": {g['message']}" if g.get("message") else ""))
            self.state["pending_merge"].pop(task_id, None)
            self._park(tid, task_id, f"not merged — {why}", card=True)

    # ---------- settle: merged / parked ----------
    def _requeued(self, tid: str, task_id: str, why: dict) -> None:
        """v0.58.3: a run a daemon restart cut off (settle_interrupted marked it) is not a cancel by you, but a
        restart may be you stopping the fleet on purpose — so the ticket is back on the board as todo and
        auto-continue HOLDS until you answer one NEEDS YOU card per restart ("resume auto-continue" / "keep it
        stopped"). Nothing restarts on its own."""
        if (why or {}).get("paused_now"):   # v0.80.49 you paused it now: no stop, no card — it continues on resume
            self._mark_started(task_id, "paused now")
            self._notice("paused", f"{tid} stopped by pause now — back in to do; it continues first when you resume",
                         loud=False, ticket=tid)
            self._save()
            return
        n = int((self.state.setdefault("interrupted", {}).get(tid) or 0)) + 1
        self.state["interrupted"][tid] = n
        held = self.state.setdefault("restart_held", {})
        if held.get("epoch") != self.epoch:
            held.clear(); held.update({"epoch": self.epoch, "tickets": []})
        if tid not in held["tickets"]:
            held["tickets"].append(tid)
        self._mark_started(task_id, "interrupted")
        try:
            _after = (self.cfg_fn() or {}).get("after_restart", "ask")
        except Exception:
            _after = "ask"
        if _after == "resume" or getattr(self, "resume_cut_off", False):   # v0.80.43 you chose it; v0.80.49 or "stop now" on a page
            self._notice("requeued", f"{tid} was cut off by a daemon restart — back in to do; auto-continue goes on "
                                     "(auto_continue.after_restart: resume)", loud=False, ticket=tid)
            self._save()
            return
        self._stop(f"{tid} cut off by a daemon restart — re-queued; resume auto-continue when you are ready", "auto-continue")
        self._emit(task_id, EventType.hook_permission,
                   {"id": f"restart-{self.epoch}", "ticket": "", "tool": "auto-continue", "source": "restart",
                    "detail": ", ".join(held["tickets"]), "options": RESTART_OPTIONS,
                    "question": (f"The daemon restarted while {len(held['tickets'])} run(s) were live "
                                 f"({', '.join(held['tickets'])}). They are back in to do. Auto-continue is holding — "
                                 "resume it, or keep it stopped?")})
        self._save()

    def _waiting(self, tid: str, task_id: str, wait: dict) -> None:
        """v0.80.2: the ticket waits (a free folder, a plan reset, a tool switched on, your trust answer — or you).
        Not a failure: no stop, nothing added to the failure streak. One notice per ticket and reason; auto-continue
        goes on with the next ticket and comes back to this one when holds.due() says the cause is gone."""
        kind, reason, auto = wait.get("kind") or "wait", str(wait.get("reason") or ""), bool(wait.get("auto", True))
        if task_id:
            self._mark_started(task_id, f"waiting ({kind}): {reason}"[:200])
        key = f"{tid}|{kind}|{reason[:80]}"
        if key not in self._wait_noticed:
            self._wait_noticed.add(key)
            self._notice("waiting" if auto else "held",
                         f"{tid} waits: {reason}" + (" — continuing with the next ticket" if auto else " — it needs you; continuing with the next ticket"),
                         loud=not auto, ticket=tid)
            self._emit(task_id or "auto-continue", EventType.auto_continue_waiting,
                       {"kind": "hold", "hold": kind, "ticket": tid, "reason": reason, "auto": auto})

    def _merged(self, tid: str, task_id: str) -> None:
        self._mark_started(task_id, "merged")
        self.sync_board_fn(tid)                 # flip a lagging board row (not a stop)
        self._notice("merged", f"{tid} merged", loud=False, ticket=tid)
        self.state["failure_streak"] = []
        self.state.setdefault("interrupted", {}).pop(tid, None)
        # v0.27.1: a parked ticket that merged later (unblocked + re-run) is no longer parked
        self.state["parked"] = [x for x in self.state.get("parked") or [] if x.get("ticket") != tid]

    def _park(self, tid: str, task_id: str, reason: str, card: bool, outcome: str = "parked") -> None:
        """Park the ticket instead of halting the fleet: board row -> blocked (so it is not
        picked again), a notice, an [INFO] NEEDS HUMAN card when the run left none of its own
        (`card`), then the next eligible ticket. N in a row stop auto-continue."""
        self._mark_started(task_id, f"{outcome}: {reason}"[:200])
        if self.park_fn:
            try:
                self.park_fn(tid, f"parked by auto-continue: {reason}" if card else "")
            except Exception as e:
                print(f"[auto-continue] park of {tid} failed: {e}")
        self.state["parked"] = (self.state["parked"] + [{"at": _now(), "ticket": tid, "task": task_id,
                                                         "reason": reason}])[-50:]
        self._notice("parked", f"{tid} parked ({reason}) — board row set to blocked; "
                               f"continuing with the next ticket", ticket=tid)
        self._emit(task_id, EventType.auto_continue_waiting,
                   {"kind": "parked", "ticket": tid, "reason": reason})
        self.state["failure_streak"] = (self.state["failure_streak"] + [tid])[-50:]
        n = len(self.state["failure_streak"])
        cap = self.cfg_fn().get("max_consecutive_failures", 3)
        if n >= cap:
            self._stop(f"{tid} parked — {n} consecutive runs parked or failed "
                       f"({', '.join(self.state['failure_streak'][-cap:])}); last: {reason}")

    def _mark_started(self, task_id: str, outcome: str) -> None:
        for e in self.state["started_log"]:
            if e.get("task") == task_id:
                e["outcome"] = outcome
        self._save()

    def _stop(self, reason: str, task_id: str = "auto-continue") -> None:
        if self.state["stopped"]:
            self.state["stopped_reason"] += f"; also: {reason}"
        else:
            self.state["stopped"] = True
            self.state["stopped_reason"] = reason
            self.state["stopped_at"] = _now()
            self.state["stopped_ticket"] = reason.split()[0]
            self.state["stops"] = (self.state["stops"] + [{"at": _now(), "reason": reason}])[-50:]
            self._notice("stopped", f"auto-continue STOPPED: {reason}")
        if task_id and task_id != "auto-continue":
            self._mark_started(task_id, "failed" if "failed" in reason
                               else "cancelled" if "cancelled" in reason else "not merged")
        self._emit(task_id, EventType.auto_continue_stopped, {"reason": reason})
        self._last_notice_state = "stopped"
        self._save()

    # ---------- public API ----------
    def status(self) -> dict:
        c = self.compute()
        cfg = c["cfg"]
        occ, nxt, skipped, any_stale = (None, {"main": None, "small": None}, [], False)
        if c["state"] in ("active",):
            occ, nxt, skipped, any_stale = self.plan(cfg)
        running = {"main": None, "small": None}
        if occ:
            for lane in ("main", "small"):
                if occ[lane]:
                    running[lane] = occ[lane]
        state_text = {
            "off": "off", "stopped": self.state["stopped_reason"],
            "paused": "queue paused", "waiting_hours": f"waiting for {cfg['hours']['start']}",
            "verify_red": f"holding: post-merge verify red ({c['verify_red_reason']}) — nothing new starts until a green verify",
            "waiting_limit": f"waiting: {c.get('limit_reason', '')} — it goes on by itself then (resume now if it already reset)",
            "active": "active"}.get(c["state"], c["state"])
        lanes_empty = not (cfg["lanes"]["main"] or cfg["lanes"]["small"])
        if lanes_empty and c["state"] == "active":
            state_text = "no tickets in its lanes — it starts only the tickets you put there"
        return {
            "settings": {**cfg, "epoch": self.epoch, "brief_rules_found":
                         (self.workdir / cfg["brief_rules"]).exists()},
            "state": c["state"], "state_text": state_text,
            "in_hours": self._in_hours(cfg), "local_time": datetime.now().strftime("%H:%M"),
            "queue_paused": c["paused"],
            "stopped": self.state["stopped"], "stopped_reason": self.state["stopped_reason"],
            "stopped_at": self.state["stopped_at"], "stopped_ticket": self.state["stopped_ticket"],
            "stops": self.state["stops"][-10:],
            "running": running, "next": nxt, "skipped": skipped,
            "lanes_empty": lanes_empty, "fill": self.fill_candidates(cfg),
            "overlap": {k: v for k, v in overlap_report(self.workdir).items() if k != "tickets"},
            "priority_hints": self.priority_hints(cfg),
            "started_log": self.state["started_log"][-50:],
            "pending_merge": [{"task": k, **v} for k, v in self.state["pending_merge"].items()],
            "parked": self.state["parked"][-10:],
            "consecutive_failures": len(self.state["failure_streak"]),
            # v0.80.26 the PC-wide cap held the next ticket on the last tick (the stopped line said "can't start", no reason)
            "pc_held": (getattr(self, "_pc_held", None) or ("", 0))[0]
            if time.time() - (getattr(self, "_pc_held", None) or ("", 0))[1] < 120 else "",
        }

    def set(self, body: dict) -> dict:
        from .config_file import set_section_option
        was_on = self.cfg_fn()["enabled"]
        if "hours" in body and isinstance(body["hours"], dict):
            h = {"start": str(body["hours"].get("start", "09:00")),
                 "end": str(body["hours"].get("end", "21:00"))}
            set_section_option(self.workdir, "auto_continue", "hours", h)
        if "lanes" in body and isinstance(body["lanes"], dict):
            lanes = {"main": list(body["lanes"].get("main", [])),
                     "small": list(body["lanes"].get("small", []))}
            set_section_option(self.workdir, "auto_continue", "lanes", lanes)
        for k in ("queue_new", "queue_agent", "auto_fill"):   # v0.73.6: the strip's toggle and its agent switch; v0.80.15 keep-filled
            if k in body:
                set_section_option(self.workdir, "auto_continue", k, bool(body[k]))
        if "enabled" in body:
            on = bool(body["enabled"])
            set_section_option(self.workdir, "auto_continue", "enabled", on)
            if on and not was_on and self.state["stopped"]:
                self._clear_stop()              # switching off→on is the "go"
            if on:
                self._last_start = 0.0          # attempt immediately
        self._emit("auto-continue", EventType.auto_continue_settings, {})
        self._notice("settings", "auto-continue settings updated", loud=False)
        self._last_notice_state = ""
        return self.status()

    def fill_candidates(self, cfg: dict | None = None) -> dict:
        """v0.73: what "fill lanes from the backlog" would add — todo tickets in board order, each in its own lane
        (its `lane:` line, else light / docs / chore with nothing unfinished to wait on → small, the rest → main), minus
        ones already in a lane. Tickets with no `module:` line can't start, so they are named, not added."""
        from .backlog import lane_of
        cfg = cfg or self.cfg_fn()
        try:
            bl = self.backlog_fn()
        except Exception:
            return {"ids": [], "main": [], "small": [], "no_module": []}
        have = set(cfg["lanes"]["main"]) | set(cfg["lanes"]["small"])
        out = {"main": [], "small": [], "no_module": []}
        own = self._own_folder()     # v0.80.12: with a folder per ticket (per-ticket or reused worktrees) no module is needed
        for t in bl.tickets:
            if t.status != "todo" or getattr(t, "derived", False) or t.id in have:
                continue
            if not t.module and not own:
                out["no_module"].append(t.id)
                continue
            out[lane_of(t, bl)].append(t.id)
        from .backlog import pri_rank   # v0.75.1: priority first (P0 before P3), board order within a priority
        pr = {t.id: pri_rank(t.pri) for t in bl.tickets}
        for k in ("main", "small"):
            out[k].sort(key=lambda i: pr.get(i, 2))
        out["ids"] = out["main"] + out["small"]
        return out

    def priority_hints(self, cfg: dict | None = None) -> list[str]:
        """v0.75.1: a lane whose order (yours) has a higher-priority todo ticket waiting behind a lower one."""
        from .backlog import pri_rank
        cfg = cfg or self.cfg_fn()
        try:
            bl = self.backlog_fn()
        except Exception:
            return []
        tk = {t.id: t for t in bl.tickets}
        out = []
        for ln in ("main", "small"):
            todo = [i for i in cfg["lanes"][ln] if i in tk and tk[i].status == "todo"]
            for j, i in enumerate(todo):
                ahead = [x for x in todo[:j] if pri_rank(tk[x].pri) > pri_rank(tk[i].pri)]
                if ahead:
                    out.append(f"{ln} lane: {i} ({tk[i].pri}) waits behind {ahead[0]} ({tk[ahead[0]].pri})")
                    break
        return out

    def fill_lane(self, lane: str = "both", ids: list | None = None) -> dict:
        """Add tickets to their lanes: lane main / small / both (default). Only candidates are added, only what you ask."""
        from .config_file import set_section_option
        if lane not in ("main", "small", "both"):
            raise ValueError("lane must be main, small or both")
        cfg = self.cfg_fn()
        cand = self.fill_candidates(cfg)
        lanes = {"main": list(cfg["lanes"]["main"]), "small": list(cfg["lanes"]["small"])}
        added = {"main": [], "small": []}
        for ln in (("main", "small") if lane == "both" else (lane,)):
            add = [i for i in cand[ln] if ids is None or i in ids]
            lanes[ln] += add
            added[ln] = add
        set_section_option(self.workdir, "auto_continue", "lanes", lanes)
        flat = added["main"] + added["small"]
        self._emit("auto-continue", EventType.auto_continue_settings, {"filled": lane, "added": added})
        self._notice("settings", "auto-continue: " + " · ".join(f"{ln} lane +{len(v)} ({', '.join(v[:6])}{' …' if len(v) > 6 else ''})"
                                                               for ln, v in added.items() if v) if flat else "auto-continue: nothing to add",
                     loud=False)
        self._last_notice_state = ""
        self._last_start = 0.0
        return {"added": flat, "by_lane": added, "lanes": lanes, "status": self.status()}

    def resume(self) -> dict:
        self._clear_stop()
        self._last_start = 0.0
        self._emit("auto-continue", EventType.auto_continue_resumed, {})
        self._notice("resumed", "auto-continue resumed", loud=False)
        return self.status()

    def _clear_stop(self) -> None:
        self.state["stopped"] = False
        self.state["stopped_reason"] = ""
        self.state["stopped_at"] = None
        self.state["stopped_ticket"] = None
        self.state["last_state"] = ""
        self.state["failure_streak"] = []       # the human looked: count parks afresh
        self._last_notice_state = ""
        self._save()


RESTART_OPTIONS = ["resume auto-continue", "keep it stopped"]
_INTERRUPTED_RE = re.compile(r"\n*## Interrupted run [^\n]*\n(?:(?!## ).*\n?)*")


def note_interrupted(brief: Path, task_id: str, session_id: str = "") -> None:
    """The ticket brief's note about a run a restart cut off. It replaces any earlier such note (they used to pile
    up for good), and says plainly that a restart is not evidence the ticket is done: an old "the daemon
    restarted" note once led a rework coder to re-verify, commit a report and change nothing."""
    try:
        old = brief.read_text(encoding="utf-8", errors="replace")
    except OSError:
        old = ""
    kept = _INTERRUPTED_RE.sub("\n", old).rstrip("\n")
    note = (f"## Interrupted run {task_id[:8]} ({datetime.now().strftime('%Y-%m-%d %H:%M')} local)\n"
            "The daemon restarted while the previous run of this ticket was live, so that run was cut off mid-way. "
            "Some of its commits may be on the branch: check `git status` and `git log` in the worktree, keep what "
            "is there, then finish whatever the ticket (and any owner review comments) still asks for. The restart "
            "is not evidence that the ticket is done"
            + (f"; that session can be resumed with `claude --resume {session_id}`." if session_id else ".") + "\n")
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text((kept + "\n\n" if kept.strip() else "") + note, encoding="utf-8")


def settle_interrupted(log, workdir: Path, live_ids, brief_dir: str) -> list[str]:
    """v0.20 (#7), v0.58.3: at daemon start, runs a crash / restart left `running` become cancelled AND marked
    `artifacts.interrupted`, with a resume note in the ticket's brief, and the ticket goes back to todo. The mark is
    what lets auto-continue hold with a "resume?" card instead of stopping as it does for a cancel by you.
    Returns the settled task ids."""
    from .models import TaskStatus
    from .native import _extract_ticket_id, _sync_backlog_status
    done = []
    for t in log.list_tasks_with_status([TaskStatus.running.value, TaskStatus.awaiting_approval.value]):
        if t.id in live_ids:
            continue
        sid = ""
        for e in reversed(log.events_for_task(t.id, types=["hook.session"])):
            sid = (e.data or {}).get("session_id") or sid
            if sid:
                break
        reason = "daemon restarted while the run was live"
        t.status = TaskStatus.cancelled; t.current_agent = None; t.pending_handoff = None
        t.artifacts["interrupted"] = {"reason": reason, "at": _now(), "session_id": sid}
        log.upsert_task(t)
        log.append(Event(task_id=t.id, type=EventType.task_cancelled, data={"reason": reason, "session_id": sid}))
        tid = _extract_ticket_id(t.title) or ""
        try:
            note_interrupted(Path(workdir) / brief_dir / (f"{tid}.md" if tid else "general.md"), t.id, sid)
        except Exception:
            pass
        if tid:
            try:
                _sync_backlog_status(Path(workdir), tid, "todo")
            except Exception:
                pass
        print(f"[watchdog] settled interrupted run {t.id[:8]} ({t.title[:40]})")
        done.append(t.id)
    return done


def _infra_failure(t) -> str:
    """Why a FAILED run is an infra failure (stop the fleet), or "" when it is a failed run
    with a recorded result block (park it and move on)."""
    a = t.artifacts or {}
    res = a.get("result") or {}
    fail = a.get("failure") or {}
    if res.get("outcome") == "paused" or fail.get("class") == "limit":
        return "usage limit" + (f" (resets {res['reset_at']})" if res.get("reset_at") else "")
    if fail.get("class") == "infra":
        return f"backend unavailable ({fail.get('detail') or 'infra'})"
    if not res.get("outcome"):
        return f"{a.get('error') or fail.get('detail') or 'run failed'} (no result block)"
    return ""


def park_ticket(workdir: Path, ticket: str, card_note: str = "") -> None:
    """The daemon's park action: the board row goes to `blocked` (so the lane picks the next
    ticket) and, with `card_note`, an `[INFO]` NEEDS HUMAN line is appended to the run ledger
    so the dashboard shows why. Existing cards are left as they are."""
    from .native import _sync_backlog_status
    _sync_backlog_status(Path(workdir), ticket, "blocked")
    if not card_note:
        return
    try:
        from .config_file import load_config
        lp = (load_config(Path(workdir)).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
        led = Path(workdir) / lp.replace("{ticket}", ticket)
        led.parent.mkdir(parents=True, exist_ok=True)
        note = " ".join(card_note.replace("|", "/").split())   # one line, no ledger columns
        local = datetime.now().strftime("%Y-%m-%d %H:%M")
        with open(led, "a", encoding="utf-8") as fh:
            fh.write(f"\nNEEDS HUMAN: [INFO] {ticket} {note} ({local}); set the board row back "
                     f"to todo to retry\n")
    except Exception as e:
        print(f"[auto-continue] park card for {ticket} failed: {e}")


def _tier_of(detail: str) -> str:
    import re
    m = re.search(r"^\s*tier\s*:\s*(full|standard|light)", detail or "", re.I | re.M)
    from .model_routing import DEFAULT_TIER
    return m.group(1).lower() if m else DEFAULT_TIER   # v0.80.57 standard (was full)
