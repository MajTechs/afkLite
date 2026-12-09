"""Lean context (core): shorter test / build output, repeat reads counted (see shorten.py)."""
from __future__ import annotations

from pathlib import Path

FEATURE = "lean_context"

DEFAULTS = {"lean": {"short_output": True, "short_min_chars": 4000, "repeat_reads": "block", "repeat_images": "block",
                     "cap_output_chars": 8000}}   # v0.80.69 re-reads refused by default; any long command output is capped

SETTINGS = [
    ("context.auto_compact_window",
     dict(path="lean.short_output", tab="budget", kind="bool", default=True, label="Shorter test and build output",
          hint="A long test / build / lint / type-check result reaches the agent as its failures plus the last 25 lines; "
               "the full output is saved to a file it can open. Saves the most tokens of anything here. No model call.")),
    ("lean.short_output",
     dict(path="lean.short_min_chars", tab="budget", kind="int", default=4000, min=500, label="…only when longer than (characters)")),
    ("lean.short_min_chars",
     dict(path="lean.repeat_reads", tab="budget", kind="enum", options=["count", "block", "off"], default="block",
          label="Re-reading a file it already has",
          hint="count: only measured (the token tile shows it). block: the agent is told it already read that range and the "
               "file hasn't changed — it isn't read again.")),
    ("lean.repeat_reads",
     dict(path="lean.cap_output_chars", tab="budget", kind="int", default=8000, min=0,
          label="Longest command output an agent gets (characters, 0 = no cap)",
          hint="Longer output of any command reaches the agent as its first and last lines; the full output is saved to a "
               "file it can search. Everything an agent reads stays in its context and is re-read on every later turn. "
               "`git diff / show / log` are not cut.")),
    ("lean.cap_output_chars",
     dict(path="lean.repeat_images", tab="budget", kind="enum", options=["block", "off"], default="block",
          label="Re-reading an unchanged image",
          hint="block: an agent that already looked at a screenshot in this run is told to use what it noted — every copy of "
               "an image stays in its context. A changed image can always be read again.")),
]


def settings(w) -> dict:
    from ...config_file import load_config
    c = ((load_config(Path(w)) or {}).get("lean") or {}) if w else {}
    d = dict(DEFAULTS["lean"])
    for k in d:
        if k in c and c[k] is not None:
            d[k] = c[k]
    d["short_min_chars"] = max(500, int(d["short_min_chars"] or 4000))
    d["repeat_reads"] = d["repeat_reads"] if d["repeat_reads"] in ("count", "block", "off") else "block"
    try:
        d["cap_output_chars"] = max(0, int(d["cap_output_chars"] or 0))
    except (TypeError, ValueError):
        d["cap_output_chars"] = 8000
    d["short_output"] = bool(d["short_output"])
    d["repeat_images"] = d["repeat_images"] if d["repeat_images"] in ("block", "off") else "block"
    return d


def _out_text(tr) -> str:
    if isinstance(tr, str):
        return tr
    if isinstance(tr, dict):
        return "\n".join(str(tr.get(k) or "") for k in ("stdout", "stderr", "output") if tr.get(k)).strip()
    return ""


def shorten_reply(w, payload: dict, run=None):
    """The replacement tool result for a long test / build command (same shape as the original), or None."""
    from .shorten import shorten
    if (payload.get("tool_name") or "") not in ("Bash", "PowerShell"):
        return None
    s = settings(w)
    if not s["short_output"] and not s["cap_output_chars"]:
        return None
    tr = payload.get("tool_response")
    text = _out_text(tr)
    cmd = str((payload.get("tool_input") or {}).get("command") or "")
    cwd = Path((run or {}).get("cwd") or payload.get("cwd") or w)
    res = shorten(text, cmd, cwd / ".agentickit-scratch" / "out", s["short_min_chars"]) if s["short_output"] else None
    if not res and s["cap_output_chars"]:   # v0.80.69 any other long output: its head and tail
        from .shorten import cap
        res = cap(text, cmd, cwd / ".agentickit-scratch" / "out", s["cap_output_chars"])
    if not res:
        return None
    short, _full = res
    try:
        from ... import ext as _ext
        _ext.call("tokens.add", w, "saved:short-output", max(0, len(text) - len(short)))
    except Exception:
        pass
    if isinstance(tr, dict):
        return {**tr, "stdout": short, "stderr": ""}
    return short


SERVICES = {"tool.shorten": shorten_reply}
