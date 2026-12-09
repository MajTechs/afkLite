import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { openStore } from '../src/storage/store.js';
import { CURRENT_VERSION, readVersion } from '../src/storage/migrate.js';
import { tmpDir } from './helpers.js';

const FIXTURE = fileURLToPath(new URL('./fixtures/v0-data', import.meta.url));

function copyFixture(t) {
  const dir = tmpDir(t);
  for (const f of fs.readdirSync(FIXTURE)) fs.copyFileSync(path.join(FIXTURE, f), path.join(dir, f));
  return dir;
}

test('a v0 data dir is migrated to the current version on open', (t) => {
  const dir = copyFixture(t);
  assert.equal(readVersion(dir), 0);
  const store = openStore(dir);
  assert.equal(readVersion(dir), CURRENT_VERSION);
  const members = store.all('members');
  assert.equal(members.find((m) => m.id === 'm_000000000001').role, 'member');
  assert.equal(members.find((m) => m.id === 'm_000000000002').role, 'librarian');
});

test('book copy counts become copy records and loans point at copies', (t) => {
  const store = openStore(copyFixture(t));
  const copies = store.all('copies');
  assert.equal(copies.filter((c) => c.bookId === 'b_000000000001').length, 2);
  const active = store.get('loans', 'l_000000000001');
  const copy = store.get('copies', active.copyId);
  assert.equal(copy.bookId, 'b_000000000001');
  assert.equal(copy.status, 'onloan');
  assert.equal(store.get('copies', store.get('loans', 'l_000000000002').copyId).status, 'available');
  assert.equal(store.get('books', 'b_000000000001').copies, undefined);
});

test('catalogue defaults are filled in and ISBNs normalised', (t) => {
  const store = openStore(copyFixture(t));
  const hobbit = store.get('books', 'b_000000000001');
  assert.equal(hobbit.isbn, '9780261102217');
  assert.equal(hobbit.format, 'print');
  assert.deepEqual(hobbit.tags, []);
  assert.equal(store.get('books', 'b_000000000002').isbn, null);
});

test('a backup of the old files is kept', (t) => {
  const dir = copyFixture(t);
  openStore(dir);
  const backups = fs.readdirSync(path.join(dir, 'backups'));
  assert.equal(backups.length, 1);
  assert.match(backups[0], /^v0-/);
  assert.ok(fs.existsSync(path.join(dir, 'backups', backups[0], 'books.json')));
});

test('a data dir from a newer build is refused', (t) => {
  const dir = tmpDir(t);
  fs.writeFileSync(path.join(dir, 'meta.json'), JSON.stringify({ version: CURRENT_VERSION + 1 }));
  assert.throws(() => openStore(dir), /understands up to/);
});
