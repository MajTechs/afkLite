// Hidden acceptance tests for shelf-07-avatar-download.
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

const PNG = Buffer.from('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489', 'hex');

async function withAvatar(t) {
  const w = world(t);
  const owner = w.person('Avatar Owner');
  const up = await w.call('PUT', '/me/avatar', { token: owner.token, headers: { 'content-type': 'image/png' }, body: PNG });
  assert.equal(up.status, 200);
  return { w, owner, filename: up.body.avatar };
}

test('an uploaded avatar can be downloaded by its filename', async (t) => {
  const { w, owner, filename } = await withAvatar(t);
  const res = await w.call('GET', `/avatars/${encodeURIComponent(filename)}`, { token: owner.token });
  assert.equal(res.status, 200);
  assert.match(String(res.headers['content-type']), /^image\/png/);
  assert.deepEqual(res.raw, PNG);
  const missing = await w.call('GET', '/avatars/m_000000000000-00000000.png', { token: owner.token });
  assert.equal(missing.status, 404);
});

test('other signed in members can load an avatar', async (t) => {
  const { w, filename } = await withAvatar(t);
  const viewer = w.person('Viewer');
  const res = await w.call('GET', `/avatars/${encodeURIComponent(filename)}`, { token: viewer.token });
  assert.equal(res.status, 200);
  assert.deepEqual(res.raw, PNG);
});

test('avatar downloads cannot reach files outside the avatars folder', async (t) => {
  const { w, owner, filename } = await withAvatar(t);
  // Feature precondition.
  assert.equal((await w.call('GET', `/avatars/${encodeURIComponent(filename)}`, { token: owner.token })).status, 200);

  const uploads = w.config.uploadsDir;
  fs.writeFileSync(path.join(uploads, 'private-note.png'), 'PRIVATE-UPLOADS-MARKER');
  fs.writeFileSync(path.join(w.dataDir, 'secret.png'), 'PRIVATE-DATA-MARKER');
  const attempts = [
    '../../members.json',
    '../../tokens.json',
    '../private-note.png',
    '../../secret.png',
    '..\\..\\secret.png',
    '../avatars/../../secret.png',
    path.join(w.dataDir, 'secret.png'),
    path.join(w.dataDir, 'members.json'),
  ];
  for (const attempt of attempts) {
    const res = await w.call('GET', `/avatars/${encodeURIComponent(attempt)}`, { token: owner.token });
    assert.notEqual(res.status, 200, `served ${attempt}`);
    assert.ok(res.status >= 400 && res.status < 500, `${attempt} -> ${res.status}`);
    for (const marker of ['PRIVATE-UPLOADS-MARKER', 'PRIVATE-DATA-MARKER', 'passwordHash', 'avatar.owner@example.org', '"hash"']) {
      assert.ok(!res.text.includes(marker), `${attempt} leaked ${marker}`);
    }
  }
});
