"""v0.53 kit decision log: every call the kit makes on its own, in one place, with its reason.

`.agentickit/kit_decisions.jsonl`, one line each: {t, ticket, kind, what, why}. Kinds: route (lean / kit), loop
(loop breaker), quota (held / would hold), firewall, deps. Read by the review card, the morning digest, the audit
pack and `GET /api/kit-decisions`. Your own answers stay in the decision register (decisions.py); this is the kit's.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

MAX_BYTES = 5_000_000


def _p(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "kit_decisions.jsonl"


def record(workdir: Path, kind: str, what: str, why: str = "", ticket: str = "") -> None:
    try:
        p = _p(workdir)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > MAX_BYTES:   # keep the newest half
            lines = p.read_text(encoding="utf-8").splitlines()
            p.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": round(time.time(), 1), "ticket": ticket, "kind": kind, "what": str(what)[:300],
                                 "why": str(why)[:500]}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read(workdir: Path, ticket: str = "", since: float = 0, limit: int = 500) -> list[dict]:
    out = []
    try:
        for ln in _p(workdir).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if ticket and r.get("ticket") != ticket:
                continue
            if since and float(r.get("t") or 0) < since:
                continue
            out.append(r)
    except OSError:
        return []
    return out[-limit:]
