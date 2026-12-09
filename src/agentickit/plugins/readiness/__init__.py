"""Readiness plugin (core): before auto-continue starts a ticket (or a handoff's next step), is anything missing that only
you can give — a person's action, a secret, a folder outside the project, a time or quota? Rules first, Haiku for unclear
text; not ready → parked with a NEEDS YOU card. See readiness.py."""
from __future__ import annotations

FEATURE = "readiness"


def register(app, ctx):
    w = ctx.workdir

    @app.get("/api/readiness")
    def api_readiness():
        """The last check per ticket (ready / what it waits for / rules or model)."""
        from ... import readiness as _rd
        return {"tickets": _rd._load(w), "settings": _rd.settings(w)}
