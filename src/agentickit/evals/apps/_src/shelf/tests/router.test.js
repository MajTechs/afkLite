import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRouter } from '../src/http/router.js';
import { requireRole } from '../src/http/auth.js';
import { buildRouter } from '../src/app.js';

const noop = async () => ({ status: 200 });

test('router extracts and decodes params', () => {
  const r = createRouter();
  r.get('/books/:id', requireRole('member'), noop);
  const m = r.match('GET', '/books/b_%61bc');
  assert.deepEqual(m.params, { id: 'b_abc' });
});

test('router reports allowed methods for a known path', () => {
  const r = createRouter();
  r.get('/books', requireRole('member'), noop);
  assert.deepEqual(r.match('DELETE', '/books'), { allowed: ['GET'] });
  assert.equal(r.match('GET', '/nope'), null);
});

test('routes without a role guard are rejected at registration', () => {
  const r = createRouter();
  assert.throws(() => r.get('/x', noop), /requireRole/);
});

test('every application route declares a role', () => {
  const router = buildRouter();
  assert.ok(router.routes.length > 10);
  for (const route of router.routes) {
    assert.ok(['public', 'member', 'librarian'].includes(route.role), `${route.method} ${route.pattern}`);
  }
});
