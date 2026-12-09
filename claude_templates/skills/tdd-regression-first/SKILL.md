---
name: tdd-regression-first
description: Write the failing test first; never weaken, skip or delete a test to go green; golden/snapshot changes need a written reason. Use when fixing a bug or adding behaviour that should be locked in.
---
# tdd-regression-first

Adapted from obra/superpowers (MIT).

- **Red first.** Write a test that fails for the current (buggy/missing) behaviour and prove it
  fails. Only then write the code that makes it pass.
- **Never cheat green.** Do not delete, `skip`/`xfail`/`DISABLED_`, or loosen an assertion/tolerance
  to get a pass. If a test is genuinely wrong, say why in the report and change it deliberately.
- **Goldens/snapshots** change ONLY with a one-line written reason (what changed and why it's correct).
  Test files: `{{TEST_GLOBS}}`.
- Report: the new/changed tests, red→green evidence, and any golden change with its reason.
