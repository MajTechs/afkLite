// Hidden acceptance tests for shelf-02-search-last-page.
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

test('book search reports enough pages to reach the last result', async (t) => {
  const w = world(t);
  for (let i = 1; i <= 23; i++) await w.book({ title: `History ${String(i).padStart(2, '0')}` });
  await w.book({ title: 'Cooking' });
  const res = await w.call('GET', '/books?q=history&pageSize=10', { token: w.lib.token });
  assert.equal(res.status, 200);
  assert.equal(res.body.total, 23);
  assert.equal(res.body.totalPages, 3);
  const last = await w.call('GET', '/books?q=history&pageSize=10&page=3', { token: w.lib.token });
  assert.deepEqual(last.body.items.map((b) => b.title), ['History 21', 'History 22', 'History 23']);
});

test('walking every page of book search returns each match once', async (t) => {
  const w = world(t);
  for (let i = 1; i <= 23; i++) await w.book({ title: `History ${String(i).padStart(2, '0')}` });
  const seen = [];
  const first = await w.call('GET', '/books?q=history&pageSize=10&page=1', { token: w.lib.token });
  for (let page = 1; page <= first.body.totalPages; page++) {
    const res = await w.call('GET', `/books?q=history&pageSize=10&page=${page}`, { token: w.lib.token });
    seen.push(...res.body.items.map((b) => b.id));
  }
  assert.equal(seen.length, 23);
  assert.equal(new Set(seen).size, 23);
});

test('member list reports enough pages to reach the last member', async (t) => {
  const w = world(t);
  for (let i = 1; i <= 11; i++) w.person(`Reader ${String(i).padStart(2, '0')}`);
  const res = await w.call('GET', '/members?pageSize=5', { token: w.lib.token });
  assert.equal(res.body.total, 12);
  assert.equal(res.body.totalPages, 3);
  const last = await w.call('GET', '/members?pageSize=5&page=3', { token: w.lib.token });
  assert.equal(last.body.items.length, 2);
});
