"""Proof plugin (core): a ticket proves its own tests, no model call — the acceptance tests come first and must fail
before the change (contract), and operators flipped in the new code must make a test fail (mutation). See proof.py."""
from __future__ import annotations

FEATURE = "proof"


def register(app, ctx):
    w = ctx.workdir

    @app.get("/api/proof/{ticket}")
    def api_proof(ticket: str):
        """The ticket's last proof line, as the merge gate shows it."""
        from ... import proof as _p
        return {"row": _p.gate_row(w, ticket), "settings": _p.settings(w)}
