"""v0.84.1 which build this is. The full kit says `full`; `afk strip --profile share` rewrites this file in the copy it
builds, so the shared build knows what it is (focus view only, no reactor, legacy pipeline hidden) and where its own
updates and issue tracker live. Nothing else in the kit is edited by a strip."""
from __future__ import annotations

NAME = "share"
UPDATE_SOURCE = "https://github.com/MajTechs/afkLite.git"
TRACKER = "https://github.com/MajTechs/afkLite"


def is_share() -> bool:
    return NAME == "share"


def js() -> str:
    """The page script that tells the dashboard which build it is (loaded first, before anything is drawn)."""
    return (f"window.AFK_EDITION={NAME!r};document.documentElement.dataset.edition={NAME!r};").replace("'", '"')
