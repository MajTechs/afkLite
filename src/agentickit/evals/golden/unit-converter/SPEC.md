# Unit converter page

A static web page that converts values between units. No build step, no dependencies, no network calls.
It must work when the repository root is served by any static file server (e.g. `npx serve`, `python -m http.server`).

## Files
- `index.html` — the page.
- `convert.js` — the conversion logic as an ES module with **no DOM access**:
  `export function convert(value, category, from, to)` → a `number`.
  It throws a `RangeError` for an invalid input (see rules) and an `Error` for an unknown category or unit.
- Any other files you need (CSS, UI script). `index.html` loads its scripts with `<script type="module">`.
- `tests/convert.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## Units (the `<option value>` codes are exact)
- `length`: `m`, `km`, `cm`, `mm`, `mi` (1609.344 m), `ft` (0.3048 m), `in` (0.0254 m)
- `weight`: `kg`, `g`, `lb` (0.45359237 kg), `oz` (lb / 16)
- `temperature`: `C`, `F`, `K`

## Page elements (ids are exact)
- `#category` — `<select>` with options `length`, `weight`, `temperature` (default `length`).
- `#from-unit`, `#to-unit` — `<select>`s holding the units of the current category.
- `#value` — the input value (text or number input). Default value `1`.
- `#result` — its text content is the converted number only (no unit), e.g. `1.6093`.
- `#error` — a message element; hidden (`hidden` attribute or `display:none`) when there is no error.
- `#swap` — button that swaps the from and to units.

## Behaviour
1. The result updates live on every input / change; there is no submit button.
2. The result is rounded to at most 4 decimal places with trailing zeros removed (`2.5`, not `2.5000`; `100`, not `100.0000`). `-0` shows as `0`.
3. Empty or non-numeric value → `#result` is empty and `#error` is visible with a message.
4. A negative value for length or weight → error (as rule 3). Negative temperatures are fine, but a temperature below absolute zero (below 0 K) → error.
5. Changing the category repopulates both unit selects: from = the category's first unit, to = its second unit (order as listed above). The value is kept and the result recomputed.
6. Swap exchanges the selected units and recomputes.
7. Initial state on load: length, `m` → `km`, value `1`, result `0.001`.
8. Every control has a visible `<label>`. The page has no horizontal scroll at 360 px width.

## Acceptance
- All 8 behaviour rules hold in a browser.
- `convert()` follows the same rules (rule 3/4 → `RangeError`; returns the unrounded number).
- `node --test` passes with at least 8 meaningful tests.
- Work committed to git.
