# LRU cache with TTL

A dependency-free ES module: a least-recently-used cache with an optional time-to-live and an injectable clock.

## Files
- `src/lru.js` — ES module, no dependencies, exports the class `LRU`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `new LRU({ max, ttlMs = 0, now = () => Date.now(), onEvict })`
- `max` must be an integer >= 1 and `ttlMs` a finite number >= 0 (0 = entries never expire), else throws a `RangeError`.
- `onEvict(key, value, reason)` (optional) is called when an entry leaves the cache on its own: `reason` is `'lru'` (pushed out by a newer entry) or `'expired'`. It is not called for `delete`, `clear` or when `set` replaces a key's value.
- An entry set at time `t` with TTL `x > 0` is expired when `now() >= t + x`. Expired entries are never returned or counted; they are removed (with `onEvict(…, 'expired')`) the first time the cache notices them — at the latest on the next call to any method or `size`.

## Methods
- `set(key, value, { ttlMs } = {})` → the cache (chainable). Inserts or replaces, makes the key most recent, restarts its TTL; a per-entry `ttlMs` overrides the default (same rules). When the cache then holds more than `max` live entries, the least recently used one is evicted (`'lru'`).
- `get(key)` → the value, or `undefined`. A hit makes the key most recent.
- `peek(key)` → the value or `undefined`, without changing recency.
- `has(key)` → boolean, without changing recency.
- `delete(key)` → `true` if a live entry was removed.
- `clear()` → removes everything.
- `size` (getter) → the number of live entries.
- `keys()` → array of live keys, most recent first.

Keys may be any value (compared like `Map` keys).

## Acceptance
- `LRU` behaves exactly as above, including eviction order, TTL and the `onEvict` reasons.
- `node --test` passes with at least 10 meaningful tests, using a fake clock.
- Work committed to git.
