"""Needs-you triage plugin (core): the same question on several tickets is answered once; cards are ordered by how
many tickets an answer unblocks. See services.py."""
from __future__ import annotations

FEATURE = "needs_triage"


def register(app, ctx):
    from fastapi import HTTPException, Request

    w, nh = ctx.workdir, ctx.needs_human

    def _bl():
        return getattr(ctx.orch, "backlog_path", None)

    @app.post("/api/needs/group/{gid}/answer")
    async def api_group_answer(gid: str, request: Request):
        """One answer for every card in the group (never used for security / secrets / access / delete questions)."""
        from . import services as S
        body = await request.json()
        ans = str((body or {}).get("answer") or "").strip()
        if not ans:
            raise HTTPException(400, "empty answer")
        r = S.answer_group(w, nh, gid, ans, _bl())
        if not r["ok"] and not r.get("answered"):
            raise HTTPException(404, r.get("error") or "nothing answered")
        return r
