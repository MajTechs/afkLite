---
name: adr-writing
description: Write or amend an Architecture Decision Record — next number, Status Proposed with a NEEDS HUMAN line, index row, amendment style. Use when a significant/irreversible design decision is made. Humans accept ADRs, never agents.
---
# adr-writing

- **Numbering.** Next free `NNNN` in `{{ADR_DIR}}` (e.g. `docs/adr/`). One decision per file.
- **Template:** Title · Status · Context · Decision · Consequences · Alternatives considered.
- **Status is Proposed.** A new or amended ADR stays `Status: Proposed` and adds a line
  `NEEDS HUMAN: accept ADR-NNNN <title>`. **Never set Accepted yourself, not even "provisionally."**
  Work may proceed on the proposal.
- **Amendments** don't rewrite history: add an "Amended by ADR-MMMM" note and a new ADR.
- Update the ADR index row.
