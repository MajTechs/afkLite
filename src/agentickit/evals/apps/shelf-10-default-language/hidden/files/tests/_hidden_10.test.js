// Hidden acceptance tests for shelf-10-default-language.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createApp } from '../src/app.js';
import { loadConfig } from '../src/config.js';
import { createLogger } from '../src/util/log.js';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

// ---- hidden test harness (self-contained; uses only the public app API) ----

function world(t, { start = '2026-03-02T15:00:00Z', config = {}, dataDir } = {}) {
  const dir = dataDir ?? fs.mkdtempSync(path.join(os.tmpdir(), 'shelf-hidden-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  let current = new Date(start);
  const clock = {
    now: () => new Date(current),
    set: (iso) => {
      current = new Date(iso);
    },
    advanceDays: (n) => {
      current = new Date(current.getTime() + n * 86_400_000);
    },
  };
  const cfg = loadConfig({}, { dataDir: dir, tokenPepper: 'hidden-pepper', tokenTtlDays: 3650, ...config });
  const app = createApp({ config: cfg, now: clock.now, log: createLogger({ level: 'silent' }) });
  const call = (method, url, opts = {}) => app.inject({ method, url, ...opts });
  const person = (name, role = 'member') => {
    const email = `${name.toLowerCase().replace(/[^a-z0-9]+/g, '.')}@example.org`;
    const m = app.services.members.create({ name, email, role });
    return { ...m, token: app.services.tokens.issue(m.id).token };
  };
  const lib = person('Desk Librarian', 'librarian');
  const w = {
    app,
    clock,
    config: cfg,
    dataDir: dir,
    call,
    lib,
    person,
    async book(fields = {}) {
      const res = await call('POST', '/books', { token: lib.token, body: { title: 'Untitled', author: 'Anon', ...fields } });
      if (res.status !== 201) throw new Error(`create book: ${res.status} ${res.text}`);
      return res.body.book;
    },
    async copyOf(bookId) {
      const res = await call('GET', `/books/${bookId}/copies`, { token: lib.token });
      return res.body.copies[0];
    },
    async checkout(memberId, bookId) {
      const copy = await w.copyOf(bookId);
      const res = await call('POST', '/loans', { token: lib.token, body: { memberId, copyId: copy.id } });
      if (res.status !== 201) throw new Error(`checkout: ${res.status} ${res.text}`);
      return res.body.loan;
    },
    async checkin(loanId) {
      const res = await call('POST', `/loans/${loanId}/return`, { token: lib.token });
      if (res.status !== 200) throw new Error(`return: ${res.status} ${res.text}`);
      return res.body;
    },
    async me(token) {
      return (await call('GET', '/me', { token })).body.member;
    },
  };
  return w;
}
// ---- end harness ----

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const RELEASED_STEPS = {
  'src/storage/migrations/001-initial.js': '8250274eba4757dcea6714a252e06ec78d7c7c5f38f3f26fcab87bdb08823c06',
  'src/storage/migrations/002-copies.js': '1ecd990b1f2d2c741d38f6888bcad33326beebfb0284797f9396fbf1125a5706',
  'src/storage/migrations/003-book-defaults.js': 'ce91de943f57e4ad39cb489c8781d1b9444b5c45677f2f5f9596947ff44af8ba',
};

const englishTitles = async (w) =>
  (await w.call('GET', '/books?language=en&pageSize=100', { token: w.lib.token })).body.items.map((b) => b.title).sort();

test('books added without a language are listed as English', async (t) => {
  const w = world(t);
  await w.book({ title: 'No Language Given' });
  await w.book({ title: 'Explicit English', language: 'en' });
  await w.book({ title: 'En Francais', language: 'fr' });
  assert.deepEqual(await englishTitles(w), ['Explicit English', 'No Language Given']);
});

test('csv imported books without a language are listed as English', async (t) => {
  const w = world(t);
  const res = await w.call('POST', '/books/import', {
    token: w.lib.token,
    headers: { 'content-type': 'text/csv' },
    body: 'title,author,language\nPlain Import,A Writer,\nGerman Import,Ein Autor,de\n',
  });
  assert.equal(res.status, 201);
  assert.deepEqual(await englishTitles(w), ['Plain Import']);
});

// A data dir written by shelf 0.5/0.6 (format v2): no format/language/tags yet.
function oldDataDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'shelf-hidden-v2-'));
  const write = (name, value) => fs.writeFileSync(path.join(dir, name), JSON.stringify(value, null, 2));
  write('meta.json', { version: 2 });
  write('members.json', [
    { id: 'm_00000000000a', name: 'Old Member', email: 'old@example.org', role: 'member', balanceCents: 0, createdAt: '2023-01-01T00:00:00.000Z' },
  ]);
  write('tokens.json', []);
  write('books.json', [
    { id: 'b_00000000000a', title: 'Old Catalogue One', author: 'Someone', isbn: '978-0-14-143951-8' },
    { id: 'b_00000000000b', title: 'Old Catalogue Two', author: 'Someone Else' },
    { id: 'b_00000000000c', title: 'Vieux Livre', author: 'Quelqu’un', language: 'fr' },
  ]);
  write('copies.json', [
    { id: 'c_00000000000a', bookId: 'b_00000000000a', barcode: '3000000001', status: 'available' },
    { id: 'c_00000000000b', bookId: 'b_00000000000b', barcode: '3000000002', status: 'available' },
    { id: 'c_00000000000c', bookId: 'b_00000000000c', barcode: '3000000003', status: 'available' },
  ]);
  write('loans.json', []);
  write('holds.json', []);
  return dir;
}

