# Backlog

## E1 — Caching
- E1-T1 | todo | P1 | Build the LRU cache described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: light
  - SPEC.md is the full specification; follow it exactly (recency rules, TTL boundary, onEvict reasons, errors)
  - LRU in src/lru.js behaves exactly as SPEC.md says
  - `node --test` passes with at least 10 meaningful tests using a fake clock
  - work committed to git
