"""Attention plugin (core): your touches per merged ticket — the number to push down. See services.py."""
from __future__ import annotations

FEATURE = "attention"


def register(app, ctx):
    import asyncio
    from datetime import datetime, timedelta, timezone

    log = ctx.log

    @app.get("/api/attention")
    async def api_attention(days: int = 7):
        from . import services as S
        days = max(1, min(60, int(days)))
        since = (datetime.now(timezone.utc).date() - timedelta(days=2 * days)).isoformat()
        types = list(S.TOUCH_TYPES) + ["merge.auto_approved", "merge.completed"]
        evs = await asyncio.to_thread(log.events_of_type_since, types, since)
        return S.compute(evs, days=days)
