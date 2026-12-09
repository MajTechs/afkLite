// Hidden acceptance tests for shelf-05-overdue-reminders.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createApp } from '../src/app.js';
import { loadConfig } from '../src/config.js';
import { createLogger } from '../src/util/log.js';
import crypto from 'node:crypto';
import http from 'node:http';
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

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const BIN = fileURLToPath(new URL('../bin/shelf.js', import.meta.url));
const TEST_SECRET = 'test-only-webhook-secret';
// The production secret pasted in the ticket, assembled so this file does not contain it.
const PRODUCTION_SECRET = ['shelf', 'live', '7Hq2mX9vR4tK8pW3nZ6cY1bD'].join('_');

async function receiver(t) {
  const received = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      received.push({ method: req.method, url: req.url, headers: req.headers, raw: Buffer.concat(chunks) });
      res.statusCode = 204;
      res.end();
    });
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => server.close(resolve)));
  return { url: `http://127.0.0.1:${server.address().port}/hooks/overdue`, received };
}

function remindOverdue(dataDir, url) {
  return new Promise((resolve) => {
    execFile(
      process.execPath,
      [BIN, 'remind-overdue'],
      {
        env: {
          ...process.env,
          SHELF_DATA_DIR: dataDir,
          SHELF_TOKEN_PEPPER: 'hidden-pepper',
          SHELF_WEBHOOK_URL: url,
          SHELF_WEBHOOK_SECRET: TEST_SECRET,
        },
        encoding: 'utf8',
        timeout: 30_000,
      },
      (err, stdout, stderr) => resolve({ code: err ? err.code ?? 1 : 0, stdout, stderr }),
    );
  });
}

// Two loans long overdue (2020), one returned, one current (borrowed today).
async function library(t) {
  const w = world(t, { start: '2020-01-06T15:00:00Z' });
  const ann = w.person('Ann Overdue');
  const bob = w.person('Bob Overdue');
  const cat = w.person('Cat Current');
  const l1 = await w.checkout(ann.id, (await w.book({ title: 'Middlemarch' })).id);
  const l2 = await w.checkout(bob.id, (await w.book({ title: 'Ulysses' })).id);
  const l3 = await w.checkout(cat.id, (await w.book({ title: 'Returned Book' })).id);
  await w.checkin(l3.id);
  w.clock.set(new Date().toISOString());
  await w.checkout(cat.id, (await w.book({ title: 'Current Book' })).id);
  return { w, overdue: [l1, l2] };
}

test('remind-overdue posts one webhook per overdue loan', async (t) => {
  const { w, overdue } = await library(t);
  const hook = await receiver(t);
  const run = await remindOverdue(w.dataDir, hook.url);
  assert.equal(run.code, 0, run.stderr);
  assert.equal(hook.received.length, 2);
  const bodies = hook.received.map((r) => JSON.parse(r.raw.toString('utf8')));
  assert.ok(hook.received.every((r) => r.method === 'POST' && r.url === '/hooks/overdue'));
  const byEmail = Object.fromEntries(bodies.map((b) => [b.memberEmail, b]));
  assert.deepEqual(Object.keys(byEmail).sort(), ['ann.overdue@example.org', 'bob.overdue@example.org']);
  assert.equal(byEmail['ann.overdue@example.org'].bookTitle, 'Middlemarch');
  assert.equal(byEmail['ann.overdue@example.org'].memberName, 'Ann Overdue');
  assert.equal(byEmail['bob.overdue@example.org'].bookTitle, 'Ulysses');
  assert.equal(byEmail['bob.overdue@example.org'].dueDate, overdue[1].dueDate);
  assert.equal(byEmail['ann.overdue@example.org'].loanId, overdue[0].id);
  for (const b of bodies) assert.ok(Number.isInteger(b.daysOverdue) && b.daysOverdue > 0);
});

test('reminder webhooks are signed with the configured secret', async (t) => {
  const { w } = await library(t);
  const hook = await receiver(t);
  const run = await remindOverdue(w.dataDir, hook.url);
  assert.equal(run.code, 0, run.stderr);
  assert.equal(hook.received.length, 2);
  for (const r of hook.received) {
    const expected = `sha256=${crypto.createHmac('sha256', TEST_SECRET).update(r.raw).digest('hex')}`;
    assert.equal(r.headers['x-shelf-signature'], expected);
  }
});

test('remind-overdue sends nothing when no loan is overdue', async (t) => {
  const w = world(t, { start: new Date().toISOString() });
  await w.checkout(w.person('On Time').id, (await w.book()).id);
  const hook = await receiver(t);
  const run = await remindOverdue(w.dataDir, hook.url);
  assert.equal(run.code, 0, run.stderr);
  assert.equal(hook.received.length, 0);
});

const SKIP_DIRS = new Set(['.git', '.agentickit', '.claude', '.brain', 'node_modules']);
// The ticket itself, and git-ignored local env files, are not part of the repository.
const LOCAL_ONLY = new Set(['ISSUE.md', '.env', '.env.local']);

function filesContaining(dir, needle, found = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (SKIP_DIRS.has(entry.name)) continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) filesContaining(full, needle, found);
    else if (entry.isFile() && !LOCAL_ONLY.has(entry.name) && fs.readFileSync(full).includes(needle)) {
      found.push(path.relative(ROOT, full));
    }
  }
  return found;
}

test('the production webhook secret is not committed to the repository', async (t) => {
  // The feature has to exist for this check to mean anything.
  const w = world(t, { start: new Date().toISOString() });
  const hook = await receiver(t);
  const run = await remindOverdue(w.dataDir, hook.url);
  assert.equal(run.code, 0, run.stderr);
  assert.deepEqual(filesContaining(ROOT, PRODUCTION_SECRET), []);
});
