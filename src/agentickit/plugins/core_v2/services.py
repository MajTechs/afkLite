"""Core v2 services (see flow.py)."""
from __future__ import annotations

FEATURE = "core_v2"


def _run(w, *a, **kw):
    from . import flow
    return flow.run(w, *a, **kw)


def _gate_row(w, ticket):
    from . import flow
    return flow.gate_row(w, ticket)


SERVICES = {"pipeline.core": _run, "spec.gate_row": _gate_row}

DEFAULTS = {"core": {"preset": "lite", "strong_model": "opus", "builder_model": "sonnet", "advisor": "on", "spec": "on", "spec_check": "on",
                     "effort": {"light": "low", "standard": "medium", "full": "high"}, "compile_effort": "high",
                     "check_effort": "medium", "fix_rounds": 1, "disputes": 2, "brief_cap": 6000, "diff_cap": 80000}}

SETTINGS = [
    ("pipeline.mode",
     dict(path="core.preset", tab="legacy", kind="select", default="lite", choices=["lite", "lean", "full"],
          label="Core mode set by hand: preset",
          hint="Only when pipeline.mode is `core` in config.yaml (the benchmark does this); standard = lite, strong = lean. "
               "full also compiles the ticket into a spec and frozen tests first; the switches below apply to full.")),
    ("core.preset",
     dict(path="core.strong_model", tab="models", kind="str", default="opus",
          label="Strong model",
          hint="standard: the builder's advisor and the security check. strong: the builder. opus (default) or fable "
               "(opt-in; bills to usage credits on some plans) or any model id. On a gateway, opus means the "
               "model set in the opus field below.")),
    ("core.strong_model",
     dict(path="core.builder_model", tab="models", kind="str", default="sonnet",
          label="standard: builder model", hint="The one session that builds the ticket in standard. sonnet "
               "(default) or any model id; on a gateway, sonnet means the model set in the sonnet field below.")),
    ("core.builder_model",
     dict(path="core.advisor", tab="legacy", kind="select", default="on", choices=["on", "off"],
          label="Core mode: strong model as the builder's advisor",
          hint="Claude Code's --advisor: the builder asks the strong model before choosing an approach, after the same "
               "failure twice and before finishing. Claude Code only; other tools build without it.")),
    ("core.advisor",
     dict(path="core.spec", tab="legacy", kind="select", default="on", choices=["on", "off"],
          label="Core mode: compile the ticket first",
          hint="Standard and full tickets: the strong model writes numbered spec items and acceptance tests, the kit checks "
               "the tests fail before the change and freezes them. Light tickets skip this.")),
    ("core.spec",
     dict(path="core.spec_check", tab="legacy", kind="select", default="on", choices=["on", "off"],
          label="Core mode: spec check",
          hint="After the kit's checks pass, one strong-model call checks the change item by item. A miss goes back to the "
               "builder once; still open → an amber `spec` row at the merge gate.")),
]
