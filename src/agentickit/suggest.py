"""v0.39 suggested answers for a NEEDS YOU question — on the dashboard and the phone.

When the agent already offered options (`[DECISION] … | OPTIONS: a | b`) those are the suggestions, free. Otherwise
Haiku drafts two or three short answers from the question, the ticket, the decisions that hold for it and how you
answered before (no tools, one turn, about a tenth of a cent). Drafts are cached per question
(`.agentickit/suggestions.json`); you still pick, edit or write your own — nothing is answered for you.
"""
from __future__ import annotations
from .sessions import communicate as _communicate

import asyncio
import json
import os
import re
import threading
import time
from pathlib import Path

_lock = threading.RLock()
SYSTEM = ("You draft candidate answers for the owner of a software project. An AI coding agent stopped and asked the "
          "owner the question below. Write 2 or 3 distinct, concrete answers the owner could send back as they are: "
          "each one sentence or two, decisive, using the project's own terms; the first is the one you'd recommend. "
          "No preamble, no hedging, no questions back. Reply with ONLY a JSON array of strings.")


def _path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "suggestions.json"


def _load(workdir: Path) -> dict:
    try:
        return json.loads(_path(workdir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cached(workdir: Path, cid: str) -> dict | None:
    return _load(workdir).get(cid)


def _store(workdir: Path, cid: str, row: dict) -> None:
    with _lock:
        d = _load(workdir)
        d[cid] = row
        if len(d) > 400:   # keep the newest
            d = dict(sorted(d.items(), key=lambda kv: kv[1].get("t", 0))[-300:])
        p = _path(workdir)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, indent=1), encoding="utf-8")


def context(workdir: Path, card: dict) -> str:
    """What Haiku sees: the question, its ticket, decisions that hold, recent answers you gave."""
    parts = [f"Question from the agent: {card.get('question', '')}"]
    tk = card.get("ticket") or ""
    if tk and re.search(r"(?i)ledger|done-gate|PASS", str(card.get("question") or "")):
        try:   # v0.80.42 (BUGS-T10) a suggested answer about the ledger starts from the fact, not a guess
            from .donegate import ledger_fact
            parts.append(ledger_fact(workdir, tk))
        except Exception:
            pass
    if tk:
        try:
            from .backlog import load_backlog
            t = load_backlog(Path(workdir) / "BACKLOG.md").get(tk)
            if t:
                parts.append(f"Ticket {t.id}: {t.title}\n{(t.detail or '')[:1500]}")
        except Exception:
            pass
    try:
        from . import decisions as D
        rows = [r for r in D.list_all(workdir, None, include_closed=False) if not tk or r.get("ticket") in (tk, "", None) or tk.startswith(str(r.get("ticket") or "~"))]
        if rows:
            parts.append("Decisions that hold:\n" + "\n".join(f"- Q: {r.get('question', '')[:200]} → A: {r.get('answer', '')[:200]}" for r in rows[-8:]))
    except Exception:
        pass
    return "\n\n".join(parts)[:6000]


def parse(raw: str) -> list[str]:
    """The JSON array out of a model reply (tolerates a code fence or a sentence around it)."""
    m = re.search(r"\[.*\]", raw or "", re.S)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except ValueError:
        return []
    out = []
    for x in arr if isinstance(arr, list) else []:
        s = " ".join(str(x).split())[:400]
        if s and s not in out:
            out.append(s)
    return out[:3]


async def suggest(workdir: Path, card: dict, runner=None, force: bool = False, timeout_s: float = 90) -> dict:
    """{items, source: options|haiku|none, cost, error}. Cached per card id."""
    cid = card.get("id") or ""
    if not force:
        c = cached(workdir, cid)
        if c and (c.get("items") or c.get("source") == "none"):
            return c
    if card.get("options"):
        row = {"t": time.time(), "items": list(card["options"])[:4], "source": "options", "cost": 0.0, "error": ""}
        _store(workdir, cid, row)
        return row
    if card.get("kind") == "info":
        row = {"t": time.time(), "items": [], "source": "none", "cost": 0.0, "error": ""}
        _store(workdir, cid, row)
        return row
    _kind, _st = ("claude", None)
    if runner is None:   # v0.80.6 without Claude = no Claude: the project's agent tool drafts them, or nothing does
        try:
            from . import cliagents as _ca
            _kind, _st = _ca.side_route(workdir)
        except Exception:
            _kind, _st = "claude", None
    if _kind == "off":
        row = {"t": time.time(), "items": [], "source": "none", "cost": 0.0, "error": "no model for suggested answers (this project runs without Claude; set a side model under Settings → Providers)"}
        _store(workdir, cid, row)
        return row
    if _kind == "tool":
        async def runner(_cmd, _st=_st):   # noqa: E306 — same contract as the injected test runner: returns the CLI's JSON
            r = await _ca.ask(workdir, _st[0], _st[1], SYSTEM + "\n\n" + context(workdir, card), timeout_s)
            return json.dumps({"result": r.get("text", ""), "total_cost_usd": 0.0, "is_error": bool(r.get("error")) and not r.get("text")})
    from .claudebin import claude_exe as _claude
    cmd = [_claude() if runner is None else "claude", "-p", context(workdir, card), "--model", "haiku", "--output-format", "json",
           "--max-turns", "1", "--effort", "low",
           "--strict-mcp-config", "--tools", "", "--setting-sources", "project,local", "--disable-slash-commands", "--system-prompt", SYSTEM]
    row = {"t": time.time(), "items": [], "source": f"cli:{_st[0]}" if _kind == "tool" else "haiku", "cost": 0.0, "error": ""}
    try:
        if runner is not None:
            raw = await runner(cmd)
        else:
            from .config_file import side_env as _sev
            env = _sev(workdir)   # v0.80.68 the project's endpoint and quiet env
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(workdir), env=env, stdin=asyncio.subprocess.DEVNULL,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            so, se, _timed_out = await _communicate(proc, None, timeout_s)   # v0.80.4: a timeout stops the whole tree
            if _timed_out:
                raise asyncio.TimeoutError()
            raw = so.decode("utf-8", "replace") or se.decode("utf-8", "replace")
        try:
            j = json.loads(raw)
            row["cost"] = float(j.get("total_cost_usd") or 0)
            text = str(j.get("result") or "")
            if j.get("is_error"):
                row["error"] = text[:200] or "the model returned an error"
        except ValueError:
            text = raw
        row["items"] = parse(text)
        if not row["items"] and not row["error"]:
            row["error"] = "no suggestions in the reply"
    except asyncio.TimeoutError:
        row["error"] = f"no reply in {int(timeout_s)} s"
    except Exception as e:
        row["error"] = str(e)[:200]
    if row["items"]:
        _store(workdir, cid, row)
    return row
