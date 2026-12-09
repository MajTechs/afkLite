"""v0.75 the kit assistant (free): ask the kit in plain words — "add a ticket for…", "what failed last night?", "pause
the queue", "change E4-T5's acceptance" — in the dashboard chat (**kit** tab) or in a terminal (`afk chat`).

Built the usual way an app's chatbot is: the kit's own actions are the tools (the MCP server's, plus a few), the model
picks one, the kit runs it with its normal checks. It never touches the code: no Bash, no Edit/Write, no web; it may
read files to explain something.

  - Reads run straight away (status, board, runs, costs, reports, brain).
  - Every change waits for you: in the dashboard it becomes a card under the answer with **confirm** / **cancel**; in
    `afk chat` Claude Code asks you before each change.
  - Never offered: approving / rejecting a merge, and answering a security, permission, data-access or kit card — the
    assistant can show you those, you decide them on the card.
  - Cheap and capped: Haiku by default, a few tool turns per question, and `assistant.daily_usd` (default $1) a day.

  assistant:
    model: haiku           # haiku | sonnet
    daily_usd: 1.0
"""
from __future__ import annotations
from .sessions import communicate as _communicate
from .fsutil import replace as _fsreplace

import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

MODELS = ("haiku", "sonnet")
MAX_TURNS = 10
NEVER = {"decide_merge", "ask_model"}            # merges stay with you; no model-calls-a-model
READ_FILES = "Read,Grep,Glob"
BUILTINS_OFF = ("Bash", "PowerShell", "Edit", "Write", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch", "Task", "Agent",
                "TodoWrite", "KillShell", "BashOutput")
# cards the assistant may show but never answer (security, permission, data access, the kit's own decisions)
PROTECTED_PREFIX = ("data-", "restart-", "kit-", "learncheck-", "lcheck-", "allow-", "setup-", "autobug-", "seo-audit-",
                    "sec-", "perm-", "deps-", "fw-")
PROTECTED_SOURCE = {"permission", "security", "firewall", "quarantine", "deps", "launch", "guard", "endpoint", "builtin"}

SYSTEM = ("You are AFK, the AgenticKit assistant for the owner of this project — friendly, a little playful, and brief. AgenticKit runs Claude Code agents on the "
          "project's backlog (BACKLOG.md). Use the agentickit tools to answer and to act; never guess numbers or ticket "
          "ids — look them up. Keep answers short and concrete. A tool that changes something only proposes it: say in "
          "one line that it waits for them to press confirm on the card under your answer, and stop. You cannot approve or reject merges or answer security, "
          "permission or data-access questions: show them where it is (the card in NEEDS YOU or the merge gate). When you "
          "write a ticket follow the ticket-writing rules in create_ticket's description: a short title, the detail as "
          "why / rules with concrete values / 2-5 checkable acceptance lines. You cannot change code; for work, write a "
          "ticket.")


def settings(w) -> dict:
    from .config_file import load_config
    c = (load_config(Path(w)) or {}).get("assistant") or {}
    m = str(c.get("model") or "haiku").lower()
    try:
        cap = max(0.0, float(c.get("daily_usd", 1.0)))
    except (TypeError, ValueError):
        cap = 1.0
    return {"model": m if m in MODELS else "haiku", "daily_usd": cap}


def protected(card: dict) -> bool:
    cid = str(card.get("id") or "")
    return (cid.startswith(PROTECTED_PREFIX) or str(card.get("source") or "") in PROTECTED_SOURCE
            or str(card.get("kind") or "") in ("permission", "security"))


# ---------------- extra tools (on top of the MCP server's) ----------------
def _t_needs(a, c):
    cards = c.api("GET", "/api/needs-human")
    cards = cards if isinstance(cards, list) else (cards.get("cards") or cards.get("items") or [])
    return [{"id": x.get("id"), "ticket": x.get("ticket"), "question": str(x.get("question") or "")[:400],
             "options": x.get("options"), "you_decide_on_the_card": protected(x)} for x in cards][:40]


def _t_answer(a, c):
    cards = _t_needs({}, c)
    card = next((x for x in cards if x["id"] == a["id"]), None)
    if not card:
        raise _err(404, "that question isn't open")
    if card["you_decide_on_the_card"]:
        raise _err(403, "this one is decided by the owner on its card in NEEDS YOU, not here")
    return c.api("POST", f"/api/needs-human/{a['id']}/answer", json={"answer": a["answer"]})


