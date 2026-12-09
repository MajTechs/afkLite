"""v0.79 Unity projects: the editor for a worktree, the Accelerator cache server, and which open editor a run's MCP
should talk to.

- `unity.cache_server` ("" = off, e.g. "127.0.0.1:10080"): the kit adds Unity's Accelerator flags to the editors it
  opens and tells agents to add them to their batchmode runs (Unity's command-line reference, Accelerator section).
- `unity.editor` (optional): the Unity executable; otherwise the Hub's install folder for the project's version.
- Unity MCP (CoplayDev unity-mcp and forks) routes to one of several open editors by `Name@hash`; each run's brief
  says to pick the editor whose project path is its own worktree, and to use batchmode when none is open there.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path


def is_unity(workdir: Path) -> bool:
    return (Path(workdir) / "ProjectSettings" / "ProjectVersion.txt").exists()


def version(workdir: Path) -> str:
    try:
        t = (Path(workdir) / "ProjectSettings" / "ProjectVersion.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r"m_EditorVersion:\s*(\S+)", t)
    return m.group(1) if m else ""


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        u = (load_config(Path(workdir)) or {}).get("unity") or {}
    except Exception:
        u = {}
    return {"cache_server": str(u.get("cache_server") or "").strip(), "editor": str(u.get("editor") or "").strip()}


def _hub_roots() -> list[Path]:
    roots = []
    if sys.platform.startswith("win"):
        roots += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Unity" / "Hub" / "Editor"]
        try:   # the Hub's "install location" setting
            sp = Path(os.environ.get("APPDATA", "")) / "UnityHub" / "secondaryInstallPath.json"
            v = sp.read_text(encoding="utf-8").strip().strip('"')
            if v:
                roots.insert(0, Path(v))
        except OSError:
            pass
    elif sys.platform == "darwin":
        roots += [Path("/Applications/Unity/Hub/Editor")]
    else:
        roots += [Path.home() / "Unity" / "Hub" / "Editor"]
    return roots


def _exe_in(ver_dir: Path) -> Path:
    if sys.platform.startswith("win"):
        return ver_dir / "Editor" / "Unity.exe"
    if sys.platform == "darwin":
        return ver_dir / "Unity.app" / "Contents" / "MacOS" / "Unity"
    return ver_dir / "Editor" / "Unity"


def editor_path(workdir: Path) -> str:
    """The Unity executable for this project's version ('' when not found)."""
    s = settings(workdir)
    if s["editor"] and Path(s["editor"]).exists():
        return s["editor"]
    v = version(workdir)
    for r in _hub_roots():
        if v and _exe_in(r / v).exists():
            return str(_exe_in(r / v))
    return ""


def cache_flags(workdir: Path) -> list[str]:
    cs = settings(workdir)["cache_server"]
    if not cs:
        return []
    prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(workdir).resolve().name)[:40] or "project"
    return ["-EnableCacheServer", "-cacheServerEndpoint", cs, "-cacheServerNamespacePrefix", prefix,
            "-cacheServerEnableDownload", "true", "-cacheServerEnableUpload", "true"]


def editor_open(folder: Path) -> bool:
    """An editor has this folder open (Unity keeps Temp/UnityLockfile while it runs; on Windows the file is locked)."""
    lf = Path(folder) / "Temp" / "UnityLockfile"
    if not lf.exists():
        return False
    if sys.platform.startswith("win"):
        try:
            with open(lf, "a"):
                return False   # we could open it: nobody holds it (left over from a crash)
        except OSError:
            return True
    return True


def open_editor(workdir: Path, folder: Path, popen=subprocess.Popen) -> dict:
    exe = editor_path(workdir)
    if not exe:
        raise RuntimeError(f"Unity {version(workdir) or '(version unknown)'} not found in the Hub's install folder — "
                           "install it with Unity Hub, or set unity.editor (Settings → Advanced) to Unity's executable")
    if editor_open(folder):
        return {"ok": True, "already": True, "editor": exe}
    popen([exe, "-projectPath", str(folder)] + cache_flags(workdir))
    return {"ok": True, "already": False, "editor": exe}


def brief(workdir: Path, cwd: Path) -> str:
    """The run's Unity rules: which open editor to use through the MCP, batchmode flags. '' for non-Unity projects."""
    if not is_unity(workdir):
        return ""
    cwd = Path(cwd)
    flags = " ".join(cache_flags(workdir))
    own = editor_open(cwd)
    L = ["## Unity (from the kit)",
         f"This run's project folder is `{cwd}`. Several Unity editors may be open (the main folder, other worktrees)."]
    if own:
        L += ["An editor is open on this folder. Before any Unity MCP tool: read the unity_instances resource, take the instance "
              f"whose project path is `{cwd}`, and call set_active_instance with it. Never use an instance whose path is another "
              "folder — it would change a different checkout.",
              "Unity can't open a project in batchmode while its editor has it open: run this folder's tests through the MCP "
              "(its test tool) while the editor is open."]
    else:
        L += ["No editor is open on this folder, so do NOT use Unity MCP tools in this run (they'd act on another folder). "
              f"Use batchmode: `Unity -batchmode -projectPath \"{cwd}\" -runTests -testPlatform EditMode -testResults <file>`"
              + (f" plus `{flags}`" if flags else "") + "."]
    if flags:
        L.append(f"Every batchmode run adds the Accelerator flags: `{flags} -cacheServerWaitForUploadCompletion`.")
    return "\n".join(L)


def tool_has_mcp(tool: str, cwd: Path) -> bool:
    """v0.80.27 does this agent tool have a Unity MCP configured? Claude Code gets the kit's MCP config; Cursor reads
    `.cursor/mcp.json` (project or user); Codex its `config.toml` `[mcp_servers.*]`. A name with "unity" in it counts."""
    import json as _j
    import os as _o
    import re as _r
    if tool in ("", "claude"):
        return True
    try:
        if tool == "cursor":
            for f in (Path(cwd) / ".cursor" / "mcp.json", Path.home() / ".cursor" / "mcp.json"):
                if f.exists():
                    d = _j.loads(f.read_text(encoding="utf-8")) or {}
                    if any("unity" in str(k).lower() for k in (d.get("mcpServers") or {})):
                        return True
            return False
        if tool == "codex":   # v0.80.27 a Codex stage gets the project's .mcp.json servers from the kit (-c)
            for f in (Path(cwd) / ".mcp.json",):
                if f.exists() and any("unity" in str(k).lower() for k in ((_j.loads(f.read_text(encoding="utf-8")) or {}).get("mcpServers") or {})):
                    return True
            home = Path(_o.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
            for f in (home / "config.toml", Path(cwd) / ".codex" / "config.toml"):
                if f.exists() and _r.search(r"^\s*\[mcp_servers\.[^\]]*unity[^\]]*\]", f.read_text(encoding="utf-8"), _r.I | _r.M):
                    return True
            return False
    except Exception:
        return False
    return False


def tool_note(tool: str, cwd: Path) -> str:
    """The line a stage on another tool gets when the Unity brief speaks of the MCP but that tool has none."""
    if tool_has_mcp(tool, cwd):
        return ""
    if editor_open(Path(cwd)):
        return ("## Unity on this tool\nYou have no Unity MCP here, and an editor has this folder open, so batchmode can't run "
                "either. Don't try Unity tools or batchmode: make the change, and say in your report that the Unity tests still "
                "need a run — the kit's checks run them.")
    return ("## Unity on this tool\nYou have no Unity MCP here: ignore any Unity MCP instructions above and use batchmode for "
            "Unity work and tests.")
