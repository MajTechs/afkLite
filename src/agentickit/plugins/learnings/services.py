"""Learnings services core asks for by name (see ext.py)."""
from __future__ import annotations

FEATURE = "learnings"


def _brief(w, ticket_id):
    from ...lessons import for_brief
    return ("learnings", for_brief(w, ticket_id))


def _modules(w):
    from ...lessons import ticket_modules
    return ticket_modules(w)


def _classify(w, text, others):
    from ...lessons import classify
    return classify(text, others)


def _area(w, tickets, text, mods):
    from ...lessons import area
    return area(w, tickets, text, mods)


def _curate(w, log, st, now):
    """The librarian's review-queue step: ticked boxes, heat, the page, the opt-in dream branch."""
    from ... import curate as _cu
    did = {}
    try:   # v0.80.47 kit issues out of the queue, tool lessons everywhere, 2+ ticket routine lessons filed; PC sharing
        from ...lessons import unclog as _unclog
        from ...learnstore import share_tools as _share
        u = _unclog(w)
        if any(u.values()):
            did["unclog"] = u
        sh = _share(w)
        if any(sh.values()):
            did["shared_tool_lessons"] = sh
        from ...kitissues import check_fixed as _cf   # v0.80.48 "probably fixed in vX" (small model, at most daily)
        fx = _cf(w)
        if fx.get("fixed"):
            did["kit_issues_fixed"] = fx
    except Exception as ex:
        did["unclog_error"] = str(ex)[:200]
    applied = _cu.apply_ticked(w, log)
    if applied:
        did["queue_applied"] = [a for a in applied if a.get("ok")]
    _cu.heat(w, log)
    if _cu.write_page(w, log):
        did["page"] = "system/review-queue.md"
    try:
        from ...config_file import load_config as _lc, merge_settings as _ms
        lc = _lc(w).get("librarian") or {}
        if lc.get("dream") and now - float(st.get("dream_at") or 0) > 86400 * float(lc.get("dream_every_days") or 7):
            did["dream"] = _cu.dream(w, log, _ms(w).get("integration_branch") or "")
            st["dream_at"] = now
    except Exception as ex:
        did["dream_error"] = str(ex)[:200]
    return did


def _answer(w, cid, answer, me):
    if cid.startswith("learncheck-") and str(answer or "").strip().lower().startswith("all"):
        from ... import lessons as _ls   # "all still valid" marks every learning in this week's check as checked
        ids = [x["id"] for x in _ls.check_items(w)]
        return {"kept": _ls.mark_checked(w, ids, me or "")}
    return None


def _brief_ids(w, ticket_id):
    from ...lessons import brief_ids
    return brief_ids(w, ticket_id)


def _kit_issues(w):
    from ...lessons import kit_issues
    return kit_issues(w)


SERVICES = {"brain.lessons_in_brief": _brief_ids, "brain.kit_issues": _kit_issues, "brain.lesson_modules": _modules, "brain.lesson_class": _classify, "brain.lesson_area": _area,
            "brain.curate": _curate}
_brief.order = 30
BRIEF = [_brief]
ANSWER = [_answer]


# Settings → fields this feature owns: (the core field it follows, the field)
SETTINGS = [
    ("digest.notify",
     dict(path="librarian.dream", tab="skills", kind="bool", default=False, label="Brain: dream (consolidation on a branch)",
         hint="Every few days, while idle, the librarian proposes merging near-duplicate learnings and archiving dormant notes on a brain/dream-<date> branch — never on your branch. It shows up in the review queue with the diff command.")),
    ("librarian.dream",
     dict(path="librarian.dream_every_days", tab="skills", kind="int", default=7, min=1, max=60, label="Brain: dream every (days)",
         hint="At most one dream branch waits for review at a time.")),
    ("judge.min_labels",
     dict(path="brain.learnings_gate", tab="advanced", kind="select", choices=["verify", "off"], default="verify",
          label="Check learnings before filing", hint="verify: an agent's LEARNING line waits as a proposal until another ticket proposes the same lesson or you verify it on the brain monitor. off: filed at once.")),
    ("brain.learnings_gate",
     dict(path="brain.learnings", tab="advanced", kind="bool", default=True,
          label="File agents' LEARNING lines",
          hint="To .brain/shared/learnings/<project>.md when a shared brain is linked, else .brain/wiki/learnings.md.")),
]

