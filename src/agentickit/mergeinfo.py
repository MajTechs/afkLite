"""v0.80.1 one rule for "did this merge land?".

`merge.completed` is written when a merge attempt is over — also when it failed (conflict, the checkout was on another
branch, the agent aborted). Its `result` says which: {commit, moved, error?}. Readers used to disagree: notifications
and alerts said "merged" for every one, the ledger and outcomes compared the result (a dict) with a word and so counted
every failure as a merge. Everyone asks here now.
"""
from __future__ import annotations

_BAD_WORDS = ("failed", "error", "abandoned", "refused", "aborted")


def merge_landed(data: dict | None) -> bool:
    """True when the event's merge really put a commit on the integration branch."""
    d = data or {}
    r = d.get("result")
    if isinstance(r, dict):
        if r.get("error") or r.get("failure"):
            return False
        if "moved" in r:
            return bool(r.get("moved"))
        return bool(r.get("commit"))
    if isinstance(r, str) and r.strip():
        return r.strip().lower() not in _BAD_WORDS
    if "commit" in d:            # merge.kit carries the commit at the top level (None when it failed)
        return bool(d.get("commit"))
    if d.get("error"):
        return False
    return True                  # an old event with no result: it was only written for a landed merge


def merge_error(data: dict | None) -> str:
    r = (data or {}).get("result")
    if isinstance(r, dict):
        return str(r.get("error") or r.get("text") or "").strip()
    return str((data or {}).get("error") or "").strip()
