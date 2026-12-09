"""v0.77.6 one rule for "which ticket is this run on": the ticket id at the start of a run title.

`E1-T3: add login`, `APP-T5.2: slice two`, `web-013a-ui3 demo` → E1-T3, APP-T5.2, web-013a-ui3. Before, three Python copies
and two JS copies disagreed on lowercase ids and multi-part slice suffixes. The dashboard pages use the same pattern
(TICKET_JS below is what index.html and reactor.html carry).
"""
from __future__ import annotations

import re

TICKET_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?:\.\d+)*)")
TICKET_JS = r"/^\s*([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+(?:\.\d+)*)/"


def ticket_of(title: str) -> str:
    m = TICKET_RE.match(title or "")
    return m.group(1) if m else ""
