"""Readiness services (see readiness.py)."""
from __future__ import annotations

FEATURE = "readiness"


def _check(w, ticket, text, next_step=""):
    from ... import readiness as _rd
    return _rd.check(w, ticket, text, next_step)


def _parked(w, ticket):
    from ... import readiness as _rd
    _rd.mark_parked(w, ticket)


SERVICES = {"ready.check": _check, "ready.mark_parked": _parked}

SETTINGS = [
    ("lean.repeat_reads",
     dict(path="readiness.use_model", tab="budget", kind="bool", default=True,
          label="Ask a small model when unsure whether a ticket can run without you",
          hint="Before auto-continue starts a ticket, rules look for what only you can give (a person's action, a secret, a "
               "folder outside the project, a time or quota). Unclear text goes to Haiku once (about $0.001). Not ready → "
               "parked with a NEEDS YOU card; put it back in to do and it runs.")),
    ("readiness.use_model",
     dict(path="readiness.names", tab="budget", kind="list", default=[],
          label="Names of people a step may wait for",
          hint="Besides 'you', 'the owner' and the repo's git user name.")),
]
