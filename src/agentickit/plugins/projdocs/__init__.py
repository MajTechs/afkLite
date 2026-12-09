"""Docs → plan plugin (core): your documents become a reviewed backlog. Routes, the setup card's API and the loop
that turns the plan's questions into NEEDS YOU cards. See projdocs.py."""
from __future__ import annotations

import asyncio
import base64

from fastapi import HTTPException, Request

from ...models import Event, EventType

FEATURE = "projdocs"


def register(app, ctx):
    orch = ctx.orch
    from ... import projdocs as _pd

    def _w():
        return orch.workdir

    def _gate(request: Request):
        from ... import ext as _ext
        if not ctx.me(request) and _ext.call("people.enabled", orch.workdir, default=False):
            raise HTTPException(401, "sign in first — name and PIN")
        return ctx.me(request) or ""

    @app.get("/api/setup")
    def api_setup():
        d = _pd.listing(_w())
        d["draft"] = _pd.state(_w())
        return d

    @app.post("/api/setup/docs/path")
    def api_setup_path(body: dict, request: Request):
        """{path, where: docs|private} — a file or folder on this PC (loopback only: it reads local files)."""
        _gate(request)
        host = (request.client.host if request.client else "") or ""
        if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise HTTPException(403, "adding a local path works only from this PC — upload the files instead")
        files, bad = _pd.expand([str((body or {}).get("path") or "")])
        added = []
        for f in files:
            try:
                added.append(_pd.add_file(_w(), f, str((body or {}).get("where") or "docs")))
            except ValueError as ex:
                bad.append(str(ex))
        if not added and bad:
            raise HTTPException(400, "; ".join(bad[:5]))
        return {"added": added, "problems": bad, **_pd.listing(_w())}

    @app.post("/api/setup/docs/upload")
    def api_setup_upload(body: dict, request: Request):
        """{name, data (base64), where: docs|private}"""
        _gate(request)
        try:
            raw = base64.b64decode(str((body or {}).get("data") or ""), validate=False)
            e = _pd.add_bytes(_w(), str(body.get("name") or ""), raw, str(body.get("where") or "docs"))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return {"added": [e], **_pd.listing(_w())}

    @app.post("/api/setup/docs/where")
    def api_setup_where(body: dict, request: Request):
        _gate(request)
        try:
            _pd.move(_w(), str(body.get("path") or ""), str(body.get("where") or ""))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return _pd.listing(_w())

    @app.post("/api/setup/docs/remove")
    def api_setup_remove(body: dict, request: Request):
        _gate(request)
        _pd.remove(_w(), str(body.get("path") or ""))
        return _pd.listing(_w())

    @app.post("/api/setup/draft")
    def api_setup_draft(body: dict, request: Request):
        """{feedback?} — start (or revise) a draft. Pending found docs are added (used in place) first."""
        _gate(request)
        for x in _pd.found(_w()) if (body or {}).get("use_found", True) else []:
            try:
                _pd.add_file(_w(), orch.workdir / x["path"], "docs")
            except ValueError:
                pass
        try:
            _pd.start_draft(_w(), str((body or {}).get("feedback") or ""))
        except (RuntimeError, ValueError) as ex:
            raise HTTPException(409, str(ex))
        return _pd.state(_w())

    @app.post("/api/setup/stop")
    def api_setup_stop(request: Request):
        _gate(request)
        return {"stopped": _pd.stop(_w()), "draft": _pd.state(_w())}

    @app.post("/api/setup/apply")
    def api_setup_apply(body: dict, request: Request):
        """{exclude: [plan ticket ids]} — add the reviewed plan to BACKLOG.md."""
        me = _gate(request)
        try:
            r = _pd.apply(_w(), exclude=list((body or {}).get("exclude") or []), by=me, queue=bool((body or {}).get("queue")))
        except (RuntimeError, ValueError) as ex:
            raise HTTPException(409, str(ex))
        ctx.log.append(Event(task_id="kit", agent="you", type=EventType.agent_thought,
                             data={"text": f"setup: {r['added']} ticket(s) added from your docs · {r['questions']} question(s) to NEEDS YOU",
                                   "kind": "setup"}))
        return r

    @app.post("/api/setup/discard")
    def api_setup_discard(request: Request):
        _gate(request)
        _pd.discard(_w())
        return _pd.state(_w())


def loops(ctx):
    orch, log, needs_human = ctx.orch, ctx.log, ctx.needs_human

    async def _cards():
        from ... import projdocs as _pd
        await asyncio.sleep(5)
        while True:
            try:
                for c in await asyncio.to_thread(_pd.pending_cards, orch.workdir):
                    if not (needs_human._state.get(c["id"]) or {}).get("asked"):
                        needs_human._state.setdefault(c["id"], {})["asked"] = True
                        log.append(Event(task_id="setup", agent="kit", type=EventType.hook_permission,
                                         data={"id": c["id"], "ticket": (c.get("tickets") or [""])[0], "tool": "setup", "source": "setup",
                                               "detail": ", ".join(c.get("tickets") or []), "options": c.get("options") or [],
                                               "question": _pd.card_text(c)}))
                    await asyncio.to_thread(_pd.mark_raised, orch.workdir, c["id"])
            except Exception as ex:
                print(f"[projdocs] cards skipped: {ex}")
            await asyncio.sleep(10)
    return [_cards()]
