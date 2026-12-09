import { test } from 'node:test';
import assert from 'node:assert/strict';
import { HttpError, conflict, publicError } from '../src/http/errors.js';
import { PathError } from '../src/util/safePath.js';
import { setup } from './helpers.js';

test('HttpErrors keep their status, code and message', () => {
  const { status, body } = publicError(conflict('copy is onloan', { copyId: 'c_1' }));
  assert.equal(status, 409);
  assert.deepEqual(body, { error: { code: 'conflict', message: 'copy is onloan', details: { copyId: 'c_1' } } });
});

test('unexpected errors become a generic 500', () => {
  const { status, body } = publicError(new TypeError("Cannot read properties of undefined (reading 'id')"));
  assert.equal(status, 500);
  assert.deepEqual(body, { error: { code: 'internal', message: 'Internal server error' } });
  assert.equal(publicError(new PathError('path escapes its directory')).status, 400);
  assert.ok(new HttpError(418, 'teapot', 'x').expose);
});

test('unknown routes and wrong methods', async (t) => {
  const s = setup(t);
  assert.equal((await s.call('GET', '/nope', { token: s.memberToken })).status, 404);
  assert.equal((await s.call('DELETE', '/books', { token: s.memberToken })).status, 405);
  const bad = await s.call('POST', '/books', {
    token: s.librarianToken,
    headers: { 'content-type': 'application/json' },
    body: '{"title": ',
  });
  assert.equal(bad.status, 400);
});
