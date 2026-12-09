"""Tiered checks plugin (core): checks marked `when: after_merge` run on the integration branch after N merges or when
the queue is idle, not before every merge. See tiered.py."""
from __future__ import annotations

import asyncio

FEATURE = "tiered_checks"


def _branch(w):
    try:
        from ...checks import ChecksRunner
        return ChecksRunner(None, w)._integration()
    except Exception:
        return "main"


def register(app, ctx):
    w = ctx.workdir

    @app.get("/api/checks/after-merge")
    def api_after_merge():
        """Waiting merges, the last after-merge run and its settings."""
        from ... import tiered as _t
        return {"state": _t.load(w), "settings": _t.settings(w), "configured": _t.configured(w)}

    @app.post("/api/checks/after-merge/run")
    async def api_after_merge_run():
        """Run the after-merge checks now (with whatever merges are waiting)."""
        from ... import tiered as _t
        if _t.load(w).get("running"):
            return {"ok": False, "detail": "already running"}
        asyncio.get_running_loop().create_task(_go(ctx, "asked from the dashboard"))
        return {"ok": True}


async def _go(ctx, why):
    from ... import tiered as _t
    from ...models import Event, EventType
    w = ctx.workdir
    runner = getattr(ctx.native, "checks", None)
    merges = getattr(ctx.native, "merges", None)
    if runner is None:
        return

    def emit(text):
        try:
            ctx.log.append(Event(task_id="after-merge", agent="kit", type=EventType.agent_thought,
                                 data={"text": text, "kind": "checks"}))
        except Exception:
            pass

    def verify(sha, ticket, verdict):
        if merges is not None:
            try:
                merges.verify({"merge_commit": sha, "ticket": ticket, "verdict": verdict,
                               "gate_verdict": "PASS" if verdict == "pass" else "FAIL"})
            except Exception as e:
                print(f"[after-merge] verify record skipped: {e}")

    try:
        await _t.run(w, runner, _branch(w), verify=verify, emit=emit, why=why)
    except Exception as e:
        print(f"[after-merge] run failed: {e}")


def loops(ctx):
    async def _loop():
        from ... import tiered as _t
        from ... import features as _ft
        await asyncio.sleep(60)
        while True:
            try:
                if _ft.on(ctx.workdir, FEATURE):
                    live = len(ctx.fleet.snapshot()) if ctx.fleet is not None else 0
                    why = _t.due(ctx.workdir, live)
                    if why:
                        await _go(ctx, why)
            except Exception as e:
                print(f"[after-merge] check skipped: {e}")
            await asyncio.sleep(60)
    return [_loop()]
