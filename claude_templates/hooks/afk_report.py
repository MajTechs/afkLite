#!/usr/bin/env python3
"""AgenticKit worker report (v0.25) — an agent tells the kit where it stands, in one line.

    "$AGENTICKIT_PY" .claude/hooks/afk_report.py checkpoint "tests green for /healthz; next: README"
    states: checkpoint | needs-input | stuck | done      (note ≤ 1000 chars)

checkpoint  → the next run of this ticket starts from it (Resume block)
needs-input → a NEEDS YOU card (the run keeps going; stop if you can't)
stuck       → the run shows as stuck on the dashboard
done        → informational

Silent no-op outside an afk run (no AGENTICKIT_URL / AGENTICKIT_TASK_ID). Always exits 0.
"""
import json
import os
import sys
import urllib.request


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: afk_report.py <checkpoint|needs-input|stuck|done> \"<note>\"")
        return 0
    url = os.environ.get("AGENTICKIT_URL", "").rstrip("/")
    task = os.environ.get("AGENTICKIT_TASK_ID", "")
    if not url or not task:
        return 0
    body = {"task_id": task, "ticket": os.environ.get("AGENTICKIT_TICKET", ""), "state": sys.argv[1],
            "note": " ".join(sys.argv[2:])[:1000], "agent": os.environ.get("AGENTICKIT_AGENT", "")}
    try:
        req = urllib.request.Request(url + "/api/report", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            print(json.loads(r.read().decode("utf-8")).get("note", "recorded"))
    except Exception as e:
        print(f"report not delivered ({e}) — carry on")
    return 0


if __name__ == "__main__":
    sys.exit(main())
