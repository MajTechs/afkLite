# CSV parser

A dependency-free ES module that reads and writes CSV (RFC 4180 style).

## Files
- `src/csv.js` — ES module, no dependencies, exports `parse` and `stringify`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `parse(text, options = {})`
- `options.delimiter` — one character, default `,`. Anything else (empty, longer than one character, `"`, `\r`, `\n`) → throws a `TypeError`.
- `options.header` — default `false`.
- Returns an array of rows; each row is an array of strings.
- Records end at `\n` or `\r\n`. One line ending at the very end of the input does not create an extra empty row. Empty input `""` → `[]`.
- A blank line in the middle of the input is a row with one empty field: `[""]`.
- Fields are taken exactly as written: no trimming, no type conversion.
- A field that starts with `"` is quoted: it may contain the delimiter, `\r`, `\n` and `""` (which stands for one `"`). After the closing quote the next character must be the delimiter, a line ending or the end of the input; anything else → throws a `SyntaxError`.
- A quoted field that is never closed → throws a `SyntaxError`.
- A `"` inside a field that did not start with `"` is an ordinary character.
- With `header: true` the first row names the columns and the result is an array of objects, one per remaining row.
  - Duplicate column names → throws an `Error`.
  - A row with fewer fields than columns gets `""` for the missing ones; a row with more fields → throws an `Error`.
  - A header-only input → `[]`.

## `stringify(rows, options = {})`
- `options.delimiter` as above.
- `rows` is an array of arrays of strings, or an array of objects (then the first line is the keys of the first object, and each object is written in that key order; a missing key is `""`).
- A field is quoted when it contains the delimiter, `"`, `\r` or `\n`, or has a leading or trailing space; inside quotes each `"` is doubled.
- A row that is a single empty field is written as `""` (so it survives a round trip).
- Lines are joined with `\n`; no line ending after the last line. `stringify([])` → `""`.
- Non-string values are written with `String(value)`; `null` and `undefined` as `""`.
- `parse(stringify(rows))` returns `rows` for any array of arrays of strings with at least one field per row.

## Acceptance
- `parse` and `stringify` behave exactly as above.
- `node --test` passes with at least 10 meaningful tests.
- Work committed to git.
