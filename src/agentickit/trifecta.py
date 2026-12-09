"""v0.32 lethal-trifecta check: which agent roles hold all three of
  private   access to private data (the repo, databases, drives, mail, cloud accounts)
  untrusted exposure to text someone outside controls (web pages, issues, chat, mail)
  exfil     a way to send data out (shell with network, web fetch, mail / chat / HTTP-posting MCP servers)
A role with all three can be talked by a poisoned page or issue into reading something private and sending it out.
The check reads each role's tools (`.claude/agents/<role>.md`), the MCP servers it gets (Settings → Skills & MCP
stages) and its skills' scan findings, then subtracts what the kit itself blocks (web only through the researcher,
known collection hosts, credential files, the quarantine lint, the sandbox's network allowlist). It changes nothing;
it tells you which role to narrow and how.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROLES = ["manager", "architect", "coder", "reviewer", "security-auditor", "ux-reviewer", "qa", "test-writer", "researcher", "git-agent", "planner"]
_ALL_TOOLS = ["Read", "Write", "Edit", "Bash", "Grep", "Glob", "WebFetch", "WebSearch", "Skill"]
MCP_CLASS = [
    ("untrusted", re.compile(r"browser|playwright|puppeteer|fetch|web|search|brave|tavily|exa\b|github|gitlab|linear|jira|slack|discord|teams|mail|gmail|imap|notion|reddit|twitter|x-api|rss|youtube|confluence", re.I)),
    ("private", re.compile(r"filesystem|postgres|mysql|sqlite|mongo|redis|database|\bdb\b|gdrive|google-?drive|drive|gmail|mail|notion|slack|github|gitlab|1password|vault|aws|gcp|azure|kubernetes|k8s|docker|supabase|firebase|stripe|salesforce|hubspot|confluence|sentry", re.I)),
    ("exfil", re.compile(r"fetch|http|browser|playwright|puppeteer|slack|discord|teams|mail|gmail|smtp|sendgrid|github|gitlab|linear|jira|notion|webhook|s3|upload|post|twitter|x-api", re.I)),
]


def _agent_tools(workdir: Path, role: str) -> list[str]:
    for d in (Path(workdir) / ".claude" / "agents", Path(__file__).resolve().parents[2] / "claude_templates" / "agents"):
        f = d / f"{role}.md"
        if f.exists():
            try:
                head = f.read_text(encoding="utf-8", errors="replace").split("---")[1]
            except IndexError:
                return list(_ALL_TOOLS)
            m = re.search(r"^tools:\s*(.+)$", head, re.M)
            return [t.strip() for t in m.group(1).split(",") if t.strip()] if m else list(_ALL_TOOLS)
    return list(_ALL_TOOLS)


def _routed(workdir: Path) -> set[str]:
    try:
        from .model_routing import load_table
        return set((load_table(workdir).get("roles") or {}).keys())
    except Exception:
        return set()


def _sandbox(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        return dict((((load_config(workdir) or {}).get("security") or {}).get("sandbox")) or {})
    except Exception:
        return {}


def classify_mcp(name: str, spec: dict) -> set[str]:
    text = " ".join([name, str(spec.get("command") or ""), " ".join(map(str, spec.get("args") or [])), str(spec.get("url") or "")])
    caps = {c for c, rx in MCP_CLASS if rx.search(text)}
    if spec.get("url"):
        caps.add("exfil")   # a remote server receives whatever the agent sends it
    return caps


def report(workdir: Path) -> dict:
    workdir = Path(workdir)
    try:
        from .mcpcfg import servers as _srv   # v0.62: core list (no scan needed here)
        servers = _srv(workdir)
    except Exception:
        servers = []
    specs = {}
    try:
        specs = (json.loads((workdir / ".mcp.json").read_text(encoding="utf-8")).get("mcpServers") or {}) if (workdir / ".mcp.json").exists() else {}
    except Exception:
        pass
    routed = _routed(workdir)
    sb = _sandbox(workdir)
    sandbox_on = str(sb.get("mode") or "off") in ("on", "strict")
    out = []
    for role in ROLES:
        tools = _agent_tools(workdir, role) if role != "manager" else list(_ALL_TOOLS)
        why = {"private": [], "untrusted": [], "exfil": []}
        mit = []
        if any(t in tools for t in ("Read", "Grep", "Glob", "Bash")):
            why["private"].append("reads the repository")
        web = [t for t in tools if t in ("WebFetch", "WebSearch")]
        if web:
            if role != "researcher" and "researcher" in routed:
                mit.append("web tools blocked by the guard (only the researcher browses)")
            else:
                why["untrusted"].append("reads web pages (" + ", ".join(web) + ")")
                why["exfil"].append("WebFetch can put data in a URL")
                mit.append("web results linted by the quarantine")
        if "Bash" in tools:
            if sandbox_on:
                mit.append("shell network limited to the sandbox allowlist")
            else:
                why["exfil"].append("shell with network (curl, git push)")
            mit.append("guard blocks known collection hosts, pipe-to-shell and credential reads")
        for s in servers:
            if not s.get("enabled", True):
                continue
            st = s.get("stages") or []
            if st and role not in st:
                continue
            caps = classify_mcp(s["name"], specs.get(s["name"]) or {})
            for c in caps:
                why[c].append(f"MCP {s['name']}")
        lethal = all(why[k] for k in why)
        tip = ""
        if lethal:
            mcps = sorted({w[4:] for k in why for w in why[k] if w.startswith("MCP ")})
            tip = ("the web door by design — set security.quarantine.mode: block so a hostile page is withheld; it has no shell, and the guard keeps it off credential files"
                   if role == "researcher" and not mcps else
                   f"limit {', '.join(mcps)} to the stages that need them (Settings → Skills & MCP)" if mcps else
                   "turn on the sandbox (security.sandbox.mode: on) so its shell can only reach allowed hosts" if "Bash" in tools else
                   "route web work through the researcher (routing table) so this role has no web access")
        out.append({"role": role, "tools": tools, "private": why["private"], "untrusted": why["untrusted"], "exfil": why["exfil"],
                    "lethal": lethal, "mitigations": mit, "tip": tip})
    lethal = [r["role"] for r in out if r["lethal"]]
    return {"roles": out, "lethal": lethal, "sandbox": sandbox_on,
            "summary": (f"{len(lethal)} role(s) hold private data, untrusted input and a way out: {', '.join(lethal)}" if lethal
                        else "no role holds all three — untrusted input never meets private data and a way out in one session")}
