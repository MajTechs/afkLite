import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.js';

test('librarians list members sorted by name', async (t) => {
  const s = setup(t);
  s.addMember('Zed');
  s.addMember('Abe');
  const res = await s.call('GET', '/members', { token: s.librarianToken });
  assert.equal(res.status, 200);
  assert.deepEqual(res.body.items.map((m) => m.name), ['Abe', 'Lena Librarian', 'Max Member', 'Zed']);
  assert.ok(res.body.items.every((m) => m.passwordHash === undefined));
});

test('member list can be searched by name or email', async (t) => {
  const s = setup(t);
  s.addMember('Priya Shah', 'priya@library.test');
  const res = await s.call('GET', '/members?q=library.test', { token: s.librarianToken });
  assert.deepEqual(res.body.items.map((m) => m.name), ['Priya Shah']);
});

test('creating a member with an existing email is a conflict', async (t) => {
  const s = setup(t);
  const res = await s.call('POST', '/members', {
    token: s.librarianToken,
    body: { name: 'Max Again', email: 'MAX@example.org' },
  });
  assert.equal(res.status, 409);
});

test('suspending a member revokes their tokens', async (t) => {
  const s = setup(t);
  const res = await s.call('PATCH', `/members/${s.member.id}`, { token: s.librarianToken, body: { active: false } });
  assert.equal(res.status, 200);
  assert.equal((await s.call('GET', '/me', { token: s.memberToken })).status, 401);
});

test('GET /me never exposes the password hash', async (t) => {
  const s = setup(t);
  s.app.services.members.update(s.member.id, { password: 'long enough pw' });
  const res = await s.call('GET', '/me', { token: s.memberToken });
  assert.equal(res.body.member.email, 'max@example.org');
  assert.ok(!('passwordHash' in res.body.member));
});
