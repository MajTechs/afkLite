#!/usr/bin/env python3
"""AgenticKit hygiene hook (UPGRADES §43/§52) — PreToolUse for Bash / PowerShell.

No-op without AGENTICKIT_TASK_ID. Exits 2 with a hint for:
  - a long sleep: `sleep N` (also `5m`), `Start-Sleep -s/-Seconds/positional N` /
    `-Milliseconds` (converted), `timeout /t N`, above AGENTICKIT_MAX_SLEEP (60 s)
  - a `for` loop of short sleeps whose total is over AGENTICKIT_MAX_WAIT (300 s), when the count and sleep are literal
  - v0.80.57 a poll: sleeping AGENTICKIT_POLL_MIN (20 s) or more, then reading a file (tail / grep / cat) — `afk wait`
    does that in one call
  - `cat`/`type`/`Get-Content` of a .log/.txt/.out over AGENTICKIT_MAX_CAT_KB (200) with no
    tail/head/grep/Select-String/-Tail/-TotalCount/-n
Everything else — and every internal error — passes (exit 0). `ctest --timeout 400` is not a
sleep.
"""
import json
import os
import re
import sys


WAIT_HINT = ("Wait in one call instead: \"$AGENTICKIT_PY\" -m agentickit wait --file <log> --until 'DONE|EXIT|Error' "
             "[--pid <pid>] - it returns when the pattern shows or the process ends (up to 9 min; exit 3 = still running, "
             "call it again).")


def main() -> int:
    if not os.environ.get("AGENTICKIT_TASK_ID"):
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    try:
        cmd = str((payload.get("tool_input") or {}).get("command") or "")
        if not cmd:
            return 0
        max_sleep = int(os.environ.get("AGENTICKIT_MAX_SLEEP", "60"))
        max_cat_kb = int(os.environ.get("AGENTICKIT_MAX_CAT_KB", "200"))

        # --- long sleeps ---
        for m in re.finditer(r"\bsleep\s+(\d+)(m)?\b", cmd, re.I):
            secs = int(m.group(1)) * (60 if m.group(2) else 1)
            if secs > max_sleep:
                return _block(f"`{m.group(0)}` exceeds {max_sleep}s. " + WAIT_HINT)
        for m in re.finditer(r"Start-Sleep\s+(?:-s(?:econds)?\s+)?(\d+)", cmd, re.I):
            if int(m.group(1)) > max_sleep:
                return _block(f"Start-Sleep {m.group(1)}s exceeds {max_sleep}s - poll instead.")
        for m in re.finditer(r"Start-Sleep\s+-Milliseconds\s+(\d+)", cmd, re.I):
            if int(m.group(1)) / 1000 > max_sleep:
                return _block(f"Start-Sleep exceeds {max_sleep}s - poll instead.")
        for m in re.finditer(r"\btimeout\s+/t\s+(\d+)", cmd, re.I):
            if int(m.group(1)) > max_sleep:
                return _block(f"`timeout /t {m.group(1)}` exceeds {max_sleep}s - poll instead.")

        # --- v0.80.47 a loop of short sleeps that outlasts the Bash call (seen: `for i in $(seq 1 20); do sleep 30; done`
        #     killed at 10 min). Count x sleep, when both are literal.
        max_wait = int(os.environ.get("AGENTICKIT_MAX_WAIT", "300"))
        for m in re.finditer(r"\bfor\s+\w+\s+in\s+(?:\$\(\s*seq\s+(?:(\d+)\s+)?(\d+)\s*\)|\{(\d+)\.\.(\d+)\})\s*;?\s*do\b(.*?)\bdone\b",
                             cmd, re.I | re.S):
            lo, hi = (int(m.group(1) or 1), int(m.group(2))) if m.group(2) else (int(m.group(3)), int(m.group(4)))
            body = m.group(5) or ""
            per = sum(int(x) * (60 if u else 1) for x, u in re.findall(r"\bsleep\s+(\d+)(m)?\b", body, re.I))
            per += sum(int(x) for x in re.findall(r"Start-Sleep\s+(?:-s(?:econds)?\s+)?(\d+)", body, re.I))
            total = max(0, hi - lo + 1) * per
            if total > max_wait:
                return _block(f"that loop waits up to {total}s; a Bash call ends at 10 min and a wait over {max_wait}s "
                              "wastes the turn. Run the job in the background (output to a file). " + WAIT_HINT)

        # --- v0.80.57 a poll (seen live: ~380 `sleep 55; tail log` turns in two days on one project, each re-reading the
        #     whole context). A `for` loop's sleeps count once per pass; `until …; do sleep 2; done` (waits for a
        #     condition, ends when it's met) passes.
        poll_min = int(os.environ.get("AGENTICKIT_POLL_MIN", "20"))
        reads = re.search(r"\b(tail|grep|cat|head|wc|Get-Content|Select-String|type)\b", cmd, re.I)
        if reads and not re.search(r"\buntil\b|\bwhile\b", cmd) and not re.search(r"agentickit\s+wait\b|\bafk\s+wait\b", cmd):
            slept = sum(int(x) * (60 if u else 1) for x, u in re.findall(r"\bsleep\s+(\d+)(m)?\b", cmd, re.I))
            slept += sum(int(x) for x in re.findall(r"Start-Sleep\s+(?:-s(?:econds)?\s+)?(\d+)", cmd, re.I))
            if slept >= poll_min:
                return _block(f"this sleeps {slept}s and then reads a file - a poll, and each poll re-reads your whole "
                              "context. " + WAIT_HINT)

        # --- cat of a big log without a tail ---
        if re.search(r"\b(cat|type|Get-Content)\b", cmd, re.I) and \
                re.search(r"\.(log|txt|out)\b", cmd, re.I) and \
                not re.search(r"\b(tail|head|grep|Select-String)\b|-Tail|-TotalCount|\s-n\b", cmd, re.I):
            # only block when the file is actually large
            for m in re.finditer(r"([^\s\"']+\.(?:log|txt|out))", cmd, re.I):
                p = m.group(1)
                try:
                    if os.path.getsize(p) > max_cat_kb * 1024:
                        return _block(f"{p} is over {max_cat_kb}KB - use `tail -n 200` / `grep` "
                                      f"instead of cat (you'll blow the context otherwise).")
                except OSError:
                    pass
    except Exception:
        return 0
    return 0


def _block(hint: str) -> int:
    sys.stderr.write(hint + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
