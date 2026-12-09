import { test } from 'node:test';
import assert from 'node:assert/strict';
import { REDACTED, redact } from '../src/util/redact.js';

test('redact masks sensitive keys at any depth', () => {
  const out = redact({ user: 'a', password: 'hunter22', nested: { Authorization: 'Bearer abc', ok: 1 } });
  assert.deepEqual(out, { user: 'a', password: REDACTED, nested: { Authorization: REDACTED, ok: 1 } });
});

test('redact removes tokens embedded in strings', () => {
  const out = redact({ msg: 'used shl_0123456789abcdef0123 and Bearer xyz.123' });
  assert.ok(!out.msg.includes('shl_0123456789abcdef0123'));
  assert.ok(!out.msg.includes('xyz.123'));
});

test('redact copes with cycles and errors', () => {
  const a = { name: 'a' };
  a.self = a;
  assert.equal(redact(a).self, '[circular]');
  assert.deepEqual(redact(new Error('boom shl_aaaaaaaaaaaa')), { name: 'Error', message: `boom ${REDACTED}` });
});
