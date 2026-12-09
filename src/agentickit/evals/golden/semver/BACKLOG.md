# Backlog

## E1 — Versions
- E1-T1 | todo | P1 | Build the semver module described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: standard
  - SPEC.md is the full specification; follow it exactly (precedence, caret / tilde rules, prerelease rule, errors)
  - parse, compare, satisfies and maxSatisfying in src/semver.js behave exactly as SPEC.md says
  - `node --test` passes with at least 12 meaningful tests
  - work committed to git
