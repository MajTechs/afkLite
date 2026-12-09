import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const S = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'streaks.js')).href);

const h = (schedule, checks) => ({ id: 'h1', name: 'x', schedule, createdOn: '2026-01-01', archived: false, checks: [...checks].sort() });
const daily = (c) => h({ type: 'daily' }, c);
// 2026-10-26 is a Monday
test('isDue', () => {
  assert.equal(S.isDue(daily([]), '2026-10-31'), true);
  const mwf = h({ type: 'weekdays', days: [1, 3, 5] }, []);
  assert.deepEqual(['2026-10-26', '2026-10-27', '2026-10-28', '2026-10-30', '2026-11-01'].map((d) => S.isDue(mwf, d)), [true, false, true, true, false]);
  assert.equal(S.isDue(h({ type: 'weekly', times: 2 }, []), '2026-11-01'), true);
});
test('daily: counts back from today; an unchecked today does not break it', () => {
  const x = daily(['2026-10-25', '2026-10-26', '2026-10-27']);
  assert.equal(S.currentStreak(x, '2026-10-27'), 3);
  assert.equal(S.currentStreak(x, '2026-10-28'), 3);     // today not done yet
  assert.equal(S.currentStreak(x, '2026-10-29'), 0);     // yesterday missed
  assert.equal(S.currentStreak(daily([]), '2026-10-27'), 0);
  assert.equal(S.currentStreak(daily(['2026-10-27']), '2026-10-27'), 1);
});
test('daily: gaps break, longest over history', () => {
  const x = daily(['2026-10-01', '2026-10-02', '2026-10-03', '2026-10-04', '2026-10-10', '2026-10-11', '2026-10-27']);
  assert.equal(S.currentStreak(x, '2026-10-27'), 1);
  assert.equal(S.longestStreak(x, '2026-10-27'), 4);
  assert.equal(S.longestStreak(daily([]), '2026-10-27'), 0);
});
test('only check-offs on or before today count', () => {
  const x = daily(['2026-10-26', '2026-10-27', '2026-10-28', '2026-10-29']);
  assert.equal(S.currentStreak(x, '2026-10-27'), 2);
  assert.equal(S.longestStreak(x, '2026-10-27'), 2);
});
test('weekdays: only due days count; other days neither count nor break', () => {
  const mwf = (c) => h({ type: 'weekdays', days: [1, 3, 5] }, c);
  // Fri 23, Mon 26, Wed 28 checked; Tue 27 checked too (ignored)
  const x = mwf(['2026-10-23', '2026-10-26', '2026-10-27', '2026-10-28']);
  assert.equal(S.currentStreak(x, '2026-10-28'), 3);
  assert.equal(S.currentStreak(x, '2026-10-29'), 3);     // Thu not due
  assert.equal(S.currentStreak(x, '2026-10-30'), 3);     // Fri due, not done yet today
  assert.equal(S.currentStreak(x, '2026-10-31'), 0);     // Fri missed
  assert.equal(S.currentStreak(mwf(['2026-10-26', '2026-10-27']), '2026-10-28'), 1);   // Wed today not done: ends at Mon
  assert.equal(S.currentStreak(mwf(['2026-10-27']), '2026-10-28'), 0);
  assert.equal(S.longestStreak(mwf(['2026-10-02', '2026-10-05', '2026-10-07', '2026-10-09', '2026-10-14', '2026-10-27']), '2026-10-28'), 4);
});
test('weekly: weeks with at least `times` check-offs', () => {
  const w = (c) => h({ type: 'weekly', times: 2 }, c);
  // weeks starting Oct 5, 12, 19 met; Oct 26 has 1 so far
  const x = w(['2026-10-05', '2026-10-09', '2026-10-13', '2026-10-18', '2026-10-19', '2026-10-25', '2026-10-27']);
  assert.equal(S.currentStreak(x, '2026-10-27'), 3);
  assert.equal(S.currentStreak(x, '2026-11-01'), 3);     // current week not met yet: ends at the previous week
  assert.equal(S.currentStreak(w([...x.checks, '2026-10-28']), '2026-10-28'), 4);
  assert.equal(S.currentStreak(x, '2026-11-02'), 0);     // last week missed
  assert.equal(S.longestStreak(x, '2026-10-27'), 3);
  assert.equal(S.currentStreak(w(['2026-10-26']), '2026-10-27'), 0);
});
test('weekly: longest streak across a gap, Sunday is end of week', () => {
  const w = h({ type: 'weekly', times: 1 }, ['2026-09-06', '2026-09-07', '2026-09-14', '2026-09-21', '2026-10-12', '2026-10-19']);
  // weeks: Aug 31 (Sun 6th), Sep 7, Sep 14, Sep 21 → 4 in a row; Oct 12, Oct 19 → 2
  assert.equal(S.longestStreak(w, '2026-10-21'), 4);
  assert.equal(S.currentStreak(w, '2026-10-21'), 2);
});
