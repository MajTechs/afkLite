import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createStore, HabitError } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'store.js')).href);

const mem = (init = {}) => { const m = new Map(Object.entries(init)); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), m }; };
const at = (iso) => () => Date.parse(iso);
const code = (fn, c) => { try { fn(); } catch (e) { assert.ok(e instanceof HabitError, `HabitError, got ${e}`); assert.equal(e.code, c); return; } assert.fail('no throw'); };
const mk = (s = mem(), now = at('2026-10-28T06:00:00Z'), tz = 'Asia/Kolkata') => createStore(s, { now, timeZone: tz });

test('today follows the time zone', () => {
  const st = mk(mem(), at('2026-10-27T20:00:00Z'));
  assert.equal(st.today(), '2026-10-28'); assert.equal(st.timeZone(), 'Asia/Kolkata');
  st.setTimeZone('America/New_York'); assert.equal(st.today(), '2026-10-27');
  code(() => st.setTimeZone('Nowhere/Zone'), 'INVALID');
});
test('addHabit: ids, defaults, names, schedules', () => {
  const st = mk();
  assert.deepEqual(st.addHabit('  Read  '), { id: 'h1', name: 'Read', schedule: { type: 'daily' }, createdOn: '2026-10-28', archived: false, checks: [] });
  assert.deepEqual(st.addHabit('Gym', { type: 'weekdays', days: [5, 1, 3] }).schedule, { type: 'weekdays', days: [1, 3, 5] });
  assert.deepEqual(st.addHabit('Call mum', { type: 'weekly', times: 2 }).id, 'h3');
  code(() => st.addHabit('read'), 'DUPLICATE');
  code(() => st.addHabit('  '), 'INVALID');
  code(() => st.addHabit('x'.repeat(61)), 'INVALID');
  assert.equal(st.addHabit('y'.repeat(60)).name.length, 60);
  for (const sc of [{ type: 'weekdays', days: [] }, { type: 'weekdays', days: [0] }, { type: 'weekdays', days: [1, 1] }, { type: 'weekly', times: 8 },
    { type: 'weekly', times: 0 }, { type: 'weekly', times: 1.5 }, { type: 'hourly' }, null])
    code(() => st.addHabit('New ' + JSON.stringify(sc), sc), 'INVALID');
  assert.equal(st.list().length, 4);
});
test('check / uncheck: default today, idempotent, sorted, no future', () => {
  const st = mk();
  const h = st.addHabit('Read');
  st.check(h.id); st.check(h.id, '2026-10-20'); st.check(h.id, '2026-10-25'); st.check(h.id, '2026-10-25');
  assert.deepEqual(st.get(h.id).checks, ['2026-10-20', '2026-10-25', '2026-10-28']);
  st.uncheck(h.id, '2026-10-25'); st.uncheck(h.id, '2026-10-01');
  assert.deepEqual(st.get(h.id).checks, ['2026-10-20', '2026-10-28']);
  st.uncheck(h.id); assert.deepEqual(st.get(h.id).checks, ['2026-10-20']);
  code(() => st.check(h.id, '2026-10-29'), 'INVALID');
  code(() => st.check(h.id, '2026-02-30'), 'INVALID');
  code(() => st.check('h99'), 'NOT_FOUND');
});
test('rename, archive, list, get; archived names can be reused', () => {
  const st = mk();
  const a = st.addHabit('Read'); const b = st.addHabit('Walk');
  assert.equal(st.renameHabit(a.id, 'Read more').name, 'Read more');
  code(() => st.renameHabit(a.id, 'walk'), 'DUPLICATE');
  st.archiveHabit(b.id);
  assert.deepEqual(st.list().map((h) => h.id), ['h1']);
  assert.deepEqual(st.list({ includeArchived: true }).map((h) => h.id), ['h1', 'h2']);
  assert.equal(st.addHabit('Walk').id, 'h3');
  code(() => st.get('h7'), 'NOT_FOUND'); code(() => st.archiveHabit('h7'), 'NOT_FOUND');
});
test('returns copies', () => {
  const st = mk();
  const h = st.addHabit('Read'); h.name = 'hacked'; h.checks.push('2026-01-01');
  st.list()[0].checks.push('2026-01-02');
  assert.deepEqual(st.get('h1'), { id: 'h1', name: 'Read', schedule: { type: 'daily' }, createdOn: '2026-10-28', archived: false, checks: [] });
});
test('persists under habit-tracker.v1; a new store sees everything', () => {
  const s = mem();
  const st = mk(s);
  st.addHabit('Read'); st.check('h1', '2026-10-27'); st.setTimeZone('Europe/London');
  const v = JSON.parse(s.getItem('habit-tracker.v1')); assert.equal(v.version, 1);
  const again = createStore(s, { now: at('2026-10-28T06:00:00Z') });
  assert.equal(again.timeZone(), 'Europe/London');
  assert.deepEqual(again.get('h1').checks, ['2026-10-27']);
  assert.equal(again.addHabit('Walk').id, 'h2');
});
test('corrupt data is backed up and the store starts empty', () => {
  for (const bad of ['{nope', JSON.stringify({ version: 2, habits: [] }), '42']) {
    const s = mem({ 'habit-tracker.v1': bad });
    const st = mk(s);
    assert.deepEqual(st.list(), []);
    assert.equal(s.getItem('habit-tracker.v1.backup'), bad);
    st.addHabit('Read');
    assert.equal(JSON.parse(s.getItem('habit-tracker.v1')).version, 1);
  }
});
test('check-offs never move when the zone changes', () => {
  const st = mk(mem(), at('2026-10-27T20:00:00Z'));   // Kolkata: 28th
  st.addHabit('Read'); st.check('h1');
  st.setTimeZone('America/New_York');                 // NY: 27th
  assert.deepEqual(st.get('h1').checks, ['2026-10-28']);
  assert.equal(st.today(), '2026-10-27');
  st.check('h1'); assert.deepEqual(st.get('h1').checks, ['2026-10-27', '2026-10-28']);
});
