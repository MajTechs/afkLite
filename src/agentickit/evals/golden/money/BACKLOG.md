# Backlog

## E1 — Billing
- E1-T1 | todo | P1 | Build the money module described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: light
  - SPEC.md is the full specification; follow it exactly (parsing grammar, rounding of allocations, errors)
  - parse, format, add and allocate in src/money.js behave exactly as SPEC.md says
  - `node --test` passes with at least 10 meaningful tests
  - work committed to git
