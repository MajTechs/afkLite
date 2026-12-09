// Hidden acceptance tests for shelf-06-fine-cap.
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

async function lateReturn(w, reader, daysLate) {
  w.clock.set('2026-03-02T15:00:00Z');
  const loan = await w.checkout(reader.id, (await w.book()).id);
  w.clock.set('2026-03-16T15:00:00Z');
  w.clock.advanceDays(daysLate);
  return w.checkin(loan.id);
}

test('the fine for a very late return stops at ten dollars', async (t) => {
  const w = world(t);
  const reader = w.person('Very Late');
  const res = await lateReturn(w, reader, 91);
  assert.equal(res.fineCents, 1000);
  assert.equal(res.loan.fineCents, 1000);
  assert.equal((await w.me(reader.token)).balanceCents, 1000);
  const under = await lateReturn(w, w.person('Bit Late'), 30);
  assert.equal(under.fineCents, 750);
});

test('the ten dollar cap applies to each loan separately', async (t) => {
  const w = world(t);
  const reader = w.person('Two Late');
  const a = await w.checkout(reader.id, (await w.book({ title: 'A' })).id);
  const b = await w.checkout(reader.id, (await w.book({ title: 'B' })).id);
  w.clock.set('2026-03-16T15:00:00Z');
  w.clock.advanceDays(45);
  assert.equal((await w.checkin(b.id)).fineCents, 1000);
  w.clock.advanceDays(15);
  assert.equal((await w.checkin(a.id)).fineCents, 1000);
  assert.equal((await w.me(reader.token)).balanceCents, 2000);
});

test('loan history shows the capped fine', async (t) => {
  const w = world(t);
  const reader = w.person('History Late');
  await lateReturn(w, reader, 100);
  const loans = (await w.call('GET', '/me/loans', { token: reader.token })).body.loans;
  assert.equal(loans.length, 1);
  assert.equal(loans[0].fineCents, 1000);
});
