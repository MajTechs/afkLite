# Backlog

## E1 — Rate limiting
- E1-T1 | todo | P1 | Build the rate limiters described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: standard
  - SPEC.md is the full specification; follow it exactly (refill maths, errors, window boundary)
  - createTokenBucket and createSlidingWindow in src/limiter.js behave exactly as SPEC.md says
  - `node --test` passes with at least 10 meaningful tests using a fake clock
  - work committed to git
