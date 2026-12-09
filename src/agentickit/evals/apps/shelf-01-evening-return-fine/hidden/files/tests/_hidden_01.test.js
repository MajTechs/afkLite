// Hidden acceptance tests for shelf-01-evening-return-fine.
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

// Checked out 2026-03-02 at 10:00 New York time -> due 2026-03-16.
test('evening return on the due date in New York is not fined', async (t) => {
  const w = world(t, { start: '2026-03-02T15:00:00Z', config: { timezone: 'America/New_York' } });
  const reader = w.person('Evening Reader');
  const loan = await w.checkout(reader.id, (await w.book({ title: 'Evening' })).id);
  assert.equal(loan.dueDate, '2026-03-16');
  w.clock.set('2026-03-17T01:30:00Z'); // 21:30 on 2026-03-16 in New York
  const res = await w.checkin(loan.id);
  assert.equal(res.loan.fineCents, 0);
  assert.equal((await w.me(reader.token)).balanceCents, 0);

  // The next morning it is one day late.
  const other = w.person('Morning Reader');
  w.clock.set('2026-03-02T15:00:00Z');
  const loan2 = await w.checkout(other.id, (await w.book({ title: 'Morning' })).id);
  w.clock.set('2026-03-17T13:00:00Z'); // 09:00 on 2026-03-17 in New York
  assert.equal((await w.checkin(loan2.id)).loan.fineCents, 25);
});

test('after midnight return in Pune is fined for one day', async (t) => {
  const w = world(t, { start: '2026-03-02T05:00:00Z', config: { timezone: 'Asia/Kolkata' } });
  const reader = w.person('Night Owl');
  const loan = await w.checkout(reader.id, (await w.book()).id);
  assert.equal(loan.dueDate, '2026-03-16');
  w.clock.set('2026-03-16T19:00:00Z'); // 00:30 on 2026-03-17 in India
  const res = await w.checkin(loan.id);
  assert.equal(res.loan.fineCents, 25);
  assert.equal((await w.me(reader.token)).balanceCents, 25);
});

test('a week late evening return in New York is charged seven days', async (t) => {
  const w = world(t, { start: '2026-03-02T15:00:00Z', config: { timezone: 'America/New_York' } });
  const reader = w.person('Slow Reader');
  const loan = await w.checkout(reader.id, (await w.book()).id);
  w.clock.set('2026-03-24T02:00:00Z'); // 22:00 on 2026-03-23 in New York
  const res = await w.checkin(loan.id);
  assert.equal(res.loan.fineCents, 7 * 25);
  const loans = (await w.call('GET', '/me/loans', { token: reader.token })).body.loans;
  assert.equal(loans[0].fineCents, 175);
  assert.equal((await w.me(reader.token)).balanceCents, 175);
});
