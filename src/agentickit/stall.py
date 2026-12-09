"""v0.80.15: nothing is running although tickets are left — say why, and the one thing to do next.

Before, a stopped queue showed as scattered alerts (a merge card here, a question there, "no lanes" in a strip) and you
had to work out which one held everything. `diagnose` reads the same facts the kit already has and returns ONE cause
with ONE next step; `Watch` turns a stop that lasts into one alert (not one per event) and a reminder.

diagnose(...) -> None (not stopped) or
    {"key", "title", "text", "next", "action": {"kind", "label", ...}, "also": [str]}
action kinds the dashboard knows: needs (open NEEDS YOU), fill (fill the lanes), resume_queue, resume_ac, settings,
none (nothing to do but wait).
"""
from __future__ import annotations

import time
from pathlib import Path


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        s = dict((load_config(Path(workdir)) or {}).get("stall") or {})
    except Exception:
        s = {}

    def num(k, d, lo, hi):
        try:
            return max(lo, min(hi, int(s.get(k, d))))
        except (TypeError, ValueError):
            return d
    return {"enabled": bool(s.get("enabled", True)), "after_minutes": num("after_minutes", 10, 1, 600),
            "remind_hours": num("remind_hours", 3, 0, 72)}


def _ids(xs, n: int = 4) -> str:
    xs = [str(x) for x in xs if x]
    return ", ".join(xs[:n]) + (f" +{len(xs) - n}" if len(xs) > n else "")


def diagnose(*, live_runs: int, left: int, ac: dict | None, gates: list | None = None, questions: list | None = None,
             queue: dict | None = None) -> dict | None:
    """One cause for "nothing is running". `left` = tickets not done; `ac` = AutoContinue.status(); `gates` = pending
    merge cards [{ticket}]; `questions` = open NEEDS YOU cards [{ticket, kind}]; `queue` = {paused, by, until}."""
    ac = ac or {}
    if live_runs > 0 or left <= 0:
        return None
    if not (ac.get("settings") or {}).get("enabled"):
        return None                                   # you start tickets yourself: an idle fleet is not a stop
    gates = [g for g in (gates or []) if g]
    questions = [q for q in (questions or []) if q]
    also = []
    if gates:
        also.append(f"{len(gates)} merge card(s) wait for you: {_ids(g.get('ticket') for g in gates)}")
    # v0.80.22: notices (parked, escalated) are not questions and NEEDS YOU doesn't count them — only real questions
    # are named, each ticket once
    questions = [q for q in questions if str(q.get("kind") or "") != "info"]
    if questions:
        also.append(f"{len(questions)} question(s) wait for your answer: {_ids(dict.fromkeys(q.get('ticket') for q in questions))}")
    q = queue or {}
    state = ac.get("state") or ""

    def out(key, title, text, nxt, action):
        return {"key": key, "title": title, "text": text, "next": nxt, "action": action, "also": also}

    if q.get("paused") or state == "paused":
        if q.get("by") == "plan":
            return out("plan", "your plan window is used up", "The queue paused itself before the plan limit"
                       + (f"; it resumes when the window resets ({q['until']})" if q.get("until") else "; it resumes when the window resets") + ".",
                       "Nothing to do — or resume the queue yourself to spend the rest.", {"kind": "resume_queue", "label": "resume the queue"})
        return out("paused", "the queue is paused", "The queue was paused and nothing starts while it is.",
                   "Resume the queue.", {"kind": "resume_queue", "label": "resume the queue"})
    if state == "stopped":
        return out("stopped", "auto-continue stopped itself", str(ac.get("stopped_reason") or "it stopped after failed runs") + ".",
                   "Look at the parked tickets, then resume auto-continue.", {"kind": "resume_ac", "label": "resume auto-continue"})
    if state == "verify_red":
        return out("verify", "the last merge left the checks red", str(ac.get("state_text") or "post-merge verify is red") + ".",
                   "Fix the integration branch (or roll the merge back); it continues on a green verify.", {"kind": "needs", "label": "open NEEDS YOU"})
    if state == "waiting_limit":   # v0.80.50 a usage-limit hold (was shown as "verify red")
        _st = str(ac.get("state_text") or "a run hit the usage limit")
        if "rejected the model" in _st:   # v0.80.54 a short hold on a model the endpoint turned down
            return out("limit", "waiting on the endpoint", _st + ".",
                       "Nothing to do — the same session carries on. Set models.fallback to switch model instead of waiting.",
                       {"kind": "clear_limit", "label": "retry now"})
        return out("limit", "waiting for the usage limit", _st + ".",
                   "Nothing to do — it goes on by itself at the reset. Already reset, or switched plan? Resume now.",
                   {"kind": "clear_limit", "label": "resume now"})
    if state == "waiting_hours":
        return out("hours", "outside auto-continue's hours", f"Auto-continue runs {((ac.get('settings') or {}).get('hours') or {}).get('start', '')}–"
                   f"{((ac.get('settings') or {}).get('hours') or {}).get('end', '')}; it is {ac.get('local_time', '')} now.",
                   "Nothing to do — or widen the hours.", {"kind": "settings", "label": "auto-continue hours"})
    lanes = (ac.get("settings") or {}).get("lanes") or {}
    in_lanes = list(lanes.get("main") or []) + list(lanes.get("small") or [])
    skipped = ac.get("skipped") or []
    fill = (ac.get("fill") or {}).get("ids") or []
    if not in_lanes or (not skipped and not (ac.get("next") or {}).get("main") and not (ac.get("next") or {}).get("small")):
        if fill:
            return out("lanes", "the lanes are empty", f"Every ticket in the lanes is finished or parked; {len(fill)} more in the backlog "
                       f"could run ({_ids(fill)}).", "Fill the lanes — or turn on \"keep the lanes filled\".",
                       {"kind": "fill", "label": f"fill the lanes (+{len(fill)})"})
        if gates or questions:
            return out("you", "everything left waits for you", "No ticket can start; the rest waits on your answers.",
                       "Open NEEDS YOU and decide them.", {"kind": "needs", "label": "open NEEDS YOU"})
        return out("nothing", "nothing left that can start", "The remaining tickets are parked or not in a lane.",
                   "Unblock a parked ticket, or add tickets to a lane.", {"kind": "settings", "label": "auto-continue lanes"})
    if ac.get("pc_held"):     # v0.80.26 other projects on this PC use the shared run cap
        return out("pc", "other projects use this PC's run cap", str(ac["pc_held"]) + ".",
                   "Nothing to do — it starts when a slot frees; or raise the cap / change the order on PROJECTS.",
                   {"kind": "none", "label": ""})
    # tickets are in the lanes, none may start: say what holds the first ones
    why = []
    skipped = [s for s in skipped if str(s.get("reason") or "").strip().lower() != "done"]     # finished tickets explain nothing
    waiting_merge = {str(g.get("ticket")) for g in gates}
    skipped = [dict(s, reason="its merge card waits for you") if str(s.get("id")) in waiting_merge else s for s in skipped]
    for s in skipped[:3]:
        r = " ".join(str(s.get("reason") or "").split())
        why.append(f"{s.get('id')}: {r[:160]}")
    text = "No ticket in the lanes can start. " + " · ".join(why) if why else "No ticket in the lanes can start."
    low = " ".join(why).lower()
    first = skipped[0] if skipped else {}
    if "status blocked" in str(first.get("reason") or "").lower():
        behind = [str(x.get("id")) for x in skipped[1:] if str(first.get("id")) in str(x.get("reason") or "")]
        # v0.80.27 "depend on it" was wrong when they only wait for the folder it holds
        return out("blocked", f"{first.get('id')} is blocked", f"{first.get('id')} is parked (blocked)"
                   + (f" and {_ids(behind)} wait on it (its deps or its folder)" if behind else "") + ".",
                   f"Answer its card in NEEDS YOU, or set {first.get('id')} back to todo on the board.", {"kind": "needs", "label": "open NEEDS YOU"})
    if skipped and "waits for your answer" in str(skipped[0].get("reason") or "").lower():
        return out("answer", f"{skipped[0].get('id')} waits for your answer", text, "Answer its question in NEEDS YOU; it continues by itself.",
                   {"kind": "needs", "label": "open NEEDS YOU"})
    if "are off for this project" in low or "turned off" in low or "connect agent providers" in low:
        return out("tool", "an agent tool the next tickets need is off", text,
                   "Turn it on (Settings → Providers → CLI agents), or take the role off that tool.", {"kind": "providers", "label": "open Providers"})
    if "worktree is free" in low or "unfinished work" in low:
        return out("folders", "every worktree is taken", text, "Decide the merge cards / questions that hold them, or raise the pool size.",
                   {"kind": "needs", "label": "open NEEDS YOU"})
    if gates or questions:
        return out("you", "the next tickets wait for you", text, "Open NEEDS YOU and decide them.", {"kind": "needs", "label": "open NEEDS YOU"})
    if "limit" in low or "waits" in low:
        return out("waiting", "the next tickets are waiting", text, "Nothing to do — they start again by themselves.", {"kind": "none", "label": ""})
    return out("held", "the next tickets can't start", text, "See the reasons above; unblock the first one.", {"kind": "settings", "label": "auto-continue"})


