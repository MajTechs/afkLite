"""v0.62 extension points: how core reaches a feature without importing it.

Core never imports a switchable feature's module. It asks for a named service instead:

    ext.call("tokens.add", w, "brief:manager:ticket", n)          # no-op (returns default) when absent or off
    for name, text in ext.brief(w, ticket_id): ...                # sections ON plugins add to a ticket's brief
    ext.on_answer(w, card_id, answer, me)                         # plugins react to a needs-you answer

Each plugin may ship `plugins/<id>/services.py` with:
  FEATURE   its feature id (defaults to the folder name)
  SERVICES  {"name": fn(w, *args, **kw)}
  BRIEF     [fn(w, ticket_id) -> (section name, text)]
  ANSWER    [fn(w, card_id, answer, me) -> dict | None]   extra keys merged into the answer reply
  CLI       [fn(group)]  adds click commands to the `afk` group
  SETTINGS  [(core field path it follows, field dict)]  its Settings fields (settings_schema merges them)
  TABS      [(tab id it follows, (id, label, blurb))]   its own Settings tabs (same id as a core tab: replaces it)
  MCP       [fn() -> {name: (fn, description, schema, flags)}]   tools for the kit's MCP server
  DEFAULTS  {section: {...}}   its config.yaml defaults (deep-merged into config_file.DEFAULTS)

services.py is imported lazily on first use (daemon, CLI or tests alike) and its feature switch is checked per call
for the project asked about, so turning a feature off takes effect at once and a stripped build (no plugin folder)
just gets the defaults. Service names are neutral words, so a stripped tree carries no trace of the feature.
"""
from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path
from typing import Any

_REG: dict | None = None


def _load() -> dict:
    global _REG
    if _REG is not None:
        return _REG
    reg = {"svc": {}, "brief": [], "answer": [], "cli": [], "settings": [], "tabs": [], "mcp": [], "defaults": []}
    from . import plugins as P
    for m in sorted(pkgutil.iter_modules(P.__path__), key=lambda x: x.name):
        if not m.ispkg:
            continue
        modname = f"{P.__name__}.{m.name}.services"
        try:
            mod = importlib.import_module(modname)
        except ModuleNotFoundError as e:
            if e.name == modname:
                continue
            print(f"[ext] {m.name} services failed to import: {e}")
            continue
        except Exception as e:
            print(f"[ext] {m.name} services failed to import: {e}")
            continue
        fid = getattr(mod, "FEATURE", m.name)
        for k, fn in (getattr(mod, "SERVICES", {}) or {}).items():
            reg["svc"][k] = (fid, fn)
        if isinstance(getattr(mod, "DEFAULTS", None), dict):
            reg["defaults"].append((fid, mod.DEFAULTS))
        for key, attr in (("brief", "BRIEF"), ("answer", "ANSWER"), ("cli", "CLI"), ("settings", "SETTINGS"), ("tabs", "TABS"), ("mcp", "MCP")):
            reg[key] += [(fid, fn) for fn in (getattr(mod, attr, ()) or ())]
    _REG = reg
    return reg


def reset() -> None:
    """Forget what was loaded (tests)."""
    global _REG
    _REG = None


def _on(w, fid: str) -> bool:
    from . import features as F
    return F.on(Path(w) if w is not None else None, fid)


def has(name: str, w=None) -> bool:
    e = _load()["svc"].get(name)
    return bool(e) and _on(w, e[0])


def call(name: str, w, *a, default: Any = None, **kw) -> Any:
    """Run service `name` for project `w`; `default` when no ON plugin provides it. Errors propagate."""
    e = _load()["svc"].get(name)
    if not e or not _on(w, e[0]):
        return default
    return e[1](w, *a, **kw)


def brief(w, ticket_id: str) -> list[tuple[str, str]]:
    """[(section name, text)] from ON plugins, in plugin order; a failing plugin is skipped with a log line."""
    out = []
    for fid, fn in sorted(_load()["brief"], key=lambda x: getattr(x[1], "order", 50)):   # fixed order: stable prompt prefix
        if not _on(w, fid):
            continue
        try:
            r = fn(w, ticket_id)
        except Exception as ex:
            print(f"[ext] {fid} brief section skipped for {ticket_id}: {ex}")
            continue
        if r and r[1]:
            out.append((r[0], r[1]))
    return out


def on_answer(w, card_id: str, answer: str, me: str = "") -> dict:
    out: dict = {}
    for fid, fn in _load()["answer"]:
        if not _on(w, fid):
            continue
        try:
            r = fn(w, card_id, answer, me)
        except Exception as ex:
            print(f"[ext] {fid} answer hook failed for {card_id}: {ex}")
            continue
        if r:
            out.update(r)
    return out


def settings_fields() -> list[tuple[str, dict]]:
    """(core field path it follows, field) from every plugin present — Settings hides an OFF feature's fields."""
    return [x for _fid, x in _load()["settings"]]


def settings_tabs() -> list[tuple[str, tuple]]:
    return [x for _fid, x in _load()["tabs"]]


def settings_tabs_owned() -> list[tuple[str, str, tuple]]:
    """(feature id, tab id it follows, tab) — Settings drops (or restores the core version of) an OFF feature's tab."""
    return [(fid, x[0], x[1]) for fid, x in _load()["tabs"]]


def defaults() -> list[dict]:
    """config.yaml defaults from every plugin present (config_file deep-merges them into DEFAULTS)."""
    return [d for _fid, d in _load()["defaults"]]


def mcp_tools() -> dict:
    """MCP tools plugins bring: {name: (fn, description, schema, flags)}, as in mcp_server.TOOLS."""
    out = {}
    for fid, fn in _load()["mcp"]:
        try:
            out.update(fn())
        except Exception as ex:
            print(f"[ext] {fid} mcp tools failed: {ex}")
    return out


def cli(group) -> None:
    """Add every plugin's CLI commands (whatever its switch: the command itself says when its feature is off)."""
    for fid, fn in _load()["cli"]:
        try:
            fn(group)
        except Exception as ex:
            print(f"[ext] {fid} cli failed: {ex}")


def require(w, fid: str) -> None:
    """For plugin CLI commands: stop with a clear message when the feature is off for this project."""
    if not _on(w, fid):
        import click
        raise click.ClickException(f"this feature is off for this project (features: {fid}: false in .agentickit/config.yaml)")
