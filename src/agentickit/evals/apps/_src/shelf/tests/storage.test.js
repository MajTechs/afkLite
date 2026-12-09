import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { openStore } from '../src/storage/store.js';
import { CURRENT_VERSION } from '../src/storage/migrate.js';
import { tmpDir } from './helpers.js';

test('a fresh data dir is initialised at the current version', (t) => {
  const dir = tmpDir(t);
  openStore(dir);
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dir, 'meta.json'), 'utf8')), { version: CURRENT_VERSION });
  for (const name of ['members', 'books', 'copies', 'loans', 'holds', 'tokens']) {
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(dir, `${name}.json`), 'utf8')), []);
  }
});

test('writes are atomic and leave no temp files behind', (t) => {
  const dir = tmpDir(t);
  const store = openStore(dir);
  for (let i = 0; i < 20; i++) store.insert('books', { id: `b_${i}`, title: `T${i}` });
  const leftovers = fs.readdirSync(dir).filter((f) => f.endsWith('.tmp'));
  assert.deepEqual(leftovers, []);
  assert.equal(JSON.parse(fs.readFileSync(path.join(dir, 'books.json'), 'utf8')).length, 20);
});

test('changes made by another process are picked up', (t) => {
  const dir = tmpDir(t);
  const store = openStore(dir);
  store.insert('books', { id: 'b_1', title: 'One' });
  const other = openStore(dir);
  other.insert('books', { id: 'b_2', title: 'Two' });
  assert.deepEqual(store.all('books').map((b) => b.id), ['b_1', 'b_2']);
});

test('update merges fields and rejects unknown ids', (t) => {
  const store = openStore(tmpDir(t));
  store.insert('members', { id: 'm_1', name: 'A', balanceCents: 0 });
  assert.equal(store.update('members', 'm_1', { balanceCents: 50 }).name, 'A');
  assert.throws(() => store.update('members', 'm_x', {}), /does not exist/);
});
