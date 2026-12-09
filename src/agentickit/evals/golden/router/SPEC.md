# HTTP path router

A dependency-free ES module that matches an HTTP method and path to a registered handler.

## Files
- `src/router.js` — ES module, no dependencies, exports `createRouter`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `createRouter()` → `{ add, match }`

### `add(method, pattern, handler)`
- `method` is an HTTP method (case-insensitive, stored upper-case) or `'ANY'` (matches every method).
- `pattern` must start with `/`, else throws a `TypeError`. Segments are split on `/`:
  - a static segment matches itself exactly (case-sensitive);
  - `:name` matches exactly one non-empty segment and captures it as `params.name`;
  - `*name` matches the rest of the path (zero or more segments, joined with `/`, may be `''`) and captures it as `params.name`; it may only be the last segment, else throws a `TypeError`.
- A trailing slash on the pattern is ignored (except the root `/`).
- Adding the same method with an equivalent pattern twice (same shape, parameter names ignored) throws an `Error`.
- Returns the router (chainable).

### `match(method, path)` → `{ handler, params } | null`
- The query string (`?…`) and a trailing slash (except root `/`) are ignored.
- Each captured value is decoded with `decodeURIComponent`; if decoding fails, `match` returns `null`.
- When several routes match, the most specific one wins, compared segment by segment from the left: static beats `:param`, `:param` beats `*wildcard`. At equal specificity, a route for the exact method beats an `ANY` route.
- `params` is a plain object (`{}` when there are none). No match → `null`.

## Acceptance
- `createRouter` behaves exactly as above.
- `node --test` passes with at least 10 meaningful tests.
- Work committed to git.
