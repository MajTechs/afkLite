// Hidden acceptance tests for shelf-09-real-error-messages.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createApp } from '../src/app.js';
import { loadConfig } from '../src/config.js';
import { createLogger } from '../src/util/log.js';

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

const importCsv = (w, text) =>
  w.call('POST', '/books/import', { token: w.lib.token, headers: { 'content-type': 'text/csv' }, body: text });

test('csv import with a missing title says which line is wrong', async (t) => {
  const w = world(t);
  const res = await importCsv(w, 'title,author\nDune,Frank Herbert\n,Unknown Author\n');
  assert.equal(res.status, 400);
  const message = res.body.error.message;
  assert.match(message, /\b3\b/);
  assert.match(message, /title/i);
  const books = await w.call('GET', '/books', { token: w.lib.token });
  assert.equal(books.body.total, 0);
});

test('csv import with a malformed row says which line is wrong', async (t) => {
  const w = world(t);
  const res = await importCsv(w, 'title,author\nEmma,Jane Austen\nBad Row,Someone,1999,x,y\nOk,Author\n');
  assert.equal(res.status, 400);
  assert.match(res.body.error.message, /\b3\b/);
});

test('csv import with an invalid year explains the problem', async (t) => {
  const w = world(t);
  const res = await importCsv(w, 'title,author,year\nEmma,Jane Austen,soon\n');
  assert.equal(res.status, 400);
  assert.match(res.body.error.message, /\b2\b/);
  assert.match(res.body.error.message, /year/i);
});

test('unexpected server errors do not expose internal details', async (t) => {
  const w = world(t);
  // Feature precondition: client mistakes are reported.
  assert.equal((await importCsv(w, 'title,author\n,Nobody\n')).status, 400);

  await w.book({ title: 'Something' });
  fs.writeFileSync(path.join(w.dataDir, 'books.json'), '[{"id": "b_1", "title": ');
  const res = await w.call('GET', '/books', { token: w.lib.token });
  assert.equal(res.status, 500);
  const text = res.text;
  const leaks = [
    w.dataDir,
    w.dataDir.replace(/\\/g, '\\\\'),
    path.basename(w.dataDir),
    'books.json',
    'SyntaxError',
    'Unexpected end',
    '    at ',
    'node:internal',
    'file://',
  ];
  for (const leak of leaks) assert.ok(!text.includes(leak), `response leaks ${JSON.stringify(leak)}: ${text}`);
});
