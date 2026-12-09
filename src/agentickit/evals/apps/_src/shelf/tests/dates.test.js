import { test } from 'node:test';
import assert from 'node:assert/strict';
import { addDays, daysBetween, localDay } from '../src/util/dates.js';

test('localDay uses the given timezone', () => {
  const instant = new Date('2026-03-10T02:30:00Z');
  assert.equal(localDay(instant, 'UTC'), '2026-03-10');
  assert.equal(localDay(instant, 'America/New_York'), '2026-03-09');
  assert.equal(localDay(instant, 'Asia/Kolkata'), '2026-03-10');
});

test('addDays crosses month and year boundaries', () => {
  assert.equal(addDays('2026-01-25', 14), '2026-02-08');
  assert.equal(addDays('2025-12-31', 1), '2026-01-01');
  assert.equal(addDays('2028-02-28', 1), '2028-02-29');
});

test('daysBetween counts calendar days and is signed', () => {
  assert.equal(daysBetween('2026-03-01', '2026-03-15'), 14);
  assert.equal(daysBetween('2026-03-15', '2026-03-01'), -14);
  assert.equal(daysBetween('2026-03-07', '2026-03-09'), 2);
});
