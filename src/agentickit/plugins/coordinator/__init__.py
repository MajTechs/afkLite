"""PC-wide coordinator plugin (pro): several projects on one PC share one plan and one machine — a cap on runs at
once across all of them, and a priority order. See coord.py."""
from __future__ import annotations

import asyncio

from fastapi import HTTPException, Request

FEATURE = "coordinator"
NAV = [{"id": "projects", "label": "PROJECTS", "href": "/projects"}]
_APP = {}


def register(app, ctx):
    from ... import coord as _co
    _APP["app"] = app

    def _need_me(request):
        from ... import ext as _ext
        me = ctx.me(request)
        if not me and _ext.call("people.enabled", ctx.workdir, default=False):
            raise HTTPException(401, "sign in first — name and PIN")
        return me

    @app.get("/api/coord")
    def api_coord():
        o = _co.overview()
        o["me"] = _co.pid_of(ctx.workdir)
        return o

    @app.post("/api/coord/order")
    def api_coord_order(body: dict, request: Request):
        _need_me(request)
        order = [str(x) for x in (body.get("order") or [])][:50]
        if not order:
            raise HTTPException(400, "order: the project ids, highest priority first")
        return _co.set_order(order)

    @app.post("/api/coord/cap")
    def api_coord_cap(body: dict, request: Request):
        _need_me(request)
        try:
            cap = int(body.get("cap"))
        except (TypeError, ValueError):
            raise HTTPException(400, "cap: a number from 1 to 8")
        if not 1 <= cap <= 8:
            raise HTTPException(400, "cap: a number from 1 to 8")
        return _co.set_cap(cap)


    @app.post("/api/coord/projects/{pid}/stop")
    def api_coord_stop(pid: str, body: dict, request: Request):
        """v0.80.49 {mode: drain | now} — stop that project's dashboard (this one too: the page goes offline)."""
        _need_me(request)
        mode = str((body or {}).get("mode") or "")
        if mode not in ("drain", "now"):
            raise HTTPException(400, "mode: drain or now")
        try:
            return _co.stop(pid, mode)
        except KeyError:
            raise HTTPException(404, "no such project")
        except Exception as e:
            raise HTTPException(409, str(e))

    @app.post("/api/coord/projects/{pid}/start")
    def api_coord_start(pid: str, request: Request):
        """v0.80.49 start a stopped project's dashboard in the background (its log: .agentickit/daemon.log)."""
        _need_me(request)
        try:
            return _co.start(pid)
        except KeyError:
            raise HTTPException(404, "no such project")
        except Exception as e:
            raise HTTPException(409, str(e))


def loops(ctx):
    async def _beat_loop():
        from ... import coord as _co
        from ... import __version__ as _v
        await asyncio.sleep(2)
        while True:
            try:
                app = _APP.get("app")
                ac = getattr(getattr(app, "state", None), "autocont", None) if app else None
                st = await asyncio.to_thread(ac.status) if ac else {}
                live = len(getattr(ctx.fleet, "runs", {}) or {})
                await asyncio.to_thread(_co.beat, ctx.workdir, ctx.port, live, _co.wants_of(st), _v, (st or {}).get("state", ""))
            except Exception as e:
                print(f"[coord] heartbeat: {e}")
            await asyncio.sleep(10)
    return [_beat_loop()]
