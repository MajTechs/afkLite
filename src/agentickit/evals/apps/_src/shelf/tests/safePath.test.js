import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { PathError, resolveInside } from '../src/util/safePath.js';

const root = path.resolve('/srv/shelf/uploads');

test('resolveInside resolves plain names inside the root', () => {
  assert.equal(resolveInside(root, 'a.png'), path.join(root, 'a.png'));
  assert.equal(resolveInside(root, 'covers/b.png'), path.join(root, 'covers', 'b.png'));
});

test('resolveInside rejects traversal', () => {
  assert.throws(() => resolveInside(root, '../secrets.json'), PathError);
  assert.throws(() => resolveInside(root, 'covers/../../x'), PathError);
  assert.throws(() => resolveInside(root, '..'), PathError);
});

test('resolveInside rejects absolute paths', () => {
  assert.throws(() => resolveInside(root, '/etc/passwd'), PathError);
  assert.throws(() => resolveInside(root, 'C:\\Windows\\win.ini'), PathError);
});

test('resolveInside rejects empty names and NUL bytes', () => {
  assert.throws(() => resolveInside(root, ''), PathError);
  assert.throws(() => resolveInside(root, '.'), PathError);
  assert.throws(() => resolveInside(root, 'a.png\0.txt'), PathError);
});
