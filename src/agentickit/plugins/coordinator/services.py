"""PC-wide coordinator services (see ext.py)."""
from __future__ import annotations

FEATURE = "coordinator"


def _auto_hold(w):
    """'' = auto-continue may start a ticket now (a slot is reserved); else why it waits."""
    from ...coord import may_start
    ok, why = may_start(w)
    return "" if ok else why


def _dashboards(w):
    """v0.74: the kit dashboards running on this PC (the one-click update stops and restarts them all)."""
    from ...coord import overview
    return [{"workdir": p["workdir"], "port": p["port"], "name": p["name"]} for p in overview()["projects"] if p.get("up") and p.get("port")]


SERVICES = {"runs.auto_hold": _auto_hold, "runs.dashboards": _dashboards}