class Watch:
    """Turns a stop that lasts into one alert per cause, and a reminder. tick(d, now) -> ("stalled"|"moving"|"", payload)."""

    def __init__(self, after_s: int = 600, remind_s: int = 3 * 3600):
        self.after_s, self.remind_s = after_s, remind_s
        self.key = ""            # the cause now
        self.since = 0.0         # when nothing-is-running began (any cause)
        self.alerted = ""        # the cause the last alert was about
        self.last = 0.0          # when it went out

    def tick(self, d: dict | None, now: float | None = None) -> tuple[str, dict]:
        now = now if now is not None else time.time()
        if not d:
            was = bool(self.alerted)
            self.key, self.since, self.alerted, self.last = "", 0.0, "", 0.0
            return ("moving", {}) if was else ("", {})
        if not self.since:
            self.since = now
        self.key = d["key"]
        if now - self.since < self.after_s:
            return "", {}
        due = (self.alerted != d["key"]) or (self.remind_s > 0 and now - self.last >= self.remind_s)
        if not due:
            return "", {}
        again = self.alerted == d["key"]
        self.alerted, self.last = d["key"], now
        mins = int((now - self.since) // 60)
        return "stalled", {**d, "since": self.since, "minutes": mins, "reminder": again,
                           "text": d["text"], "title": d["title"]}

    def view(self, d: dict | None, now: float | None = None) -> dict:
        now = now if now is not None else time.time()
        if not d:
            return {"stopped": False}
        return {"stopped": True, "since": self.since or now, "minutes": int((now - (self.since or now)) // 60), **d}
