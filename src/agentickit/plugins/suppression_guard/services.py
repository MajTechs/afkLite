"""v0.83.0 suppression guard: agents silence a check instead of fixing the code, or leave a comment that excuses a quick
fix ("for now", "temporary", "hack") — and nobody reads it again. Comments aren't enforceable; a check is.

Only ADDED lines of the branch diff are read (old code is not blamed), no model. Docs (.md), the kit's own folders and
test files are skipped (skipped / weakened tests are the test guard's job). `checks.suppressions`: warn (default — an
amber `suppressions` row at the merge gate, never holds the merge) | block (holds it until you override) | off.
"""
from __future__ import annotations

import re
from pathlib import Path

FEATURE = "suppression_guard"
MODES = ("warn", "block", "off")

PATTERNS: list[tuple[str, re.Pattern, str]] = [
    ("lint-off", re.compile(r"#\s*noqa\b|#\s*pylint:\s*disable|eslint-disable|//\s*nolint\b|\bNOLINT(?:NEXTLINE)?\b|"
                            r"#\s*rubocop:\s*disable|@SuppressWarnings\b|#pragma\s+warning\s+disable|#\[allow\(|"
                            r"\bshellcheck\s+disable=|//\s*swiftlint:disable|#\s*nosec\b|//\s*NOSONAR\b"),
     "a lint rule switched off"),
    ("type-off", re.compile(r"#\s*type:\s*ignore\b|@ts-ignore\b|@ts-nocheck\b|@ts-expect-error\b|#\s*mypy:\s*ignore|"
                            r"#\s*pyright:\s*ignore|\bas\s+any\b|//\s*@phpstan-ignore|@Suppress\(\"UNCHECKED"),
     "a type check switched off"),
    ("excuse", re.compile(r"(?:#|//|/\*|--|<!--)\s*.*\b(?:for now|temporar(?:y|ily)|quick ?fix|hack(?:y)?|workaround|"
                          r"good enough|band-?aid|fix later|will fix|TODO|FIXME|XXX)\b", re.I),
     "a comment that excuses a quick fix"),
]


def mode(workdir) -> str:
    try:
        from ...config_file import load_config
        v = ((load_config(Path(workdir)) or {}).get("checks") or {}).get("suppressions")
        m = "off" if v is False else str(v or "warn").lower()
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def scan_diff(diff: str) -> list[dict]:
    """[{path, line, kind, text}] for added lines that match a pattern."""
    from ...testguard import TEST_PATH
    out, cur, ln = [], "", 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip()
            cur = p[2:] if p.startswith("b/") else ("" if p == "/dev/null" else p)
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            ln = int(m.group(1)) - 1 if m else 0
            continue
        if line.startswith("+"):
            ln += 1
            if (not cur or cur.endswith((".md", ".txt", ".rst")) or cur.startswith((".brain/", ".agentickit/", ".claude/"))
                    or TEST_PATH.search(cur)):
                continue
            body = line[1:]
            for pid, rx, _why in PATTERNS:
                if rx.search(body):
                    out.append({"path": cur, "line": ln, "kind": pid, "text": body.strip()[:80]})
                    break
        elif line.startswith(" "):
            ln += 1
    return out


def gate_row(workdir, target, from_ref: str) -> dict | None:
    m = mode(workdir)
    if m == "off" or not from_ref:
        return None
    try:
        from ...proc import run as _bounded
        r = _bounded(["git", "-C", str(target), "diff", "-U0", "--no-renames", f"HEAD...{from_ref}"], capture_output=True,
                     text=True, encoding="utf-8", errors="replace", timeout=60)
        hits = scan_diff(r.stdout if r.returncode == 0 else "")
    except Exception as e:
        return {"id": "suppressions", "ok": True, "warn": True, "detail": f"not run: {e}"[:160]}
    if not hits:
        return {"id": "suppressions", "ok": True, "detail": "no new suppressions or excuse comments"}
    why = {pid: w for pid, _rx, w in PATTERNS}
    det = "; ".join(f"{h['path']}:{h['line']} {why[h['kind']]} — `{h['text']}`" for h in hits[:3])
    return {"id": "suppressions", "ok": m != "block", "warn": True,
            "detail": det + (f" (+{len(hits) - 3})" if len(hits) > 3 else "") + ("" if m == "block" else " (warning; blocking is off)")}


SERVICES = {"suppress.gate_row": gate_row}

SETTINGS = [
    ("checks.rules",
     dict(path="checks.suppressions", tab="checks", kind="select", default="warn", choices=list(MODES),
          label="Suppression guard",
          hint="New lint or type suppressions (noqa, ts-ignore, eslint-disable, nolint…) and comments that excuse a quick "
               "fix (for now, temporary, hack, TODO) in a branch's added lines: warn = an amber row at the merge gate, "
               "block = the merge waits for you, off. No model.")),
]
