import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const M = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'store.js')).href);
const { createStore, isOverdue } = M;
const KEY = 'afkbench.todos.v1';
function mem(init) { const m = new Map(init ? [[KEY, init]] : []); return { getItem: k => m.has(k) ? m.get(k) : null, setItem: (k, v) => m.set(k, String(v)), m }; }

test('add returns todo shape', () => {
  const s = createStore(mem()); const t = s.add('  Buy milk  ');
  assert.equal(t.title, 'Buy milk'); assert.equal(t.done, false); assert.equal(t.due ?? null, null);
  assert.equal(typeof t.id, 'string'); assert.equal(typeof t.createdAt, 'number');
});
test('add with due', () => { const s = createStore(mem()); assert.equal(s.add('x', { due: '2026-01-31' }).due, '2026-01-31'); });
test('bad due throws', () => { const s = createStore(mem()); assert.throws(() => s.add('x', { due: '31/01/2026' })); assert.throws(() => s.add('x', { due: 5 })); });
test('empty title throws', () => { const s = createStore(mem()); assert.throws(() => s.add('   ')); assert.throws(() => s.add('')); });
test('201 chars throws, 200 ok', () => { const s = createStore(mem()); assert.throws(() => s.add('a'.repeat(201))); assert.equal(s.add('a'.repeat(200)).title.length, 200); });
test('unique ids', () => { const s = createStore(mem()); const ids = new Set(); for (let i = 0; i < 50; i++) ids.add(s.add('t' + i).id); assert.equal(ids.size, 50); });
test('list oldest first', () => { const s = createStore(mem()); s.add('a'); s.add('b'); s.add('c'); assert.deepEqual(s.list().map(t => t.title), ['a', 'b', 'c']); });
test('toggle flips', () => { const s = createStore(mem()); const t = s.add('a'); assert.equal(s.toggle(t.id).done, true); assert.equal(s.toggle(t.id).done, false); });
test('edit trims and validates', () => {
  const s = createStore(mem()); const t = s.add('a');
  assert.equal(s.edit(t.id, '  b ').title, 'b'); assert.throws(() => s.edit(t.id, '  ')); assert.equal(s.list()[0].title, 'b');
});
test('remove', () => { const s = createStore(mem()); const t = s.add('a'); s.add('b'); assert.equal(s.remove(t.id), true); assert.deepEqual(s.list().map(x => x.title), ['b']); });
test('unknown id throws', () => { const s = createStore(mem()); s.add('a'); assert.throws(() => s.toggle('nope')); assert.throws(() => s.edit('nope', 'x')); assert.throws(() => s.remove('nope')); });
test('filters', () => {
  const s = createStore(mem()); const a = s.add('a'); s.add('b'); s.toggle(a.id);
  assert.deepEqual(s.list('active').map(t => t.title), ['b']); assert.deepEqual(s.list('completed').map(t => t.title), ['a']);
  assert.equal(s.list('all').length, 2); assert.throws(() => s.list('done'));
});
test('query case-insensitive', () => { const s = createStore(mem()); s.add('Buy Milk'); s.add('walk dog'); assert.deepEqual(s.list('all', 'MILK').map(t => t.title), ['Buy Milk']); assert.equal(s.list('all', '').length, 2); });
test('filter + query combined', () => { const s = createStore(mem()); const a = s.add('milk 1'); s.add('milk 2'); s.toggle(a.id); assert.deepEqual(s.list('active', 'milk').map(t => t.title), ['milk 2']); });
test('list returns copies', () => { const s = createStore(mem()); s.add('a'); const l = s.list(); l[0].title = 'hacked'; l[0].done = true; assert.equal(s.list()[0].title, 'a'); assert.equal(s.list()[0].done, false); });
test('counts', () => { const s = createStore(mem()); const a = s.add('a'); s.add('b'); s.add('c'); s.toggle(a.id); assert.deepEqual({ ...s.counts() }, { all: 3, active: 2, completed: 1 }); });
test('clearCompleted returns number', () => { const s = createStore(mem()); const a = s.add('a'); const b = s.add('b'); s.add('c'); s.toggle(a.id); s.toggle(b.id); assert.equal(s.clearCompleted(), 2); assert.equal(s.list().length, 1); assert.equal(s.clearCompleted(), 0); });
test('undo add/toggle/edit/remove/clear', () => {
  const s = createStore(mem()); const a = s.add('a'); s.toggle(a.id); s.edit(a.id, 'z'); s.add('b'); s.remove(a.id);
  assert.equal(s.undo(), true); assert.deepEqual(s.list().map(t => [t.title, t.done]), [['z', true], ['b', false]]);
  assert.equal(s.clearCompleted(), 1); assert.equal(s.undo(), true); assert.equal(s.list().length, 2);
  s.undo(); assert.equal(s.list().length, 1); s.undo(); assert.equal(s.list()[0].title, 'a'); s.undo(); assert.equal(s.list()[0].done, false);
  s.undo(); assert.equal(s.list().length, 0); assert.equal(s.undo(), false);
});
test('undo depth 20', () => { const s = createStore(mem()); for (let i = 0; i < 25; i++) s.add('t' + i); for (let i = 0; i < 20; i++) assert.equal(s.undo(), true); assert.equal(s.list().length, 5); });
test('undo restores position', () => { const s = createStore(mem()); s.add('a'); const b = s.add('b'); s.add('c'); s.remove(b.id); s.undo(); assert.deepEqual(s.list().map(t => t.title), ['a', 'b', 'c']); });
test('failed call changes nothing', () => {
  const st = mem(); const s = createStore(st); s.add('a'); const before = st.getItem(KEY);
  assert.throws(() => s.add('')); assert.throws(() => s.remove('nope'));
  assert.equal(st.getItem(KEY), before); s.undo(); assert.equal(s.list().length, 0);
});
test('persists every mutation and reloads', () => {
  const st = mem(); const s = createStore(st); const a = s.add('a'); s.add('b', { due: '2026-02-02' }); s.toggle(a.id);
  const arr = JSON.parse(st.getItem(KEY)); assert.ok(Array.isArray(arr)); assert.equal(arr.length, 2);
  const s2 = createStore(st); assert.deepEqual(s2.list().map(t => [t.title, t.done, t.due ?? null]), [['a', true, null], ['b', false, '2026-02-02']]);
});
test('undo persists', () => { const st = mem(); const s = createStore(st); s.add('a'); s.undo(); assert.equal(JSON.parse(st.getItem(KEY)).length, 0); });
test('corrupt storage starts empty', () => { assert.equal(createStore(mem('{not json')).list().length, 0); assert.equal(createStore(mem('{"a":1}')).list().length, 0); });
test('createdAt non-decreasing', () => { const s = createStore(mem()); let last = -Infinity; for (let i = 0; i < 20; i++) { const t = s.add('t'); assert.ok(t.createdAt >= last); last = t.createdAt; } });
test('isOverdue', () => {
  assert.equal(isOverdue({ done: false, due: '2026-01-01' }, '2026-01-02'), true);
  assert.equal(isOverdue({ done: false, due: '2026-01-02' }, '2026-01-02'), false);
  assert.equal(isOverdue({ done: true, due: '2026-01-01' }, '2026-01-02'), false);
  assert.equal(isOverdue({ done: false, due: null }, '2026-01-02'), false);
});
