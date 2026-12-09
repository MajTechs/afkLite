"""Needs-you inbox plugin (core, v0.85.0): the focus view's right column becomes one inbox — one count, three fixed
sections (merges to approve, decisions, notices folded), short choice chips with the full text under them, answers in
place, "later" instead of dismiss, and toasts kept clear of it. Dashboard only (ui/index.js, ui/index.css); it uses
the existing routes (/api/gates, /api/needs-human, the needs-you group answer when needs_triage is on)."""
from __future__ import annotations

FEATURE = "needs_inbox"


def register(app, ctx):   # no routes of its own
    return None
