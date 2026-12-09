import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createTokenBucket, createSlidingWindow } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'limiter.js')).href);
const clock = (t = 1000) => { const c = () => c.t; c.t = t; return c; };
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);

test('bucket starts full', () => { const c = clock(); const b = createTokenBucket({ capacity: 5, refillPerSec: 1, now: c }); near(b.available(), 5); });
test('take and refuse', () => { const c = clock(); const b = createTokenBucket({ capacity: 2, refillPerSec: 1, now: c });
  assert.equal(b.tryTake(), true); assert.equal(b.tryTake(), true); assert.equal(b.tryTake(), false); near(b.available(), 0); });
test('a refused take changes nothing', () => { const c = clock(); const b = createTokenBucket({ capacity: 3, refillPerSec: 1, now: c }); b.tryTake(2); assert.equal(b.tryTake(2), false); near(b.available(), 1); });
test('continuous refill', () => { const c = clock(); const b = createTokenBucket({ capacity: 10, refillPerSec: 2, now: c }); b.tryTake(10); c.t += 750; near(b.available(), 1.5); });
test('refill capped at capacity', () => { const c = clock(); const b = createTokenBucket({ capacity: 3, refillPerSec: 5, now: c }); b.tryTake(1); c.t += 60000; near(b.available(), 3); });
test('clock going backwards adds nothing', () => { const c = clock(5000); const b = createTokenBucket({ capacity: 4, refillPerSec: 1, now: c }); b.tryTake(4); c.t = 1000; near(b.available(), 0); c.t = 6000; near(b.available(), 1); });
test('retryAfterMs', () => { const c = clock(); const b = createTokenBucket({ capacity: 5, refillPerSec: 3, now: c }); b.tryTake(5);
  assert.equal(b.retryAfterMs(1), 334); assert.equal(b.retryAfterMs(3), 1000); c.t += 1000; assert.equal(b.retryAfterMs(3), 0); });
test('bad n throws RangeError', () => { const b = createTokenBucket({ capacity: 3, refillPerSec: 1, now: clock() });
  for (const n of [0, -1, 1.5, 4]) { assert.throws(() => b.tryTake(n), RangeError); assert.throws(() => b.retryAfterMs(n), RangeError); } });
test('bad bucket config throws RangeError', () => { for (const cfg of [{ capacity: 0, refillPerSec: 1 }, { capacity: 1, refillPerSec: -1 }, { capacity: Infinity, refillPerSec: 1 }, { capacity: '5', refillPerSec: 1 }])
  assert.throws(() => createTokenBucket({ ...cfg, now: clock() }), RangeError); });
test('window allows limit hits', () => { const c = clock(); const w = createSlidingWindow({ limit: 3, windowMs: 1000, now: c });
  assert.deepEqual([w.hit(), w.hit(), w.hit(), w.hit()], [true, true, true, false]); assert.equal(w.remaining(), 0); });
test('window boundary is exclusive', () => { const c = clock(0); const w = createSlidingWindow({ limit: 1, windowMs: 1000, now: c }); w.hit();
  c.t = 999; assert.equal(w.hit(), false); c.t = 1000; assert.equal(w.hit(), true); });
test('refused hit is not recorded', () => { const c = clock(0); const w = createSlidingWindow({ limit: 1, windowMs: 100, now: c }); w.hit(); c.t = 50; w.hit(); c.t = 100; assert.equal(w.remaining(), 1); });
test('resetAt', () => { const c = clock(0); const w = createSlidingWindow({ limit: 2, windowMs: 1000, now: c }); assert.equal(w.resetAt(), null);
  w.hit(); c.t = 400; w.hit(); assert.equal(w.resetAt(), 1000); c.t = 1000; assert.equal(w.resetAt(), 1400); c.t = 1400; assert.equal(w.resetAt(), null); });
test('bad window config throws RangeError', () => { for (const cfg of [{ limit: 0, windowMs: 1 }, { limit: 1.5, windowMs: 1 }, { limit: 2, windowMs: 0 }, { limit: 2, windowMs: NaN }])
  assert.throws(() => createSlidingWindow({ ...cfg, now: clock() }), RangeError); });
