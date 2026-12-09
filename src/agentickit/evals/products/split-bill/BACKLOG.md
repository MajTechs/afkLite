# Backlog

## E1 — Split bills
- E1-T1 | todo | P1 | Library: groups, members and expenses with equal / exact / percent / shares splits (SPEC.md §1) | deps: -
  module: app
  kind: feature
  tier: standard
  - src/split.js exports SplitError, newBook, addGroup, addMember, addExpense exactly as SPEC.md §1 says
  - shares always sum to the amount; leftover paise follow the largest-remainder rule
  - `node --test` passes with meaningful tests; work committed to git

- E1-T2 | todo | P1 | Library: balances and settle-up with the fewest transfers (SPEC.md §2) | deps: E1-T1
  module: app
  kind: feature
  tier: standard
  - balances and settle in src/split.js as SPEC.md §2 says; settle is provably minimal, fast for 12 members
  - `node --test` passes with meaningful tests; work committed to git

- E1-T3 | todo | P1 | CLI: group add, expense add, balances, settle with a JSON data file (SPEC.md §3) | deps: E1-T2
  module: app
  kind: feature
  tier: standard
  - bin/split.js with the commands, output lines and exit codes of SPEC.md §3
  - `node --test` passes with meaningful tests; work committed to git

- E1-T4 | todo | P2 | Payments, history and removing expenses (SPEC.md §4) | deps: E1-T3
  module: app
  kind: feature
  tier: standard
  - addPayment, removeExpense, history in the library and member add / pay / expense rm / history in the CLI
  - `node --test` passes with meaningful tests; work committed to git

- E1-T5 | todo | P2 | Export to CSV / JSON and import (SPEC.md §5) | deps: E1-T4
  module: app
  kind: feature
  tier: standard
  - export (RFC 4180 CSV with per-member effects and a total row, or JSON) and import with --replace
  - `node --test` passes with meaningful tests; work committed to git