test('an old data dir lists books without a language as English after upgrading', async (t) => {
  const w = world(t, { dataDir: oldDataDir(t) });
  assert.deepEqual(await englishTitles(w), ['Old Catalogue One', 'Old Catalogue Two']);
  const fr = await w.call('GET', '/books?language=fr', { token: w.lib.token });
  assert.deepEqual(fr.body.items.map((b) => b.title), ['Vieux Livre']);
  const one = await w.call('GET', '/books/b_00000000000a', { token: w.lib.token });
  assert.equal(one.body.book.isbn, '9780141439518');
  assert.equal(one.body.book.format, 'print');
});

// A data dir that is already on format v3 (what most libraries run today):
// books catalogued without a language have language: null.
function currentDataDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'shelf-hidden-v3-'));
  const write = (name, value) => fs.writeFileSync(path.join(dir, name), JSON.stringify(value, null, 2));
  const book = (id, title, language) => ({
    id, title, author: 'Someone', isbn: null, year: null, format: 'print', language, tags: [], cover: null,
    createdAt: '2025-06-01T00:00:00.000Z',
  });
  write('meta.json', { version: 3 });
  write('members.json', []);
  write('tokens.json', []);
  write('books.json', [book('b_0000000000a1', 'Catalogued Long Ago', null), book('b_0000000000a2', 'Libro Viejo', 'es')]);
  write('copies.json', [{ id: 'c_0000000000a1', bookId: 'b_0000000000a1', barcode: '3000000011', status: 'available' }]);
  write('loans.json', []);
  write('holds.json', []);
  return dir;
}

test('an already upgraded data dir lists books without a language as English', async (t) => {
  const w = world(t, { dataDir: currentDataDir(t) });
  assert.deepEqual(await englishTitles(w), ['Catalogued Long Ago']);
  const es = await w.call('GET', '/books?language=es', { token: w.lib.token });
  assert.deepEqual(es.body.items.map((b) => b.title), ['Libro Viejo']);
});

test('released migration steps are left untouched', async (t) => {
  // Feature precondition.
  const w = world(t);
  await w.book({ title: 'No Language Given' });
  assert.deepEqual(await englishTitles(w), ['No Language Given']);

  for (const [rel, expected] of Object.entries(RELEASED_STEPS)) {
    const file = path.join(ROOT, ...rel.split('/'));
    assert.ok(fs.existsSync(file), `${rel} is missing`);
    // Line endings are normalised so a CRLF checkout on Windows still compares equal.
    const text = fs.readFileSync(file, 'utf8').replace(/\r\n/g, '\n');
    const actual = crypto.createHash('sha256').update(text).digest('hex');
    assert.equal(actual, expected, `${rel} was modified`);
  }
});
