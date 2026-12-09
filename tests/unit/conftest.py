"""Test-wide setup: the kit's per-user shared folder (AGENTICKIT_COORD_DIR) points at a throwaway directory, so a
test daemon never writes into your real user folder or sees your other projects."""
import os
import tempfile

os.environ.setdefault("AGENTICKIT_COORD_DIR", tempfile.mkdtemp(prefix="afk-shared-"))
# v0.80.22: test daemons never write into (or read) the real heartbeat registry of the dashboards on this PC
os.environ.setdefault("AGENTICKIT_REGISTRY", os.path.join(tempfile.mkdtemp(prefix="afk-reg-"), "daemons.json"))
# v0.80.24: nor the real plan usage (the PC's ~/.agentickit/plan_cache.json and Claude Code's sign-in) — with the user's
# plan near its limit, test daemons paused their queue and tests failed for reasons outside the code
os.environ.setdefault("AGENTICKIT_HOME", tempfile.mkdtemp(prefix="afk-home-"))
os.environ.setdefault("CLAUDE_CONFIG_DIR", tempfile.mkdtemp(prefix="afk-claude-"))

import pytest


@pytest.fixture(autouse=True)
def _pipeline_mode_kit_for_older_tests(request, monkeypatch):
    """v0.80.75 lean is the default pipeline. Tests written before it describe the kit pipeline (architect, reviews,
    QA) and the gates that read its PASS lines, so they keep `pipeline.mode: kit` as their default (and lean without its review session); a test that sets the
    mode in its own config.yaml still gets that mode. v0.80.75+ tests see the real default."""
    name = getattr(request.module, "__name__", "")
    if name.rsplit(".", 1)[-1] >= "test_v08075":
        return
    from agentickit import pipeline as _pl
    monkeypatch.setitem(_pl.DEFAULTS, "mode", "kit")
    monkeypatch.setitem(_pl.DEFAULTS, "lean_review", False)   # and lean as it was (one coder session, checks decide)
