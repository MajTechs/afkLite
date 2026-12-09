"""Suppression guard plugin (core): new lint/type suppressions and excuse comments in a branch diff → an amber row at the
merge gate. No model, warn by default. See services.py."""
from __future__ import annotations

FEATURE = "suppression_guard"


def register(app, ctx):
    w = ctx.workdir

    @app.get("/api/suppressions")
    def api_suppressions():
        """The patterns the guard looks for and its mode."""
        from . import services as S
        return {"mode": S.mode(w), "patterns": [{"id": i, "why": why} for i, _rx, why in S.PATTERNS]}
