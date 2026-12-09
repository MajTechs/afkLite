"""v0.80.54 calls to this PC's own dashboards (127.0.0.1) never go through a proxy.

httpx and urllib send every request through HTTP_PROXY / HTTPS_PROXY unless the host is in NO_PROXY. On a managed
network the proxy can't reach the PC's loopback, so `afk down` said "nothing answers" while the dashboard was up (a
field report), and a dashboard's calls to the others (Projects page: stop / start / ping) failed the same way.
"""
from __future__ import annotations

import os

LOOPBACK = ("127.0.0.1", "localhost", "::1")


def direct_loopback(env=None) -> None:
    """Add the loopback hosts to NO_PROXY / no_proxy (kept as they are when already there). Idempotent."""
    env = os.environ if env is None else env
    for key in ("NO_PROXY", "no_proxy"):
        cur = [h.strip() for h in str(env.get(key) or "").split(",") if h.strip()]
        if "*" in cur:
            continue
        add = [h for h in LOOPBACK if h not in cur]
        if add:
            env[key] = ",".join(cur + add)
