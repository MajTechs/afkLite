import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createStore, HabitError } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'store.js')).href);
const { exportData, importData } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'transfer.js')).href);

const mem = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)) }; };
const NOW = Date.parse('2026-10-28T06:00:00Z');
const mk = () => createStore(mem(), { now: () => NOW, timeZone: 'Asia/Kolkata' });
const code = (fn, c) => { try { fn(); } catch (e) { assert.ok(e instanceof HabitError, `HabitError, got ${e}`); assert.equal(e.code, c); return; } assert.fail('no throw'); };
function seeded() {
  const st = mk();
  st.addHabit('Read'); st.addHabit('Gym', { type: 'weekdays', days: [1, 3] }); st.addHabit('Old');
  st.check('h1', '2026-10-26'); st.check('h1', '2026-10-27'); st.check('h2', '2026-10-26'); st.archiveHabit('h3');
  return st;
}

test('export: version, exportedAt from now(), zone, every habit', () => {
  const d = JSON.parse(exportData(seeded()));
  assert.equal(d.version, 1); assert.equal(d.exportedAt, new Date(NOW).toISOString()); assert.equal(d.timeZone, 'Asia/Kolkata');
  assert.deepEqual(d.habits.map((h) => [h.id, h.name, h.archived]), [['h1', 'Read', false], ['h2', 'Gym', false], ['h3', 'Old', true]]);
  assert.deepEqual(d.habits[0].checks, ['2026-10-26', '2026-10-27']);
  assert.deepEqual(d.habits[1].schedule, { type: 'weekdays', days: [1, 3] });
});
test('replace: file habits in order with fresh ids', () => {
  const text = exportData(seeded());
  const st = mk(); st.addHabit('Something'); st.addHabit('Else');
  assert.deepEqual(importData(st, text, { mode: 'replace' }), { added: 3, merged: 0 });
  assert.deepEqual(st.list({ includeArchived: true }).map((h) => [h.id, h.name, h.archived]), [['h1', 'Read', false], ['h2', 'Gym', false], ['h3', 'Old', true]]);
  assert.deepEqual(st.get('h1').checks, ['2026-10-26', '2026-10-27']);
});
test('merge: same name (case-insensitive) unites check-offs; others added', () => {
  const text = exportData(seeded());
  const st = mk();
  st.addHabit('READ', { type: 'weekly', times: 3 }); st.check('h1', '2026-10-20'); st.check('h1', '2026-10-27');
  assert.deepEqual(importData(st, text), { added: 2, merged: 1 });
  const r = st.get('h1');
  assert.equal(r.name, 'READ'); assert.deepEqual(r.schedule, { type: 'weekly', times: 3 });
  assert.deepEqual(r.checks, ['2026-10-20', '2026-10-26', '2026-10-27']);
  assert.deepEqual(st.list({ includeArchived: true }).map((h) => h.name), ['READ', 'Gym', 'Old']);
  assert.equal(st.get('h2').name, 'Gym');
  assert.equal(st.addHabit('New').id, 'h4');
});
test('check-offs after today are dropped', () => {
  const st = mk();
  const text = JSON.stringify({ version: 1, exportedAt: '2026-10-28T00:00:00Z', timeZone: 'UTC',
    habits: [{ id: 'h9', name: 'Run', schedule: { type: 'daily' }, createdOn: '2026-10-01', archived: false, checks: ['2026-10-27', '2026-10-28', '2026-10-29'] }] });
  importData(st, text, { mode: 'merge' });
  assert.deepEqual(st.get('h1').checks, ['2026-10-27', '2026-10-28']);
});
test('invalid files are rejected and change nothing', () => {
  const st = seeded();
  const before = exportData(st);
  const good = JSON.parse(before);
  const bads = ['nope', JSON.stringify({ ...good, version: 2 }), JSON.stringify({ ...good, habits: 'x' }),
    JSON.stringify({ ...good, habits: [...good.habits, { ...good.habits[0], name: ' ' }] }),
    JSON.stringify({ ...good, habits: [...good.habits, { ...good.habits[0], name: 'Z', schedule: { type: 'weekly', times: 9 } }] }),
    JSON.stringify({ ...good, habits: [{ ...good.habits[0], checks: ['2026-02-30'] }] })];
  for (const t of bads) {
    code(() => importData(st, t, { mode: 'replace' }), 'INVALID');
    assert.equal(exportData(st), before);
  }
});
test('the page loads src/app.js as a module', () => {
  const html = fs.readFileSync(path.join(process.env.REPO, 'index.html'), 'utf8');
  const tags = html.match(/<script\b[^>]*>/gi) || [];
  assert.ok(tags.some((t) => /type=["']module["']/i.test(t) && /src=["'](\.\/)?src\/app\.js["']/i.test(t)), 'a <script type="module" src="src/app.js"> tag');
  assert.ok(fs.existsSync(path.join(process.env.REPO, 'src', 'app.js')));
});
