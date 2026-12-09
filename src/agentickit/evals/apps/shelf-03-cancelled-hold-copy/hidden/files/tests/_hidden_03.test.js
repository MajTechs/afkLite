// Hidden acceptance tests for shelf-03-cancelled-hold-copy.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createApp } from '../src/app.js';
import { loadConfig } from '../src/config.js';
import { createLogger } from '../src/util/log.js';
import { execFile } from 'node:child_process';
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

const BIN = fileURLToPath(new URL('../bin/shelf.js', import.meta.url));

function runCli(dataDir, ...args) {
  return new Promise((resolve, reject) => {
    execFile(
      process.execPath,
      [BIN, ...args],
      { env: { ...process.env, SHELF_DATA_DIR: dataDir, SHELF_TOKEN_PEPPER: 'hidden-pepper' }, encoding: 'utf8' },
      (err, stdout, stderr) => (err ? reject(new Error(`${err.message}\n${stderr}`)) : resolve(stdout)),
    );
  });
}

async function queue(w, names) {
  const book = await w.book({ title: 'Popular' });
  const holder = w.person('Current Holder');
  const loan = await w.checkout(holder.id, book.id);
  const people = [];
  for (const name of names) {
    const p = w.person(name);
    const res = await w.call('POST', '/holds', { token: p.token, body: { bookId: book.id } });
    assert.equal(res.status, 201);
    p.hold = res.body.hold;
    people.push(p);
    w.clock.advanceDays(1);
  }
  await w.checkin(loan.id);
  return { book, people };
}

const holdsOf = async (w, p) => (await w.call('GET', '/me/holds', { token: p.token })).body.holds;

test('cancelling a ready hold passes the copy to the next member in line', async (t) => {
  const w = world(t);
  const { people: [first, second, third] } = await queue(w, ['First', 'Second', 'Third']);
  assert.equal((await holdsOf(w, first))[0].status, 'ready');
  const res = await w.call('DELETE', `/holds/${first.hold.id}`, { token: first.token });
  assert.equal(res.status, 200);
  const secondHolds = await holdsOf(w, second);
  assert.equal(secondHolds.length, 1);
  assert.equal(secondHolds[0].status, 'ready');
  const thirdHolds = await holdsOf(w, third);
  assert.equal(thirdHolds[0].status, 'waiting');
  assert.equal(thirdHolds[0].position, 1);
});

test('a copy released by a cancelled hold cannot be borrowed by a walk in', async (t) => {
  const w = world(t);
  const { book, people: [first, second] } = await queue(w, ['First', 'Second']);
  await w.call('DELETE', `/holds/${first.hold.id}`, { token: first.token });
  const copy = await w.copyOf(book.id);
  const walkIn = w.person('Walk In');
  const denied = await w.call('POST', '/loans', { token: w.lib.token, body: { memberId: walkIn.id, copyId: copy.id } });
  assert.equal(denied.status, 409);
  const ok = await w.call('POST', '/loans', { token: w.lib.token, body: { memberId: second.id, copyId: copy.id } });
  assert.equal(ok.status, 201);
});

test('an uncollected hold that expires passes the copy to the next member in line', async (t) => {
  const w = world(t, { start: '2020-01-06T15:00:00Z' });
  const { book, people: [first, second] } = await queue(w, ['First', 'Second']);
  assert.equal((await holdsOf(w, first))[0].status, 'ready');
  const out = await runCli(w.dataDir, 'expire-holds');
  assert.match(out, /expired 1 hold/);
  assert.deepEqual(await holdsOf(w, first), []);
  const secondHolds = await holdsOf(w, second);
  assert.equal(secondHolds[0].status, 'ready');
  const copy = await w.copyOf(book.id);
  assert.equal(copy.status, 'onhold');
});
