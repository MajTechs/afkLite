"""v0.38 craft rules: short, owned rules added to the stage briefs where they change the outcome.

The ideas come from experienced engineers' practice (credit: mattpocock/skills, MIT — "tdd", "diagnosing-bugs",
"to-tickets"); the wording here is the kit's own and fits unattended runs: nothing in them asks a person mid-run.
"""
from __future__ import annotations

import re

TESTS = ("\n## Test rules\n"
         "- Test behaviour through the public interface (the function, endpoint, command or page a caller uses), not "
         "private helpers or internal calls; a test should survive a refactor that keeps the behaviour.\n"
         "- Expected values come from an independent source — a worked example, the spec, a known-good literal — never "
         "recomputed the way the code computes them (that test can't fail).\n"
         "- One behaviour per test, named for it (\"rejects an expired token\"). Mock only what you don't own (network, "
         "clock, third-party APIs), never the module under test.\n"
         "- Write a test, see it fail for the right reason, then make it pass; don't write a batch of tests up front "
         "for code that doesn't exist yet.\n"
         "- Ask: would this test still pass if the feature were deleted? If yes, it isn't testing the feature.\n")

BUG_LOOP = ("\n## Bug: build the failing check first\n"
            "Before changing code, make ONE command that goes red on exactly this bug — a failing test at the nearest "
            "public seam, or a script / curl / CLI call with the reported input — run it and quote the failing output. "
            "Then fix it and run the same command green. Keep the test. If no such command can be built, stop with "
            "`FINAL: BLOCKED cannot reproduce: <what you tried>` instead of guessing at a fix.\n")

SLICES = ("\nWrite each task file as a thin vertical slice: it works end to end through every layer it touches and can "
          "merge on its own, with acceptance items a test can check. Name what it waits on (another slice's code or "
          "a decision) explicitly; never split an epic into horizontal layers (all models, then all APIs, then all UI). "
          "If a listed slice can't stand alone, say so in its task file under `risks`.\n")

_KIND = re.compile(r"^\s*kind\s*:\s*(\w+)", re.M | re.I)


def kind_of(ticket_text: str) -> str:
    m = _KIND.search(ticket_text or "")
    return m.group(1).lower() if m else ""


def coder_rules(ticket_text: str) -> str:
    return (BUG_LOOP if kind_of(ticket_text) == "bug" else "") + TESTS
