"""v0.80 who may call the daemon.

The daemon has no login: it is meant for the person at this computer. A web page you visit must not be able to drive
it, and neither must a hostile name that resolves to 127.0.0.1 (DNS rebinding). Three checks, no token:

  * Host must be this computer (127.0.0.1, localhost, [::1]) — skipped under `afk up --allow-remote`, where a proxy
    in front does the authenticating;
  * a request that names an Origin must come from the kit's own pages (same host and port), and a browser's
    `Sec-Fetch-Site: cross-site` call to the API is refused;
  * a request that changes something and carries a body must be JSON (a plain HTML form can't send that).

Tools without a browser (the CLI, hooks, MCP clients, curl) send no Origin and are not affected.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

LOCAL = {"127.0.0.1", "localhost", "::1"}
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def _host(netloc: str) -> str:
    """'127.0.0.1:7777' → '127.0.0.1', '[::1]:7777' → '::1'."""
    try:
        return (urlsplit("//" + netloc).hostname or "").lower()
    except ValueError:
        return ""


def allow_remote() -> bool:
    return os.environ.get("AGENTICKIT_ALLOW_REMOTE") == "1"


def refuse(method: str, path: str, headers) -> str:
    """'' when the call may go on, else why not."""
    host = (headers.get("host") or "").strip().lower()
    remote = allow_remote()
    if not remote:
        h = _host(host)
        if h not in LOCAL and not (h == "testserver" and os.environ.get("PYTEST_CURRENT_TEST")):
            return f"this kit only answers on 127.0.0.1 / localhost (asked as {host or 'no host'})"
    origin = (headers.get("origin") or "").strip().lower()
    api = path.startswith("/api/") or path.startswith("/mcp")
    if origin:
        if origin == "null":
            if method.upper() in UNSAFE or api:
                return "calls from another page are not allowed"
        else:
            try:
                o = urlsplit(origin)
                same = o.netloc == host and o.scheme in ("http", "https")
            except ValueError:
                same = False
            if not same:
                return "calls from another site are not allowed"
    elif api and (headers.get("sec-fetch-site") or "").lower() == "cross-site":
        return "calls from another site are not allowed"
    if method.upper() in UNSAFE:
        try:
            n = int(headers.get("content-length") or 0)
        except ValueError:
            n = 1
        if (n > 0 or headers.get("transfer-encoding")) and not (headers.get("content-type") or "").lower().startswith("application/json"):
            return "send JSON (Content-Type: application/json)"
    return ""
