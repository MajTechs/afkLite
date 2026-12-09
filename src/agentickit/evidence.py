"""v0.51 evidence ledger: did the agent run the tests after its last code change, and were they green?

Built from the run's own event log (no model, no cost): every Write/Edit is a code change, every shell command that
looks like a test run (the project's pre-merge check commands, or a known test runner) is a test run, and its tool
result says whether it passed (exit status, failure counts in the output). The merge gate shows one row:

  ok    a test run after the last code change, and it passed (or the ticket changed no code)
  warn  no test run after the last code change — "tests pass" was never shown — or the last one failed

`checks.evidence`: warn (default) | block | off. Warn never stops a merge; block holds it like a red check.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

MODES = ("warn", "block", "off")
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
TEST_RE = re.compile(r"\b(pytest|py\.test|unittest|nose2|tox|nox|npm\s+(?:run\s+)?test|pnpm\s+(?:run\s+)?test|yarn\s+(?:run\s+)?test|"
                     r"node\s+--test|jest|vitest|mocha|ava|go\s+test|cargo\s+test|mvn\b[^\n]*\btest|gradlew?\b[^\n]*\btest|"
                     r"dotnet\s+test|make\s+(?:check|test)|rspec|phpunit|ctest|deno\s+test|bun\s+test)\b", re.I)
FAIL_RE = re.compile(r"(?:^|\s)(?:[1-9]\d*\s+(?:failed|failing|errors?)\b)|^FAILED\b|^# fail [1-9]|^not ok \d|"
                     r"Tests?:\s+[1-9]\d* failed|^FAIL\b|AssertionError|Traceback \(most recent call last\)", re.I | re.M)
_IGNORE_PATH = re.compile(r"(^|[\\/])(\.brain|\.agentickit|\.claude)([\\/]|$)|(^|[\\/])BACKLOG\.md$", re.I)
_CACHE: dict = {}
CACHE_S = 20


def settings(workdir: Path) -> str:
    try:
        from .config_file import load_config
        _v = (((load_config(workdir) or {}).get("checks") or {}).get("evidence"))
        m = "off" if _v is False else str(_v or "warn")
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def _input(data: dict) -> dict:
    raw = data.get("input_full") or data.get("input") or ""
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        out = {}
        for k in ("command", "file_path", "notebook_path"):
            m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.)*)' % k, str(raw))
            if m:
                out[k] = m.group(1).encode().decode("unicode_escape", errors="ignore")
        return out


def is_test_cmd(cmd: str, check_cmds: list[str] | None = None) -> bool:
    c = " ".join(cmd.split())
    for k in check_cmds or []:
        k = " ".join(str(k).split())
        if k and k in c:
            return True
    return bool(TEST_RE.search(c))


def verdict(text: str, is_error: bool) -> bool:
    """True when a test run's output reads as green."""
    if is_error:
        return False
    if FAIL_RE.search(text or ""):
        return False
    return True


def from_events(events: list, check_cmds: list[str] | None = None) -> dict:
    """events: chronological Event objects (tool_called / tool_result). Returns
    {edits, tests, last_edit, last_test, last_test_ok, after_edit, state, detail}."""
    calls: dict[str, dict] = {}
    seq = []
    for i, e in enumerate(events):
        t = e.type.value if hasattr(e.type, "value") else str(e.type)
        d = e.data or {}
        if t.endswith("tool_called"):
            tool = d.get("tool") or ""
            ti = _input(d)
            if tool in EDIT_TOOLS:
                fp = str(ti.get("file_path") or ti.get("notebook_path") or "")
                # v0.54.1: a run's worktree lives under .agentickit/worktrees/<name>/ — judge the path inside it
                fp = re.split(r"[\\/]\.agentickit[\\/]worktrees[\\/][^\\/]+[\\/]", fp)[-1]
                if fp and _IGNORE_PATH.search(fp):
                    continue
                seq.append({"i": i, "kind": "edit", "file": fp})
            elif tool in SHELL_TOOLS:
                cmd = str(ti.get("command") or "")
                if cmd and is_test_cmd(cmd, check_cmds):
                    item = {"i": i, "kind": "test", "cmd": cmd[:160], "ok": None}
                    seq.append(item)
                    if d.get("id"):
                        calls[d["id"]] = item
        elif t.endswith("tool_result"):
            item = calls.get(d.get("tool_use_id") or "")
            if item is not None:
                item["ok"] = verdict(d.get("result_full") or d.get("result_preview") or "", bool(d.get("is_error")))
    edits = [s for s in seq if s["kind"] == "edit"]
    tests = [s for s in seq if s["kind"] == "test"]
    last_edit = edits[-1]["i"] if edits else -1
    after = [s for s in tests if s["i"] > last_edit]
    last = after[-1] if after else None
    out = {"edits": len(edits), "tests": len(tests), "after_edit": len(after),
           "last_test": last["cmd"] if last else "", "last_test_ok": last["ok"] if last else None}
    if not edits:
        out.update(state="ok", detail="no code changes")
    elif last is None:
        out.update(state="warn", detail=f"no test run after the last of {len(edits)} code change(s)"
                   + (f" ({len(tests)} earlier run(s))" if tests else ""))
    elif last["ok"] is False:
        out.update(state="warn", detail=f"last test run after the final change failed: {last['cmd'][:80]}")
    else:
        out.update(state="ok", detail=f"tests run after the last change and green ({len(after)} run(s))")
    return out


def for_ticket(log, workdir: Path, ticket: str) -> dict:
    """Evidence across every run of the ticket (cached CACHE_S)."""
    k = (str(workdir), ticket)
    hit = _CACHE.get(k)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    from .outcomes import _tasks_for
    try:
        from .config_file import load_config
        checks = [str((c or {}).get("cmd") or "") for c in (((load_config(workdir) or {}).get("checks") or {}).get("pre_merge") or [])
                  if isinstance(c, dict)]
    except Exception:
        checks = []
    evs = []
    from .models import EventType
    for t in sorted(_tasks_for(log, ticket), key=lambda t: str(getattr(t, "created_at", "") or "")):
        try:
            evs.extend(log.events_for_task(t.id, types=[EventType.tool_called, EventType.tool_result]))
        except Exception:
            pass
    res = from_events(evs, checks) if evs else {"state": "none", "detail": "no tool events for this ticket"}
    _CACHE[k] = (time.time(), res)
    return res


def gate_row(log, workdir: Path, ticket: str) -> dict | None:
    mode = settings(workdir)
    if mode == "off" or not ticket or log is None:
        return None
    try:
        r = for_ticket(log, workdir, ticket)
    except Exception as e:
        return {"id": "evidence", "ok": True, "warn": True, "detail": f"evidence not read: {e}"[:160]}
    if r.get("state") == "none":
        return None
    bad = r["state"] == "warn"
    return {"id": "evidence", "ok": not (bad and mode == "block"), "warn": bad, "detail": r["detail"]}
