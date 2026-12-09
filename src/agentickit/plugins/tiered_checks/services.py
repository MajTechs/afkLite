"""Tiered checks services (see tiered.py)."""
from __future__ import annotations

FEATURE = "tiered_checks"


def _split(w, entries, ticket, tier=""):
    from ... import tiered as _t
    return _t.split(w, entries, ticket, tier)


def _merged(w, ticket, commit):
    from ... import tiered as _t
    return _t.note_merge(w, ticket, commit)


SERVICES = {"checks.split": _split, "checks.merged": _merged}

SETTINGS = [
    ("checks.warm_keep_hours",
     dict(path="checks.after_merge.every", tab="checks", kind="int", default=5, min=1,
          label="After-merge checks: run after this many merges",
          hint="Checks marked `when: after_merge` don't run before each ticket's merge (full-tier tickets still run them); "
               "they run with every other check on the integration branch after this many merges, or when the queue is idle "
               "(below). Red: auto-continue holds, the kit finds the merge that broke it and asks you on a NEEDS YOU card "
               "with a drafted bug ticket — nothing is reverted.")),
    ("checks.after_merge.every",
     dict(path="checks.after_merge.idle_minutes", tab="checks", kind="float", default=15, min=1,
          label="… or when the queue has been idle (minutes)", hint="With at least one merge the after-merge checks haven't seen.")),
    ("checks.after_merge.idle_minutes",
     dict(path="checks.after_merge.find_culprit", tab="checks", kind="bool", default=True,
          label="Find the merge that broke it",
          hint="On a red after-merge run, run the failing checks on the merges since the last green run (halving each time) "
               "to name the merge that broke it. Each step is a check run.")),
]