# config.yaml defaults this feature owns (config_file merges them)
DEFAULTS = {
    "brain": {
        "learnings": True,                # agents' `LEARNING:` lines are filed by the kit
        "learnings_gate": "verify",       # v0.27.1: verify = proposals until a 2nd ticket repeats them or you verify; off = file at once
        "verify_after": 2,                # tickets that must propose the same lesson before it is promoted
        "promote_per_week": 3,            # v0.40.2: at most this many lessons promoted on their own per week (0 = no cap)
        # v0.59 learnings upkeep (lessons.py): routine lessons accepted on their own, critical ones wait for you
        "auto_accept": True,              # a routine (narrow, concrete) lesson is filed at once, marked "auto · routine"
        "auto_accept_per_week": 20,       # cap on those per week; the rest wait
        "auto_expire_days": 90,           # an auto-accepted lesson nobody kept or re-proposed is archived after this
        "learn_age_days": 120,            # v0.80.76 a lesson nobody re-proposed or kept this long shows in the weekly check (never archived for you)
        "learnings_view": "critical",     # brain page: critical (only what needs you) | all
        "learnings_budget_tokens": 1500,  # verified lessons for the run's area put in each brief (0 = off)
        "learn_check": True,              # weekly learnings check card in NEEDS YOU
        "share_tool_lessons": True,       # v0.80.47 tool / shell / OS lessons offered to this PC's other projects (as proposals)
    },
}


def _parse(w, text):
    from ...learnstore import learnings
    return learnings(text)


def _pending(w):
    from ...learnstore import load_proposals
    return sum(1 for i in load_proposals(w)["items"] if i.get("state") == "proposed")


def _file(w, log, task_id, ticket_id, out):
    """File a run's LEARNING: lines; returns the brain.write event data, or None when nothing was filed."""
    import json
    from ...learnstore import record_learnings, settings, shared_dir
    from ...models import EventType
    seen = False   # did this run's agents read the learnings files? then its lessons don't count as fresh evidence
    try:
        for e in log.events_for_task(task_id, types=[EventType.tool_called]):
            raw = json.dumps((e.data or {}).get("input_full") or (e.data or {}).get("input") or "")
            if "learnings" in raw.lower():
                seen = True
                break
    except Exception:
        pass
    n = record_learnings(w, ticket_id, out, "", seen, task_id)
    if not n:
        return None
    rel = ("wiki/learnings-proposed.md" if str(settings(w).get("learnings_gate", "verify")).lower() != "off"
           else f"shared/learnings/{w.name}.md" if shared_dir(w) else "wiki/learnings.md")
    return {"path": rel, "ticket": ticket_id, "count": n}


def _vitals(w):
    """Lessons filed today (the wiki file and the shared brain's) and claims waiting."""
    from datetime import datetime
    today = datetime.now().strftime("%Y-%m-%d")
    learn = 0
    sd = w / ".brain" / "shared" / "learnings"
    for p in [w / ".brain" / "wiki" / "learnings.md", *(sd.glob("*.md") if sd.is_dir() else [])]:
        try:
            learn += sum(1 for ln in p.read_text(encoding="utf-8").splitlines() if ln.startswith(f"- {today}"))
        except OSError:
            pass
    return {"learnings_today": learn, "learnings_proposed": _pending(w)}


def _verified(w):
    """v0.63.1: verified lessons with the tickets they came from (lesson checks suggest from these)."""
    from ...learnstore import load_proposals
    return [{"id": i["id"], "text": i["text"], "tickets": list(i.get("tickets") or [])}
            for i in load_proposals(w)["items"] if i.get("state") == "verified"]


def _as_check(w, lid, check, by=""):
    from ...lessons import as_check
    return as_check(w, lid, check, by)


SERVICES.update({"brain.lesson_as_check": _as_check, "brain.lessons_verified": _verified, "brain.vitals": _vitals, "brain.parse_learnings": _parse, "brain.learnings_pending": _pending, "brain.file_learnings": _file})
