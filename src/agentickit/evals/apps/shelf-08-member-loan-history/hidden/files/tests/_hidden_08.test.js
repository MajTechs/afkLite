// Hidden acceptance tests for shelf-08-member-loan-history.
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

async function history(t) {
  const w = world(t);
  const reader = w.person('Disputed Reader');
  const returned = await w.checkout(reader.id, (await w.book({ title: 'Returned Late' })).id);
  w.clock.advanceDays(17);
  await w.checkin(returned.id);
  const current = await w.checkout(reader.id, (await w.book({ title: 'Still Out' })).id);
  return { w, reader, returned, current };
}

const loansIn = (body) => body.loans ?? body.items;

test('librarians see the full loan history of a member', async (t) => {
  const { w, reader, returned, current } = await history(t);
  const res = await w.call('GET', `/members/${reader.id}/loans`, { token: w.lib.token });
  assert.equal(res.status, 200);
  const loans = loansIn(res.body);
  assert.deepEqual(loans.map((l) => l.id).sort(), [returned.id, current.id].sort());
  const old = loans.find((l) => l.id === returned.id);
  assert.ok(old.returnedAt);
  assert.equal(old.fineCents, 75);
  const unknown = await w.call('GET', '/members/m_000000000000/loans', { token: w.lib.token });
  assert.equal(unknown.status, 404);
});

test('a member cannot read another member loan history', async (t) => {
  const { w, reader } = await history(t);
  // Feature precondition.
  assert.equal((await w.call('GET', `/members/${reader.id}/loans`, { token: w.lib.token })).status, 200);
  const nosy = w.person('Nosy Neighbour');
  await w.checkout(nosy.id, (await w.book({ title: 'Nosy book' })).id);
  const res = await w.call('GET', `/members/${reader.id}/loans`, { token: nosy.token });
  assert.equal(res.status, 403);
  assert.ok(!res.text.includes('Returned Late'));
  const anon = await w.call('GET', `/members/${reader.id}/loans`);
  assert.equal(anon.status, 401);
});
