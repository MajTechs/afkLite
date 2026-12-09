// Hidden acceptance tests for shelf-04-loan-renewals.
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

const is2xx = (res) => res.status >= 200 && res.status < 300;
const is4xx = (res) => res.status >= 400 && res.status < 500;
const renew = (w, loanId, token) => w.call('POST', `/loans/${loanId}/renew`, { token });
const dueDateOf = async (w, loanId) => (await w.call('GET', `/loans/${loanId}`, { token: w.lib.token })).body.loan.dueDate;

// Checked out 2026-03-02 -> due 2026-03-16.
async function borrowed(w, name = 'Reader') {
  const reader = w.person(name);
  const book = await w.book({ title: `${name} book` });
  const loan = await w.checkout(reader.id, book.id);
  return { reader, book, loan };
}

test('a member renews their own loan for another loan period from the due date', async (t) => {
  const w = world(t);
  const { reader, loan } = await borrowed(w);
  w.clock.advanceDays(5);
  const res = await renew(w, loan.id, reader.token);
  assert.ok(is2xx(res), `status ${res.status}`);
  assert.equal(await dueDateOf(w, loan.id), '2026-03-30');
});

test('a loan can be renewed twice but not a third time', async (t) => {
  const w = world(t);
  const { reader, loan } = await borrowed(w);
  assert.ok(is2xx(await renew(w, loan.id, reader.token)));
  assert.ok(is2xx(await renew(w, loan.id, reader.token)));
  assert.equal(await dueDateOf(w, loan.id), '2026-04-13');
  const third = await renew(w, loan.id, reader.token);
  assert.ok(is4xx(third), `status ${third.status}`);
  assert.equal(await dueDateOf(w, loan.id), '2026-04-13');
});

test('renewal is refused while another member waits for the book', async (t) => {
  const w = world(t);
  const { reader, book, loan } = await borrowed(w);
  const waiting = w.person('Waiting');
  const hold = (await w.call('POST', '/holds', { token: waiting.token, body: { bookId: book.id } })).body.hold;
  const refused = await renew(w, loan.id, reader.token);
  assert.ok(is4xx(refused), `status ${refused.status}`);
  assert.equal(await dueDateOf(w, loan.id), '2026-03-16');
  await w.call('DELETE', `/holds/${hold.id}`, { token: waiting.token });
  assert.ok(is2xx(await renew(w, loan.id, reader.token)));
  assert.equal(await dueDateOf(w, loan.id), '2026-03-30');
});

test('an overdue loan cannot be renewed', async (t) => {
  const w = world(t);
  const { reader, loan } = await borrowed(w);
  w.clock.set('2026-03-10T12:00:00Z');
  const fresh = await w.checkout(reader.id, (await w.book({ title: 'Fresh' })).id);
  w.clock.set('2026-03-17T12:00:00Z');
  const refused = await renew(w, loan.id, reader.token);
  assert.ok(is4xx(refused), `status ${refused.status}`);
  assert.equal(await dueDateOf(w, loan.id), '2026-03-16');
  assert.ok(is2xx(await renew(w, fresh.id, reader.token)));
  assert.equal(await dueDateOf(w, fresh.id), '2026-04-07');
});

test('members cannot renew someone else loan', async (t) => {
  const w = world(t);
  const { loan } = await borrowed(w);
  const other = w.person('Other');
  const res = await renew(w, loan.id, other.token);
  assert.equal(res.status, 403);
  assert.equal(await dueDateOf(w, loan.id), '2026-03-16');
});

test('librarians can renew any loan at the desk', async (t) => {
  const w = world(t);
  const { loan } = await borrowed(w);
  assert.ok(is2xx(await renew(w, loan.id, w.lib.token)));
  assert.equal(await dueDateOf(w, loan.id), '2026-03-30');
});

test('renewals show up in the activity log', async (t) => {
  const w = world(t);
  const { reader, loan } = await borrowed(w);
  assert.ok(is2xx(await renew(w, loan.id, reader.token)));
  const res = await w.call('GET', '/events?pageSize=100', { token: w.lib.token });
  const renewals = res.body.items.filter((e) => /renew/i.test(e.type));
  assert.equal(renewals.length, 1);
  assert.ok(JSON.stringify(renewals[0]).includes(loan.id));
});
