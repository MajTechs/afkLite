"""v0.61 plugins: each non-core feature lives in `plugins/<id>/` and registers itself when its switch is on.

A plugin package exposes:
  FEATURE   the feature id from features.py (its switch and tier)
  register(app, ctx)   add its routes (ctx holds what the daemon shares: workdir, log, fleet, native, orch, me())
  loops(ctx)           optional: async loop coroutines to run for the daemon's lifetime (started only when on)
  PANEL                optional: an HTML file next to the package the dashboard shell injects (its CSS, markup, JS)
  NAV                  optional: [{"id", "label", "href"}] top-nav entries
  ui/<page>.js|css     optional: loaded by that dashboard page (index, brain, reactor) through static/ext.js;
                       ui/all.js|css on every page. They hook into the page with AFK.on(...) (see static/ext.js)

`load(app, ctx)` imports every plugin whose feature is on and calls register; an OFF plugin is never imported, so
its code, routes and loops are simply absent. `afk strip` removes plugin folders outside the kept tiers.
"""
from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class Ctx:
    workdir: Path
    log: Any
    fleet: Any = None
    native: Any = None
    orch: Any = None
    needs_human: Any = None
    me: Callable = lambda request: None      # the signed-in person for a request ('' / None when nobody)
    port: int = 7777
    extra: dict = field(default_factory=dict)


def discover() -> list[str]:
    return sorted(m.name for m in pkgutil.iter_modules(__path__) if m.ispkg)


def load(app, ctx: Ctx) -> dict:
    """Register every ON plugin. Returns {id: {"on": bool, "loops": [...], "panel": path|None, "nav": [...]}}."""
    from .. import features as F
    out = {}
    for name in discover():
        try:
            mod = importlib.import_module(f"{__name__}.{name}")
        except Exception as e:
            print(f"[plugins] {name} failed to import: {e}")
            continue
        fid = getattr(mod, "FEATURE", name)
        if not F.on(ctx.workdir, fid):
            out[fid] = {"on": False, "loops": [], "panel": None, "nav": []}
            continue
        try:
            mod.register(app, ctx)
        except Exception as e:
            print(f"[plugins] {name} failed to register: {e}")
            continue
        loops = list(mod.loops(ctx)) if hasattr(mod, "loops") else []
        panel = Path(mod.__file__).parent / getattr(mod, "PANEL", "panel.html")
        out[fid] = {"on": True, "loops": loops, "panel": panel if panel.is_file() else None, "nav": list(getattr(mod, "NAV", []))}
    return out


def panels(state: dict) -> dict[str, str]:
    """{feature id: panel html} for the ON plugins that have one."""
    res = {}
    for fid, st in state.items():
        if st.get("on") and st.get("panel"):
            try:
                res[fid] = Path(st["panel"]).read_text(encoding="utf-8")
            except OSError:
                pass
    return res


PAGES = ("index", "brain", "reactor")


def _ui_dir(fid: str) -> Path:
    return Path(__file__).parent / fid / "ui"


def ui_assets(state: dict, page: str) -> dict:
    """{"css": [url], "js": [url]} for the ON plugins on this page, all.* first, in plugin order."""
    out = {"css": [], "js": []}
    if page not in PAGES:
        return out
    for fid, st in sorted(state.items()):
        if not st.get("on"):
            continue
        d = _ui_dir(fid)
        for base in ("all", page):
            for ext_, key in ((".css", "css"), (".js", "js")):
                f = d / (base + ext_)
                if f.is_file():
                    out[key].append(f"/plugin-ui/{fid}/{f.name}?m={int(f.stat().st_mtime)}")
    return out


def ui_file(state: dict, fid: str, name: str) -> Path | None:
    if not (state.get(fid) or {}).get("on") or "/" in name or "\\" in name or name.startswith("."):
        return None
    p = _ui_dir(fid) / name
    return p if p.suffix in (".js", ".css") and p.is_file() else None
