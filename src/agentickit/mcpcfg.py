"""v0.62 MCP config per stage (core): which of the project's `.mcp.json` servers each stage session gets, plus the
kit's read-only brain tools. Core: every build runs MCP; adding and scanning servers is a plugin's job.

`mcp.servers.<name>: {enabled, stages}` decides which stage sessions get each one (`mcp_config_for` writes a
filtered config per role). Adding servers (staging, scanning, review) is the extensions feature.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def _cfg(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        return load_config(workdir) or {}
    except Exception:
        return {}


def _specs(workdir: Path) -> dict:
    mp = Path(workdir) / ".mcp.json"
    try:
        return (json.loads(mp.read_text(encoding="utf-8")).get("mcpServers") or {}) if mp.exists() else {}
    except Exception:
        return {}


def servers(workdir: Path) -> list[dict]:
    conf = ((_cfg(workdir).get("mcp") or {}).get("servers") or {})
    out = []
    for name in _specs(workdir):
        c = conf.get(name) or {}
        out.append({"name": name, "enabled": bool(c.get("enabled", True)), "stages": list(c.get("stages") or [])})
    return out


def set_mcp(workdir: Path, name: str, enabled: bool | None = None, stages: list | None = None) -> dict:
    from .config_file import set_values
    conf = dict(((_cfg(workdir).get("mcp") or {}).get("servers") or {}))
    c = dict(conf.get(name) or {})
    if enabled is not None:
        c["enabled"] = bool(enabled)
    if stages is not None:
        c["stages"] = [str(s) for s in stages]
    conf[name] = c
    set_values(workdir, {"mcp.servers": conf})
    return c


BRAIN_SERVER = "agentickit-brain"


def _brain_server(workdir: Path, role: str) -> dict:
    try:
        from .brainindex import settings as _bs
        from .brainmcp import server_spec
        s = _bs(workdir)
        if s["tools"] and (role or "manager") in (s["tools_roles"] or []):
            return {BRAIN_SERVER: server_spec(workdir)}
    except Exception:
        pass
    return {}


def brain_allowed(workdir: Path, role: str) -> list[str]:
    """`--allowedTools` for the brain server's read-only tools (none when it isn't loaded for this stage)."""
    return ["--allowedTools", f"mcp__{BRAIN_SERVER}"] if _brain_server(workdir, role) else []


def mcp_config_for(workdir: Path, role: str, cwd: Path | None = None) -> Path | None:
    """The MCP config a session of `role` gets: the project's servers that are enabled and assigned to it
    (no stages listed = every stage). None when there is nothing to load."""
    src = None
    for d in ([Path(cwd)] if cwd else []) + [Path(workdir)]:
        if (d / ".mcp.json").exists():
            src = d / ".mcp.json"
            break
    brain = _brain_server(workdir, role)   # v0.40: the kit's read-only brain tools for this stage
    if src is None:
        if not brain:
            return None
        out = Path(workdir) / ".agentickit" / "mcp" / f"{re.sub(r'[^A-Za-z0-9_-]', '_', role or 'manager')}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"mcpServers": brain}, indent=1), encoding="utf-8")
        return out
    try:
        servers = json.loads(src.read_text(encoding="utf-8")).get("mcpServers") or {}
    except Exception:
        return src                       # unreadable: hand Claude Code the file as before
    conf = ((_cfg(workdir).get("mcp") or {}).get("servers") or {})
    keep = {}
    for name, spec in servers.items():
        c = conf.get(name) or {}
        if not c.get("enabled", True):
            continue
        st = c.get("stages") or []
        if st and role not in st:
            continue
        keep[name] = spec
    keep.update(brain)
    if not keep:
        return None
    if len(keep) == len(servers) and not brain:
        return src
    out = Path(workdir) / ".agentickit" / "mcp" / f"{re.sub(r'[^A-Za-z0-9_-]', '_', role or 'manager')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"mcpServers": keep}, indent=1), encoding="utf-8")
    return out
