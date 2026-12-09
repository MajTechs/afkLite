# Backlog

## E1 — CSV
- E1-T1 | todo | P1 | Build the CSV parser described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: light
  - SPEC.md is the full specification; follow it exactly (errors, quoting, line endings, header mode)
  - parse() and stringify() in src/csv.js behave exactly as SPEC.md says
  - `node --test` passes with at least 10 meaningful tests
  - work committed to git
