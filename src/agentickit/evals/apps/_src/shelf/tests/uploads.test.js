import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { PNG, setup } from './helpers.js';

test('members upload an avatar image', async (t) => {
  const s = setup(t);
  const res = await s.call('PUT', '/me/avatar', { token: s.memberToken, headers: { 'content-type': 'image/png' }, body: PNG });
  assert.equal(res.status, 200);
  assert.match(res.body.avatar, /^m_[0-9a-f]+-[0-9a-f]+\.png$/);
  const onDisk = path.join(s.config.uploadsDir, 'avatars', res.body.avatar);
  assert.deepEqual(fs.readFileSync(onDisk), PNG);
  const me = await s.call('GET', '/me', { token: s.memberToken });
  assert.equal(me.body.member.avatar, res.body.avatar);
});

test('a new avatar replaces the old file', async (t) => {
  const s = setup(t);
  const put = () => s.call('PUT', '/me/avatar', { token: s.memberToken, headers: { 'content-type': 'image/png' }, body: PNG });
  const first = (await put()).body.avatar;
  const second = (await put()).body.avatar;
  assert.notEqual(first, second);
  assert.deepEqual(fs.readdirSync(path.join(s.config.uploadsDir, 'avatars')), [second]);
});

test('uploads must really be images', async (t) => {
  const s = setup(t);
  const fake = await s.call('PUT', '/me/avatar', {
    token: s.memberToken,
    headers: { 'content-type': 'image/png' },
    body: Buffer.from('<script>alert(1)</script>'),
  });
  assert.equal(fake.status, 400);
  const svg = await s.call('PUT', '/me/avatar', { token: s.memberToken, headers: { 'content-type': 'image/svg+xml' }, body: '<svg/>' });
  assert.equal(svg.status, 415);
});

test('book covers are uploaded by librarians and served to members', async (t) => {
  const s = setup(t);
  const book = s.addBook();
  const put = await s.call('PUT', `/books/${book.id}/cover`, {
    token: s.librarianToken,
    headers: { 'content-type': 'image/png' },
    body: PNG,
  });
  assert.equal(put.status, 200);
  const get = await s.call('GET', `/books/${book.id}/cover`, { token: s.memberToken });
  assert.equal(get.status, 200);
  assert.equal(get.headers['content-type'], 'image/png');
  assert.deepEqual(get.raw, PNG);
  const missing = await s.call('GET', `/books/${s.addBook().id}/cover`, { token: s.memberToken });
  assert.equal(missing.status, 404);
});
