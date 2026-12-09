# Line diff

A dependency-free ES module that compares two texts line by line and prints a unified diff.

## Files
- `src/diff.js` — ES module, no dependencies, exports `diffLines` and `unified`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## Lines
A text is split on `\n`. A single `\n` at the very end does not create an extra empty line; `''` has no lines. (`'a\n'` and `'a'` are both one line `a`; `'\n'` is one empty line.)

## `diffLines(a, b)` → array of `{ op, line }`
- `op` is `' '` (in both), `'-'` (only in `a`) or `'+'` (only in `b`).
- The `' '` and `'-'` lines, in order, are exactly the lines of `a`; the `' '` and `'+'` lines, in order, are exactly the lines of `b`.
- The diff is minimal: the number of `' '` entries equals the length of the longest common subsequence of the two line lists.
- Within each run of changes between two unchanged lines, all `'-'` entries come before all `'+'` entries.
- Must handle 2,000-line inputs in well under a second.

## `unified(a, b, { context = 3, fromFile = 'a', toFile = 'b' } = {})` → string
- Identical line lists → `''`.
- Otherwise starts with `--- <fromFile>\n+++ <toFile>\n`, followed by hunks.
- Each hunk shows the changed lines with up to `context` unchanged lines before and after. Two changes separated by `2 × context` unchanged lines or fewer share one hunk.
- Hunk header: `@@ -<start>,<len> +<start>,<len> @@` — 1-based start line and line count in `a` and `b`. When a count is 0, its start is the line number just before the hunk (0 at the top of the file).
- Each line in a hunk is the op character followed by the line text, ending with `\n`.

## Acceptance
- `diffLines` and `unified` behave exactly as above.
- `node --test` passes with at least 10 meaningful tests.
- Work committed to git.
