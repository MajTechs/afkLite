"""Lean context plugin (core): shorter test / build output (services.py, shorten.py) and repeat reads — counted, or
refused when the agent already has that range of an unchanged file."""
from __future__ import annotations

import os
from pathlib import Path

FEATURE = "lean_context"
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")


def _key(payload: dict, run) -> tuple | None:
    ti = payload.get("tool_input") or {}
    fp = str(ti.get("file_path") or "")
    if not fp:
        return None
    cwd = Path((run or {}).get("cwd") or payload.get("cwd") or ".")
    p = Path(fp) if os.path.isabs(fp) else cwd / fp
    try:
        m = p.stat().st_mtime
    except OSError:
        return None
    # v0.80.57 per session (a subagent hasn't seen what the manager read) and per compaction (after one, what was read is
    # gone from the context, so reading it again isn't a repeat)
    who = str(payload.get("agent_id") or "main")
    return (str(p).replace("\\", "/").lower(), int(ti.get("offset") or 0), int(ti.get("limit") or 0), who), \
        (m, int((run or {}).get("compactions") or 0))


_READS: dict[str, dict] = {}   # v0.75.2: task id -> {(file, offset, limit): mtime}; kept here, not in the run's live data (the
                               # fleet API serialises that, and these tuple keys made it log "odd dict key")


def _reads(task_id: str) -> dict:
    if task_id not in _READS and len(_READS) >= 64:
        _READS.pop(next(iter(_READS)), None)
    return _READS.setdefault(task_id, {})


def register(app, ctx):
    from .services import settings
    from ... import ext as _ext
    w = ctx.workdir

    async def _pre(task_id, payload, run, ev):
        if run is None or (payload.get("tool_name") or "") != "Read":
            return None
        st = settings(w)
        img = str((payload.get("tool_input") or {}).get("file_path") or "").lower().endswith(IMAGE_EXT)
        if not (st["repeat_reads"] == "block" or (img and st["repeat_images"] == "block")):
            return None
        k = _key(payload, run)
        if not k:
            return None
        seen = _READS.get(task_id, {}).get(k[0])
        if seen is not None and seen == k[1] and img:
            # v0.80.57 seen live: one screenshot read 50 times by one run; every copy stays in the context
            from ...hooks import deny_response
            return deny_response("PreToolUse", "You already looked at this image in this session and it hasn't changed. "
                                 "Use what you noted about it (scroll up); look again only after it changes.")
        if seen is not None and seen == k[1]:
            from ...hooks import deny_response
            return deny_response("PreToolUse", "You already read this range of the file in this session and it hasn't "
                                 "changed since. Use what you read earlier (scroll up); read a different range if you need more.")
        return None

    async def _post(task_id, payload, run, ev):
        if run is None or (payload.get("tool_name") or "") not in ("Read", "Edit", "Write", "MultiEdit"):
            return
        st = settings(w)
        mode = st["repeat_reads"]
        if mode == "off" and st["repeat_images"] == "off":
            return
        k = _key(payload, run)
        if not k:
            return
        reads = _reads(task_id)
        if payload.get("tool_name") != "Read":   # an edit changes the file: later reads of it aren't repeats
            for key in [x for x in reads if x[0] == k[0][0]]:
                reads.pop(key, None)
            return
        if reads.get(k[0]) == k[1]:
            _ext.call("tokens.add_payload", w, "repeat:Read", payload.get("tool_response"))
            run["lean_repeats"] = int(run.get("lean_repeats") or 0) + 1
        reads[k[0]] = k[1]

    app.state.hooks["pre_tool"].append(_pre)
    app.state.hooks["post_tool"].append(_post)