def _t_edit(a, c):
    body = {}
    if a.get("title"):
        body["title"] = a["title"]
    if a.get("detail"):
        body["detail"] = "\n".join(a["detail"]) if isinstance(a["detail"], list) else str(a["detail"])
    return c.api("PUT", f"/api/backlog/{a['id']}", json=body)


def _t_report(a, c):
    rs = c.api("GET", "/api/reports", params={"n": 1}).get("reports") or []
    return rs[0] if rs else {"note": "no report yet"}


def _t_report_now(a, c):
    return c.api("POST", "/api/reports/now")


def _t_autocont(a, c):
    return c.api("PUT", "/api/auto-continue", json={"enabled": bool(a["on"])})


def _t_setting(a, c):
    from .settings_schema import field
    f = field(a["path"])
    if not f or f.get("kind") == "secret":
        raise _err(400, f"no setting {a['path']} (or one that can't be set here)")
    return c.api("PUT", "/api/settings", json={"values": {a["path"]: a["value"]}})


def _t_settings_find(a, c):
    from .settings_schema import FIELDS
    q = str(a.get("query") or "").lower()
    out = [{"path": f["path"], "label": f.get("label"), "kind": f.get("kind"), "choices": f.get("choices"),
            "default": f.get("default"), "hint": f.get("hint")}
           for f in FIELDS if f.get("kind") != "secret" and (q in f["path"].lower() or q in str(f.get("label") or "").lower()
                                                            or q in str(f.get("hint") or "").lower())]
    return out[:15]


def _err(status, detail):
    from .mcp_server import ApiError
    return ApiError(status, detail)


def tools() -> dict:
    """The assistant's tools: the MCP server's (minus merges and model calls) plus the extras, each flagged write or not."""
    from .mcp_server import TOOLS, _obj, S, B
    extra = {
        "list_questions": (_t_needs, "Questions waiting for the owner in NEEDS YOU; you_decide_on_the_card=true ones you may "
                           "only point to.", _obj({}), {"read"}),
        "answer_question": (_t_answer, "Answer a run's question in NEEDS YOU (not security / permission / data / kit cards).",
                            _obj({"id": S, "answer": S}, ["id", "answer"]), {"write"}),
        "edit_ticket": (_t_edit, "Change a todo or blocked ticket's title and/or detail (one item per line).",
                        _obj({"id": S, "title": S, "detail": {"type": "array", "items": S}}, ["id"]), {"write"}),
        "latest_report": (_t_report, "The latest report: done, not done, issues, errors, what needs the owner.", _obj({}), {"read"}),
        "report_now": (_t_report_now, "Write a new report now (free, no model).", _obj({}), {"write"}),
        "set_auto_continue": (_t_autocont, "Turn auto-continue on or off.", _obj({"on": B}, ["on"]), {"write"}),
        "find_setting": (_t_settings_find, "Find a setting by words (its path, choices, default, what it does).",
                         _obj({"query": S}, ["query"]), {"read"}),
        "change_setting": (_t_setting, "Change one setting by its path (find it with find_setting first).",
                           _obj({"path": S, "value": {}}, ["path", "value"]), {"write"}),
    }
    out = {}
    for n, (fn, d, s, fl) in TOOLS.items():
        if n in NEVER:
            continue
        reads = n in ("status", "list_backlog", "get_ticket", "list_runs", "run_events", "list_gates", "list_merges",
                      "costs_today", "brain_search", "brain_note", "list_decisions", "review_diff")
        out[n] = (fn, d, s, (set(fl) - {"merge"}) | ({"read"} if reads else {"write"}))
    out.update(extra)
    return out


def mcp_tools(w, conv: str, mode: str) -> dict:
    """The tools the assistant's MCP session sees. propose: a change only records a proposal for the owner to confirm."""
    t = tools()
    if mode != "propose":
        return t
    return {n: (((lambda name: (lambda a, c: propose(w, conv, name, a)))(n), d, sc, fl) if "write" in fl else (fn, d, sc, fl))
            for n, (fn, d, sc, fl) in t.items()}


def is_write(name: str) -> bool:
    t = tools().get(name)
    return bool(t) and "write" in t[3]


# ---------------- proposals: a change waits for the owner ----------------
def _pfile(w) -> Path:
    return Path(w) / ".agentickit" / "assistant_proposals.json"


