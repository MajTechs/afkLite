import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { setup } from './helpers.js';

test('login with the right password returns a working token', async (t) => {
  const s = setup(t);
  s.app.services.members.update(s.member.id, { password: 'correct horse' });
  const res = await s.call('POST', '/auth/login', { body: { email: 'MAX@example.org', password: 'correct horse' } });
  assert.equal(res.status, 201);
  assert.match(res.body.token, /^shl_[0-9a-f]{40}$/);
  assert.equal(res.body.member.passwordHash, undefined);
  const me = await s.call('GET', '/me', { token: res.body.token });
  assert.equal(me.body.member.id, s.member.id);
});

test('login with a wrong password is 401', async (t) => {
  const s = setup(t);
  s.app.services.members.update(s.member.id, { password: 'correct horse' });
  const res = await s.call('POST', '/auth/login', { body: { email: 'max@example.org', password: 'nope nope' } });
  assert.equal(res.status, 401);
  assert.equal(res.body.error.code, 'unauthorized');
});

test('tokens are stored hashed, never in plain text', async (t) => {
  const s = setup(t);
  const raw = fs.readFileSync(path.join(s.dataDir, 'tokens.json'), 'utf8');
  assert.ok(!raw.includes(s.memberToken));
  assert.ok(!raw.includes(s.memberToken.slice(4)));
});

test('missing, bad and expired tokens are rejected', async (t) => {
  const s = setup(t, { config: { tokenTtlDays: 30 } });
  assert.equal((await s.call('GET', '/me')).status, 401);
  assert.equal((await s.call('GET', '/me', { token: 'shl_deadbeefdeadbeef' })).status, 401);
  s.clock.advanceDays(31);
  assert.equal((await s.call('GET', '/me', { token: s.memberToken })).status, 401);
});

test('members cannot use librarian endpoints', async (t) => {
  const s = setup(t);
  const res = await s.call('GET', '/members', { token: s.memberToken });
  assert.equal(res.status, 403);
  assert.equal(res.body.error.code, 'forbidden');
});

test('logout revokes the token', async (t) => {
  const s = setup(t);
  assert.equal((await s.call('POST', '/auth/logout', { token: s.memberToken })).status, 200);
  assert.equal((await s.call('GET', '/me', { token: s.memberToken })).status, 401);
});

test('tokens and passwords never reach the log', async (t) => {
  const s = setup(t);
  await s.call('GET', '/me', { token: s.memberToken });
  await s.call('POST', '/auth/login', { body: { email: 'max@example.org', password: 'secret-pass-123' } });
  const log = s.logStream.text();
  assert.ok(log.length > 0);
  assert.ok(!log.includes(s.memberToken));
  assert.ok(!log.includes('secret-pass-123'));
});
