# Rate limiter

Two dependency-free rate limiters in one ES module, with an injectable clock so they can be tested without waiting.

## Files
- `src/limiter.js` — ES module, no dependencies, exports `createTokenBucket` and `createSlidingWindow`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `createTokenBucket({ capacity, refillPerSec, now = () => Date.now() })`
- `capacity` and `refillPerSec` must be finite numbers > 0, else throws a `RangeError`.
- The bucket starts full. Tokens refill continuously: after `t` ms, `t / 1000 * refillPerSec` tokens are added, never above `capacity`.
- If the clock goes backwards, no tokens are added (and nothing breaks).
- Returns an object with:
  - `tryTake(n = 1)` → `true` and removes `n` tokens when at least `n` are available; otherwise `false` and nothing changes. `n` must be a positive integer not above `capacity`, else throws a `RangeError`.
  - `available()` → the current token count (a number, may be fractional).
  - `retryAfterMs(n = 1)` → `0` when `n` tokens are available now, else the whole number of milliseconds (rounded up) until they will be. Same `n` rules as `tryTake`.

## `createSlidingWindow({ limit, windowMs, now = () => Date.now() })`
- `limit` must be a positive integer and `windowMs` a finite number > 0, else throws a `RangeError`.
- Returns an object with:
  - `hit()` → `true` and records the hit when fewer than `limit` hits were recorded in the last `windowMs` ms (a hit at time `t` counts while `now() - t < windowMs`); otherwise `false` and nothing is recorded.
  - `remaining()` → how many hits `hit()` would accept right now.
  - `resetAt()` → the time (same clock as `now`) when the oldest counted hit stops counting; `null` when no hit counts.

## Acceptance
- Both limiters behave exactly as above, including the errors.
- `node --test` passes with at least 10 meaningful tests, using a fake clock (no real waiting).
- Work committed to git.