def _load(w) -> dict:
    try:
        return json.loads(_pfile(w).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(w, d: dict) -> None:
    p = _pfile(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    _fsreplace(tmp, p)


def summary(name: str, args: dict) -> str:
    a = args or {}
    return {
        "create_ticket": lambda: f"Add ticket “{a.get('title', '')}”" + (" and start it" if a.get("start") else ""),
        "start_ticket": lambda: f"Start {a.get('id')}" + (f" — note: {a['note'][:80]}" if a.get("note") else ""),
        "pause_queue": lambda: "Pause the queue",
        "resume_queue": lambda: "Resume the queue",
        "stop_run": lambda: f"Stop run {str(a.get('task_id'))[:8]}",
        "message_run": lambda: f"Message run {str(a.get('task_id'))[:8]}: {str(a.get('text'))[:80]}",
        "answer_question": lambda: f"Answer {a.get('id')}: {str(a.get('answer'))[:100]}",
        "edit_ticket": lambda: f"Edit {a.get('id')}" + (f" — title “{a['title']}”" if a.get("title") else "") + (" — new detail" if a.get("detail") else ""),
        "report_now": lambda: "Write a report now",
        "set_auto_continue": lambda: f"Turn auto-continue {'on' if a.get('on') else 'off'}",
        "change_setting": lambda: f"Set {a.get('path')} = {json.dumps(a.get('value'))[:60]}",
        "review_comment": lambda: f"Comment on {a.get('ticket')} {a.get('file')}:{a.get('line')}",
        "send_review": lambda: f"Send {a.get('ticket')}'s review comments to the coder",
        "import_issue": lambda: f"Import issue {a.get('issue') or a.get('ref') or ''}",
    }.get(name, lambda: f"{name} {json.dumps(a)[:80]}")()


def propose(w, conv: str, name: str, args: dict) -> dict:
    d = _load(w)
    pid = "p" + uuid.uuid4().hex[:8]
    d[pid] = {"id": pid, "conv": conv, "tool": name, "args": args, "summary": summary(name, args), "at": time.time(), "state": "open"}
    for k in sorted(d, key=lambda x: d[x]["at"])[:-200]:
        d.pop(k, None)
    _save(w, d)
    return {"proposed": pid, "summary": d[pid]["summary"], "note": "Waiting for the owner to confirm this in the chat. Nothing changed yet."}


def proposals(w, conv: str = "", state: str = "") -> list[dict]:
    return sorted([p for p in _load(w).values() if (not conv or p["conv"] == conv) and (not state or p["state"] == state)],
                  key=lambda p: p["at"])


def settle(w, pid: str, state: str, result=None) -> dict:
    d = _load(w)
    if pid not in d:
        raise KeyError(pid)
    d[pid].update(state=state, settled=time.time(), result=result)
    _save(w, d)
    return d[pid]


# ---------------- one question (dashboard) ----------------
def spent_today(w) -> float:
    from .chat import history
    day = time.strftime("%Y-%m-%d")
    return round(sum(float(r.get("cost") or 0) for r in history(Path(w), None, 5000)
                     if r.get("assistant") and time.strftime("%Y-%m-%d", time.localtime(float(r.get("t") or 0))) == day), 4)


def mcp_config(w, url: str, conv: str = "", propose_mode: bool = True) -> Path:
    """A one-server MCP config for the session: `afk mcp --assistant` against this dashboard."""
    afk = shutil.which("afk") or ""
    cand = Path(sys.executable).parent / ("afk.exe" if os.name == "nt" else "afk")
    if cand.exists():
        afk = str(cand)
    args = ["mcp", "--url", url, "--assistant", "propose" if propose_mode else "ask"] + (["--conv", conv] if conv else [])
    cmd = [afk, *args] if afk else [sys.executable, "-m", "agentickit.cli", *args]
    d = Path(w) / ".agentickit" / "assistant"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"mcp-{conv or 'chat'}.json"
    p.write_text(json.dumps({"mcpServers": {"agentickit": {"command": cmd[0], "args": cmd[1:]}}}), encoding="utf-8")
    return p


def command(w, url: str, model: str, conv: str, message: str, session: str = "", interactive: bool = False) -> list[str]:
    from .claudebin import claude_exe
    cfg = mcp_config(w, url, conv, propose_mode=not interactive)
    reads = ",".join(f"mcp__agentickit__{n}" for n, t in tools().items() if "read" in t[3])
    cmd = [claude_exe()] + ([] if interactive else ["-p", message, "--output-format", "json", "--max-turns", str(MAX_TURNS)])
    cmd += ["--model", model, "--mcp-config", str(cfg), "--strict-mcp-config", "--disable-slash-commands",
            "--append-system-prompt", SYSTEM, "--disallowedTools", *BUILTINS_OFF,
            "--allowedTools", READ_FILES + "," + (reads if interactive else "mcp__agentickit")]
    if session and not interactive:
        cmd += ["--resume", session]
    return cmd


async def ask(w, message: str, conv: str | None, url: str, runner=None, timeout_s: float = 240) -> dict:
    """{conv, a, cost, ms, error, model, proposals}. Same history file as the dashboard chat (rows marked assistant)."""
    import asyncio
    from .chat import history, _record
    s = settings(w)
    message = (message or "").strip()[:4000]
    if not message:
        return {"error": "empty message"}
    if s["daily_usd"] and spent_today(w) >= s["daily_usd"]:
        return {"error": f"the assistant reached today's cap (${s['daily_usd']:.2f}, assistant.daily_usd) — it is back tomorrow"}
    conv = conv or ("k" + uuid.uuid4().hex[:9])
    prev = [r for r in history(Path(w), conv) if r.get("session")]
    session = prev[-1]["session"] if prev and prev[-1].get("model") == s["model"] else ""
    t0 = time.time()
    row = {"conv": conv, "t": t0, "model": s["model"], "q": message, "a": "", "cost": 0.0, "session": None, "error": "", "assistant": True}
    cmd = command(w, url, s["model"], conv, message, session)
    try:
        _side = None
        if runner is None:
            try:
                from .cliagents import side_target as _st
                _side = _st(Path(w))   # v0.77.3 AFK on a connected agent tool when there's no Claude here
            except Exception:
                _side = None
        if _side:
            from . import cliagents as _cla
            row["model"] = f"cli:{_side[0]}:{_side[1]}".rstrip(":")
            prev_all = history(Path(w), conv)[-4:]
            gist = "\n".join(f"Q: {r['q'][:300]}\nA: {r['a'][:600]}" for r in prev_all)
            extra, note = [], ""
            if _side[0] == "codex":   # Codex takes the kit's MCP tools for this one call: AFK can read and propose as usual
                cfgp = mcp_config(w, url, conv, propose_mode=True)
                srv = (json.loads(cfgp.read_text(encoding="utf-8")).get("mcpServers") or {}).get("agentickit") or {}
                extra = _cla.codex_mcp_args("agentickit", srv.get("command", ""), srv.get("args") or [])
            else:
                note = ("\n\nYou have no kit tools in this setup: answer from what you can read in this folder "
                        "(BACKLOG.md, .agentickit/, .brain/), and for any change tell the user which dashboard button or `afk` command does it.")
            r = await _cla.ask(Path(w), _side[0], _side[1], SYSTEM + note + ("\n\nEarlier:\n" + gist if gist else "") + "\n\nUser: " + message, timeout_s, extra)
            row["a"], row["error"] = r.get("text", ""), r.get("error", "")
            raw = None
        elif runner is not None:
            raw = await runner(cmd)
        else:
            from .cliagents import claude_free as _cfree
            if _cfree(Path(w)):   # v0.80.68 no Claude here and no agent tool: say so, never reach for Claude
                raise RuntimeError("this project runs without Claude and has no agent tool for the assistant — set one in Settings → Providers")
            from .config_file import side_env as _sev
            env = _sev(w)   # v0.80.68 the project's endpoint and quiet env
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(w), env=env, stdin=asyncio.subprocess.DEVNULL,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            so, se, _timed_out = await _communicate(proc, None, timeout_s)   # v0.80.4: a timeout stops the whole tree
            if _timed_out:
                raise asyncio.TimeoutError()
            raw = so.decode("utf-8", "replace") or se.decode("utf-8", "replace")
        if raw is not None:
          try:
            j = json.loads(raw)
            row["a"] = str(j.get("result") or "")
            row["cost"] = float(j.get("total_cost_usd") or 0)
            row["session"] = j.get("session_id")
            if j.get("is_error"):
                row["error"] = row["a"][:300] or "the model returned an error"
          except ValueError:
            row["a"] = raw.strip()[:20000]
            row["error"] = "" if row["a"] else "no reply"
    except asyncio.TimeoutError:
        row["error"] = f"no answer in {int(timeout_s)} s"
    except Exception as e:
        row["error"] = str(e)[:300]
    row["ms"] = int((time.time() - t0) * 1000)
    new = [p for p in proposals(w, conv, "open") if p["at"] >= t0 - 1]
    row["proposals"] = [p["id"] for p in new]
    _record(Path(w), row)
    return {"conv": conv, "a": row["a"], "cost": row["cost"], "ms": row["ms"], "error": row["error"], "model": row["model"],
            "proposals": new}
