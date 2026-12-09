# Backlog

## E1 — Docs tooling
- E1-T1 | todo | P1 | Build the table-of-contents module described in SPEC.md | deps: -
  module: app
  kind: feature
  tier: light
  - SPEC.md is the full specification; follow it exactly (heading rules, code fences, anchors, duplicates, indentation)
  - slugify and toc in src/toc.js behave exactly as SPEC.md says
  - `node --test` passes with at least 10 meaningful tests
  - work committed to git
