"""v0.80.22: files the kit writes per run that nobody reads after a while — old check logs (> 14 days) and the tool
brief files (> 3 days). The daemon's hourly retention pass calls `old_files`; the files of live runs stay."""
from __future__ import annotations

import time
from pathlib import Path


def _log_dir(w: Path) -> str:
    try:
        from .config_file import load_config
        return str(((load_config(Path(w)) or {}).get("checks") or {}).get("log_dir") or ".agentickit/checks")
    except Exception:
        return ".agentickit/checks"


def old_files(w, live: set | None = None, now: float | None = None) -> int:
    """Delete the old ones; returns how many. `live` = task / ticket ids whose files are kept whatever their age."""
    now = time.time() if now is None else now
    live = {str(x) for x in (live or set()) if x}
    n = 0
    for d, days in ((Path(w) / _log_dir(w), 14), (Path(w) / ".agentickit" / "briefs", 3)):
        if not d.is_dir():
            continue
        try:
            d.resolve().relative_to(Path(w).resolve())     # never outside the project, whatever log_dir says
        except ValueError:
            continue
        cut = now - days * 86400
        for f in d.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < cut and not any(f.name.startswith(t) for t in live):
                    f.unlink()
                    n += 1
            except OSError:
                continue
    return n
