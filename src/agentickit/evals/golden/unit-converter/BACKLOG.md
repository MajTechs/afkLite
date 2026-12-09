# Backlog

## E1 — Unit converter page
- E1-T1 | todo | P1 | Build the unit converter page described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: standard
  - SPEC.md is the full specification; follow it exactly (ids, unit codes, rounding, errors)
  - all 8 behaviour rules in SPEC.md hold in a browser
  - convert() in convert.js follows the same rules (invalid input -> RangeError; returns the unrounded number)
  - `node --test` passes with at least 8 meaningful tests
  - work committed to git
