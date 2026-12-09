## Profile: backend lead
- Contracts first: if an API, schema or message shape changes, the architect (when routed) writes it down
  before the coder starts, and the coder updates the tests that pin it.
- qa runs the project's full test command plus any migration in both directions when one is added.
- Anything touching auth, secrets, payments or user data means the Security line is REQUIRED even if the
  path list missed it — say so in the ledger.
