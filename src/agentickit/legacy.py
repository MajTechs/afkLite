"""Names this kit used before it became AgenticKit (v0.26). Only `afk migrate` and the compatibility
shims read them; nothing new is ever written under these names."""
from __future__ import annotations

import os

_OLD = "agent" + "flow"
OLD_DIR = "." + _OLD                 # project state folder
OLD_HOME = "." + _OLD                # ~/.<old>
OLD_ENV = _OLD.upper() + "_"         # env var prefix
OLD_HOOK = _OLD + "_"                # .claude/hooks/<old>_*.py
OLD_BRANCH = _OLD + "/"              # ticket / module branch prefix
OLD_TRAILER = _OLD + "-Run"          # commit trailer
OLD_SOURCE = _OLD                    # skills.lock source id
OLD_SIDECAR = "." + _OLD + "-new"

# the first v0.26 builds called the command and hook prefix differently
PREV_CMD = "ak" + "it"
PREV_HOOK = PREV_CMD + "_"
PREV_BRANCH = PREV_CMD + "/"

NEW_DIR = ".agentickit"
NEW_ENV = "AGENTICKIT_"
NEW_HOOK = "afk_"
NEW_BRANCH = "afk/"


def env_compat(environ=None) -> None:
    """Copy old-prefix env vars to the new prefix when the new one isn't set (shells, CI, scripts)."""
    e = os.environ if environ is None else environ
    for k in [k for k in e if k.startswith(OLD_ENV)]:
        e.setdefault(NEW_ENV + k[len(OLD_ENV):], e[k])


def prev_present(workdir) -> bool:
    """A project set up by an early v0.26 build (old command / hook names)."""
    from pathlib import Path
    h = Path(workdir) / ".claude" / "hooks"
    return h.is_dir() and any(h.glob(PREV_HOOK + "*.py"))


def half_migrated(workdir) -> bool:
    """The state folder was moved but a migrate stopped before the hooks were replaced."""
    from pathlib import Path
    w = Path(workdir)
    h = w / ".claude" / "hooks"
    return (w / NEW_DIR).is_dir() and not (w / OLD_DIR).exists() and h.is_dir() and any(h.glob(OLD_HOOK + "*.py"))


def needs_migration(workdir) -> bool:
    from pathlib import Path
    w = Path(workdir)
    return ((w / OLD_DIR).is_dir() and not (w / NEW_DIR).exists()) or prev_present(w) or half_migrated(w)
