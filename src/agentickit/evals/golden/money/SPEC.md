# Money in cents

A dependency-free ES module for money amounts held as integer cents (JavaScript numbers that are safe integers).

## Files
- `src/money.js` — ES module, no dependencies, exports `parse`, `format`, `add`, `allocate`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `parse(text)` → cents
- Optional `-`, optional `$`, then digits — either plain (`1234`) or grouped with commas in threes (`1,234,567`; the first group 1–3 digits) — then optionally `.` and one or two digits. Surrounding whitespace is ignored.
- `'12'` → `1200`, `'12.3'` → `1230`, `'-$1,234.56'` → `-123456`, `'0.05'` → `5`, `'-0'` → `0` (never `-0`).
- Anything else (`'1,23'`, `'1.234'`, `'$'`, `'12.'`, `'.5'`, `'--1'`, non-strings) → throws a `TypeError`. A result beyond `Number.MAX_SAFE_INTEGER` in size → throws a `RangeError`.

## `format(cents)` → string
`$` with comma-grouped dollars and exactly two decimals; negatives as `-$0.50`; `0` → `$0.00`. A non-safe-integer → throws a `TypeError`.

## `add(...amounts)` → cents
Sum of safe-integer cents; a non-safe-integer argument → `TypeError`; a result beyond `Number.MAX_SAFE_INTEGER` in size → `RangeError`. `add()` → `0`.

## `allocate(cents, ratios)` → array of cents
- Splits `cents` into `ratios.length` parts proportional to the ratios, summing **exactly** to `cents`.
- Each part first gets the floor of its exact share (of the absolute amount); the cents left over then go one at a time to the parts with the largest remaining fraction, ties to the earlier part.
- For a negative amount, allocate the absolute value and negate every part (never `-0`).
- `ratios` must be a non-empty array of finite numbers >= 0 with a sum > 0, else throws a `RangeError`. `cents` must be a safe integer, else `TypeError`.
- `allocate(100, [1, 1, 1])` → `[34, 33, 33]`; `allocate(5, [3, 7])` → `[2, 3]`; `allocate(-100, [1, 1, 1])` → `[-34, -33, -33]`.

## Acceptance
- All four functions behave exactly as above.
- `node --test` passes with at least 10 meaningful tests.
- Work committed to git.
