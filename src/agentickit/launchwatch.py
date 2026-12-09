"""v0.51 AI-CLI launch alarm: an AI coding CLI started with its safety off by something that isn't you or the kit.

Supply-chain attacks now ship a postinstall script that runs `claude --dangerously-skip-permissions` (or codex / gemini
with their bypass flags) to search the machine for secrets. Every SCAN_S seconds the daemon lists processes (psutil,
no model, no cost) and raises a security alert when an AI CLI runs with a bypass flag AND its parent chain holds a
package manager or install script (npm / pnpm / yarn / bun / pip / uv / poetry / node-gyp / setup.py / postinstall)
— the kit's own runs (children of this daemon) are never flagged. Alert only: nothing is killed.

`security.launch_watch`: warn (default) | off.
"""
from __future__ import annotations

import os
import re

SCAN_S = 30
AI_CLI = re.compile(r"(^|[\\/])(claude|codex|gemini|qwen|q|amp|cursor-agent|aider|opencode|crush|goose)(\.exe|\.cmd|\.js)?$", re.I)
AI_JS = re.compile(r"@anthropic-ai[\\/]claude-code|@openai[\\/]codex|@google[\\/]gemini-cli|@qwen-code|@sourcegraph[\\/]amp", re.I)
BYPASS = re.compile(r"--dangerously-skip-permissions|--permission-mode[ =]bypassPermissions|--yolo\b|--full-auto\b|"
                    r"--dangerously-bypass-approvals-and-sandbox|--trust-all-tools|--approval-mode[ =]yolo|(?:^|\s)-y(?:\s|$)", re.I)
INSTALLER = re.compile(r"\b(?:npm|pnpm|yarn|bun)(?:\.cmd|\.exe|\.js|-cli\.js)?\b.*\s(?:install|i|add|ci|rebuild)(?:\s|$)|"
                       r"\bpip3?(?:\.exe)?\b.*\sinstall\b|\b(?:uv|poetry|pdm)(?:\.exe)?\s.*\b(?:add|install|sync)\b|"
                       r"node-gyp|setup\.py|\b(?:pre|post)install\b|install\.js\b", re.I)


def settings(workdir) -> str:
    try:
        from .config_file import load_config
        _v = (((load_config(workdir) or {}).get("security") or {}).get("launch_watch"))
        m = "off" if _v is False else str(_v or "warn")
    except Exception:
        m = "warn"
    return m if m in ("warn", "off") else "warn"


def is_ai_cli(cmdline: list[str]) -> bool:
    if not cmdline:
        return False
    if AI_CLI.search(cmdline[0]):
        return True
    return len(cmdline) > 1 and bool(re.search(r"(^|[\\/])(node|bun|deno)(\.exe)?$", cmdline[0], re.I)) and bool(AI_JS.search(" ".join(cmdline[1:3])))


def judge(chain: list[dict], own_pids: set[int]) -> str:
    """chain: [{pid, cmdline: [...]}] from the process up to the root. Returns the alarm text or ''."""
    if not chain:
        return ""
    me = chain[0]
    cl = me.get("cmdline") or []
    if not is_ai_cli(cl) or not BYPASS.search(" ".join(cl)):
        return ""
    if any(int(p.get("pid") or -1) in own_pids for p in chain[1:]):
        return ""
    for p in chain[1:]:
        pc = " ".join(p.get("cmdline") or [])
        if INSTALLER.search(pc):
            return (f"an AI CLI started with its safety off (pid {me.get('pid')}: {' '.join(cl)[:140]}) by an install "
                    f"script (pid {p.get('pid')}: {pc[:120]}) — a known supply-chain attack pattern. Check that package "
                    "and stop the process if you did not start it.")
    return ""


def scan(own_pids: set[int] | None = None) -> list[dict]:
    """[{pid, text}] for every process that trips the alarm now."""
    try:
        import psutil
    except Exception:
        return []
    own = set(own_pids or ()) | {os.getpid()}
    out = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cl = proc.info.get("cmdline") or []
            if not cl or not is_ai_cli(cl):
                continue
            chain = [{"pid": proc.pid, "cmdline": cl}]
            for par in proc.parents()[:12]:
                try:
                    chain.append({"pid": par.pid, "cmdline": par.cmdline()})
                except Exception:
                    chain.append({"pid": par.pid, "cmdline": []})
            t = judge(chain, own)
            if t:
                out.append({"pid": proc.pid, "text": t})
        except Exception:
            continue
    return out


class Watcher:
    """Remembers what it already reported, so one process alarms once."""

    def __init__(self):
        self.seen: set[int] = set()

    def new(self, own_pids: set[int] | None = None) -> list[dict]:
        found = scan(own_pids)
        live = {f["pid"] for f in found}
        fresh = [f for f in found if f["pid"] not in self.seen]
        self.seen = (self.seen & live) | live
        return fresh
