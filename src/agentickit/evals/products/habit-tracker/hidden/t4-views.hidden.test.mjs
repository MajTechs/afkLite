import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createStore } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'store.js')).href);
const { weekView } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'views.js')).href);

const mem = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }; };
// now: Wed 2026-10-28 11:30 in Kolkata
const mk = () => createStore(mem(), { now: () => Date.parse('2026-10-28T06:00:00Z'), timeZone: 'Asia/Kolkata' });

test('week bounds, days, today', () => {
  const st = mk();
  const v = weekView(st, '2026-10-30');
  assert.equal(v.start, '2026-10-26'); assert.equal(v.end, '2026-11-01'); assert.equal(v.today, '2026-10-28');
  assert.deepEqual(v.days, ['2026-10-26', '2026-10-27', '2026-10-28', '2026-10-29', '2026-10-30', '2026-10-31', '2026-11-01']);
  assert.deepEqual(v.habits, []);
  assert.equal(weekView(st, '2026-11-01').start, '2026-10-26');
});
test('daily habit cells, done, target, streak, future', () => {
  const st = mk();
  st.addHabit('Read');
  for (const d of ['2026-10-24', '2026-10-25', '2026-10-26', '2026-10-27', '2026-10-28']) st.check('h1', d);
  const v = weekView(st, '2026-10-28');
  const r = v.habits[0];
  assert.equal(r.id, 'h1'); assert.equal(r.name, 'Read'); assert.deepEqual(r.schedule, { type: 'daily' });
  assert.deepEqual(r.cells.map((c) => [c.due, c.done, c.future]), [
    [true, true, false], [true, true, false], [true, true, false], [true, false, true], [true, false, true], [true, false, true], [true, false, true]]);
  assert.equal(r.cells[0].date, '2026-10-26');
  assert.equal(r.done, 3); assert.equal(r.target, 7); assert.equal(r.streak, 5);
});
test('weekdays and weekly targets; off-days not counted; archived hidden', () => {
  const st = mk();
  st.addHabit('Gym', { type: 'weekdays', days: [1, 3, 5] });
  st.addHabit('Call', { type: 'weekly', times: 2 });
  st.addHabit('Old');
  st.archiveHabit('h3');
  st.check('h1', '2026-10-26'); st.check('h1', '2026-10-27');
  st.check('h2', '2026-10-27');
  const v = weekView(st, '2026-10-26');
  assert.deepEqual(v.habits.map((h) => h.id), ['h1', 'h2']);
  const [g, c] = v.habits;
  assert.deepEqual(g.cells.map((x) => x.due), [true, false, true, false, true, false, false]);
  assert.equal(g.done, 1); assert.equal(g.target, 3); assert.equal(g.streak, 1);
  assert.equal(c.done, 1); assert.equal(c.target, 2); assert.equal(c.streak, 0);
});
test('a past week', () => {
  const st = mk();
  st.addHabit('Read'); st.check('h1', '2026-10-20');
  const v = weekView(st, '2026-10-21');
  assert.equal(v.start, '2026-10-19');
  assert.ok(v.habits[0].cells.every((c) => !c.future));
  assert.equal(v.habits[0].done, 1);
});
test('today moves with the time zone', () => {
  const st = createStore(mem(), { now: () => Date.parse('2026-11-01T20:00:00Z'), timeZone: 'America/New_York' });   // Sun 1st in NY
  st.addHabit('Read');
  assert.equal(weekView(st, st.today()).start, '2026-10-26');
  st.setTimeZone('Asia/Kolkata');                                                                                    // Mon 2nd in Kolkata
  assert.equal(weekView(st, st.today()).start, '2026-11-02');
  assert.equal(weekView(st, st.today()).today, '2026-11-02');
});
