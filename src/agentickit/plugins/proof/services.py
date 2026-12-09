"""Proof services (see proof.py)."""
from __future__ import annotations

FEATURE = "proof"


def _p():
    from ... import proof as _proof
    return _proof


def _settings(w):
    return _p().settings(w)


def _brief(w):
    s = _p().settings(w)
    return (_p().contract_brief() if s["contract"] == "on" else "") + (_p().mutation_brief() if s["mutation"] == "on" else "")


def _contract(w, cwd, base, head, ticket, entries):
    return _p().contract_check(w, cwd, base, head, ticket, entries) if _p().settings(w)["contract"] == "on" else None


def _mutation(w, cwd, base, head, ticket, entries, only=None):
    return _p().mutation_check(w, cwd, base, head, ticket, entries, only) if _p().settings(w)["mutation"] == "on" else None


def _rework(w, contract, mutation):
    return _p().rework_text(contract, mutation)


def _ledger(w, contract, mutation, after_rework=False):
    return _p().ledger_line(contract, mutation, after_rework)


def _gate_row(w, ticket):
    return _p().gate_row(w, ticket)


def _note_findings(w, ticket, text):
    return _p().note_findings(w, ticket, text)


def _verify_brief(w):
    return _p().verify_brief(w)


SERVICES = {"proof.settings": _settings, "proof.brief": _brief, "proof.contract": _contract, "proof.mutation": _mutation,
            "proof.rework": _rework, "proof.ledger": _ledger, "proof.gate_row": _gate_row,
            "proof.note_findings": _note_findings, "proof.verify_brief": _verify_brief}

DEFAULTS = {"proof": {"contract": "on", "mutation": "on", "mutants": 6, "minutes": 10, "checks": [], "narrow": "on",
                      "rule_after": 3}}

SETTINGS = [
    ("checks.evidence",
     dict(path="proof.contract", tab="checks", kind="select", default="on", choices=["on", "off"],
          label="Contract: acceptance tests first, red before the change",
          hint="The coder commits the tests for the acceptance items first (`contract:`); the kit runs your test checks at "
               "that commit and expects them to fail — tests that already pass don't prove the ticket. No model call: one "
               "extra test run on a throwaway copy.")),
    ("proof.contract",
     dict(path="proof.mutation", tab="checks", kind="select", default="on", choices=["on", "off"],
          label="Mutation check: do the tests catch a bug in the new code?",
          hint="The kit flips operators in the lines the ticket added (== / !=, < / >=, && / ||, true / false …) and runs "
               "your test checks; a flip the tests don't catch goes back to the coder once, then shows as an amber "
               "`proof` row at the merge gate. No model call; one test run per change.")),
    ("proof.mutation",
     dict(path="proof.mutants", tab="checks", kind="int", default=6, min=0, max=30,
          label="Mutation check: changes tried per ticket", hint="Spread over the files and lines the ticket added.")),
    ("proof.mutants",
     dict(path="proof.minutes", tab="checks", kind="float", default=10, min=1,
          label="Mutation check: time budget (minutes)", hint="Changes not tried in time are reported, not counted.")),
    ("proof.minutes",
     dict(path="proof.checks", tab="checks", kind="list", default=[],
          label="Checks that are 'the tests'",
          hint="Names of pre-merge checks the contract and mutation runs use. Empty: the checks that look like tests "
               "(test, pytest, jest, ctest …), else all of them.")),
    ("proof.checks",
     dict(path="proof.narrow", tab="checks", kind="select", default="on", choices=["on", "off"],
          label="Proof runs only the changed packages' tests",
          hint="Go: `go test ./...` in the contract and mutation runs becomes `go test` on the packages the ticket "
               "touched — the same proof in a fraction of the time. Off: the whole suite every run.")),
    ("proof.narrow",
     dict(path="proof.rule_after", tab="checks", kind="int", default=3, min=2, max=20,
          label="Review finding → check: tickets before the kit asks",
          hint="The reviewer tags each finding with the rule it breaks. When one rule shows up on this many tickets, "
               "the kit asks you (once) to turn it into a lint rule or a pre-merge check. Nothing is added for you.")),
]
