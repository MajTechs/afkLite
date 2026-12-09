import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const D = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'dates.js')).href);

test('isValidTimeZone', () => {
  for (const z of ['Asia/Kolkata', 'UTC', 'America/New_York', 'Pacific/Kiritimati']) assert.equal(D.isValidTimeZone(z), true, z);
  for (const z of ['Mars/Olympus', '', null, 5, 'Asia/Kolkatta']) assert.equal(D.isValidTimeZone(z), false, String(z));
});
test('localDate across zones at the same instant', () => {
  const t = Date.UTC(2026, 9, 26, 20, 0);   // 2026-10-26 20:00 UTC
  assert.equal(D.localDate(t, 'UTC'), '2026-10-26');
  assert.equal(D.localDate(t, 'Asia/Kolkata'), '2026-10-27');      // 01:30 next day
  assert.equal(D.localDate(t, 'America/Los_Angeles'), '2026-10-26');
  assert.equal(D.localDate(Date.UTC(2026, 9, 27, 9, 0), 'Pacific/Kiritimati'), '2026-10-27');
  assert.equal(D.localDate(Date.UTC(2026, 9, 27, 10, 0), 'Pacific/Kiritimati'), '2026-10-28');
  assert.throws(() => D.localDate(t, 'Nope/Zone'), RangeError);
});
test('addDays and daysBetween, month and year ends, leap years', () => {
  assert.equal(D.addDays('2026-10-31', 1), '2026-11-01');
  assert.equal(D.addDays('2026-01-01', -1), '2025-12-31');
  assert.equal(D.addDays('2028-02-28', 1), '2028-02-29');
  assert.equal(D.addDays('2026-02-28', 1), '2026-03-01');
  assert.equal(D.addDays('2026-10-27', 0), '2026-10-27');
  assert.equal(D.addDays('2026-10-27', 400), '2027-12-01');
  assert.equal(D.daysBetween('2026-10-27', '2026-11-03'), 7);
  assert.equal(D.daysBetween('2026-11-03', '2026-10-27'), -7);
  assert.equal(D.daysBetween('2024-01-01', '2025-01-01'), 366);
});
test('no drift across daylight-saving changes', () => {
  // US and EU DST transitions; the host process may run in any zone
  assert.equal(D.addDays('2026-03-07', 1), '2026-03-08');
  assert.equal(D.addDays('2026-03-08', 1), '2026-03-09');
  assert.equal(D.addDays('2026-03-29', 1), '2026-03-30');
  assert.equal(D.addDays('2026-11-01', 1), '2026-11-02');
  assert.equal(D.addDays('2026-10-25', -1), '2026-10-24');
  assert.equal(D.daysBetween('2026-03-01', '2026-04-01'), 31);
  assert.equal(D.daysBetween('2026-10-01', '2026-11-30'), 60);
  let d = '2026-01-01'; for (let i = 0; i < 365; i++) d = D.addDays(d, 1);
  assert.equal(d, '2027-01-01');
});
test('isoWeekday and weekStart (Monday)', () => {
  assert.equal(D.isoWeekday('2026-10-26'), 1);
  assert.equal(D.isoWeekday('2026-11-01'), 7);
  assert.equal(D.isoWeekday('2026-10-31'), 6);
  assert.equal(D.weekStart('2026-10-27'), '2026-10-26');
  assert.equal(D.weekStart('2026-10-26'), '2026-10-26');
  assert.equal(D.weekStart('2026-11-01'), '2026-10-26');
  assert.equal(D.weekStart('2027-01-01'), '2026-12-28');
});
test('isDate', () => {
  for (const s of ['2026-10-27', '2028-02-29', '2000-02-29']) assert.equal(D.isDate(s), true, s);
  for (const s of ['2026-02-29', '1900-02-29', '2026-13-01', '2026-10-32', '2026-1-01', '27-10-2026', '', null, 20261027]) assert.equal(D.isDate(s), false, String(s));
});
