"""Core v2 plugin (`pipeline.mode: core`): the ticket compiled into numbered spec items and frozen acceptance tests by
the strong model, one builder session with the strong model as advisor, the kit's own prove step (no model), and one
strong-model spec check. See flow.py."""
from __future__ import annotations

FEATURE = "core_v2"


def register(app, ctx):
    w = ctx.workdir

    @app.get("/api/spec/{ticket}")
    def api_spec(ticket: str):
        """The ticket's compiled spec and its last spec-check line."""
        from . import flow
        return {"spec": flow.load_frozen(w, ticket), "row": flow.gate_row(w, ticket), "settings": flow.settings(w)}
