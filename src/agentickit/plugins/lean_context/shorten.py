"""v0.73.8 lean context: long test / build output is cut to what an agent acts on — the failures with a few lines
around them and the last lines — before it reaches the agent. The full output is kept in a file the agent can Read.
By rule, no model call. Short output, and any command that isn't a test / build / lint / type-check, pass through."""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

TEST_CMD = re.compile(
    r"(?:^|[\s;&|(])(?:go\s+(?:test|vet|build)|(?:npm|pnpm|yarn)\s+(?:run\s+)?(?:test|build|type-?check|lint|ci)\b|npx\s+(?:tsc|jest|vitest|playwright|eslint)|"
    r"tsc\b|jest\b|vitest\b|pytest\b|python3?\s+-m\s+(?:pytest|unittest)|cargo\s+(?:test|build|check|clippy)|mvn\s|gradlew?\s|"
    r"dotnet\s+(?:test|build)|make\b|ruff\b|mypy\b|eslint\b|next\s+(?:build|lint))", re.I)
FAIL = re.compile(r"(?i)(\bFAIL\b|--- FAIL|\berror\b|\bERR!|\bfailed\b|panic:|Traceback|AssertionError|\bexpected\b|✕|✗|×\s|"
                  r"\bUnhandled\b|\bexception\b|cannot find|undefined:|not found|Type error|TS\d{4}|\bwarning TS|exit status [1-9])")
NOISE = re.compile(r"(?i)^\s*(?:ok\s+\S+\s+[\d.]+s|PASS\b|✓|√|\s*at\s+.*node_modules|npm (?:warn|notice)|added \d+ packages|"
                   r"\d+ packages are looking for funding|run `npm fund`)")


def shorten(text: str, cmd: str, out_dir: Path, min_chars: int = 4000, keep_tail: int = 25, max_lines: int = 160):
    """(short text, full-log path) or None when it should pass through unchanged."""
    if not text or len(text) < min_chars or not TEST_CMD.search(cmd or ""):
        return None
    lines = text.splitlines()
    keep: set[int] = set()
    for i, ln in enumerate(lines):
        if FAIL.search(ln) and not NOISE.search(ln):
            keep.update(range(max(0, i - 1), min(len(lines), i + 4)))
    tail_from = max(0, len(lines) - keep_tail)
    keep.update(range(tail_from, len(lines)))
    out_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1(text[:2000].encode("utf-8", "replace")).hexdigest()[:8]
    full = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{h}.log"
    full.write_text(text, encoding="utf-8")
    picked, last = [], -2
    for i in sorted(keep):
        if len(picked) >= max_lines and i < tail_from:
            continue
        if i != last + 1:
            picked.append(f"… ({i - last - 1} lines) …" if last >= 0 else f"… ({i} lines) …" if i else "")
        picked.append(lines[i])
        last = i
    picked = [p for p in picked if p != ""]
    head = (f"[kit: output shortened from {len(lines)} lines to the failures and the last {keep_tail} lines. "
            f"Full output: {full.as_posix()} — Read it only if this isn't enough.]")
    short = head + "\n" + "\n".join(picked)
    if len(short) >= len(text) * 0.8:
        try:
            full.unlink()
        except OSError:
            pass
        return None
    return short, str(full)


NO_CAP = re.compile(r"(?:^|[\s;&|(])git(?:\.exe)?\s+(?:-C\s+\S+\s+)?(?:diff|show|log|blame)\b", re.I)


def cap(text: str, cmd: str, out_dir: Path, max_chars: int = 8000):
    """v0.80.69 (short text, full-log path) for ANY long command output: the first 60 % and the last 40 % of the budget,
    cut at line ends, the full output in a file. None = pass through (short enough, or a git diff / show / log, which a
    reviewer needs whole). Why: everything an agent reads stays in its context and is re-read on every later turn."""
    if not text or max_chars <= 0 or len(text) <= max_chars * 1.25 or NO_CAP.search(cmd or ""):
        return None
    lines = text.splitlines()
    head, used = [], 0
    for ln in lines:
        if used + len(ln) + 1 > max_chars * 0.6:
            break
        head.append(ln); used += len(ln) + 1
    tail, used = [], 0
    for ln in reversed(lines[len(head):]):
        if used + len(ln) + 1 > max_chars * 0.4:
            break
        tail.append(ln); used += len(ln) + 1
    tail.reverse()
    cut = len(lines) - len(head) - len(tail)
    if cut <= 0:      # one very long line: cut by characters
        head, tail, cut = [text[:int(max_chars * 0.6)]], [text[-int(max_chars * 0.4):]], 0
    out_dir.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1(text[:2000].encode("utf-8", "replace")).hexdigest()[:8]
    full = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{h}.log"
    full.write_text(text, encoding="utf-8")
    note = (f"[kit: long output ({len(text)} characters, {len(lines)} lines) cut to its first and last lines. Full output: "
            f"{full.as_posix()} — search it with Grep or read a range; don't print it whole.]")
    mid = f"… ({cut} lines cut) …" if cut else "… (cut) …"
    return note + "\n" + "\n".join(head) + "\n" + mid + "\n" + "\n".join(tail), str(full)
