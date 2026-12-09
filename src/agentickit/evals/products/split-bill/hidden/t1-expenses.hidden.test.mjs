import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const S = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'split.js')).href);

const code = (fn, c) => { try { fn(); } catch (e) { assert.ok(e instanceof S.SplitError, `SplitError, got ${e}`); assert.ok(e instanceof Error); assert.equal(e.code, c); return; } assert.fail('no throw'); };
const book = () => { const b = S.newBook(); S.addGroup(b, 'Goa Trip', ['Asha', 'Ben', 'Chen']); return b; };
const exp = (b, o) => S.addExpense(b, 'goa trip', { payer: 'Asha', amount: 100, description: 'x', date: '2026-10-01', ...o });

test('groups: create, duplicates case-insensitive, members', () => {
  const b = S.newBook();
  assert.deepEqual(S.addGroup(b, '  Flat  ', ['Ann', ' Bo ']), { name: 'Flat', members: ['Ann', 'Bo'] });
  code(() => S.addGroup(b, 'FLAT', ['X']), 'DUPLICATE');
  code(() => S.addGroup(b, 'Other', ['Ann', 'ann']), 'DUPLICATE');
  code(() => S.addGroup(b, 'Other', []), 'INVALID');
  code(() => S.addGroup(b, '  ', ['A']), 'INVALID');
  assert.deepEqual(S.addMember(b, 'flat', 'Cy').members, ['Ann', 'Bo', 'Cy']);
  code(() => S.addMember(b, 'flat', 'BO'), 'DUPLICATE');
  code(() => S.addMember(b, 'nope', 'Z'), 'NOT_FOUND');
  assert.doesNotThrow(() => JSON.parse(JSON.stringify(b)));
});
test('equal split default and among, ids e1 e2', () => {
  const b = book();
  const e = exp(b, {});
  assert.deepEqual(e, { id: 'e1', date: '2026-10-01', description: 'x', payer: 'Asha', amount: 100, shares: { Asha: 34, Ben: 33, Chen: 33 } });
  const e2 = exp(b, { payer: 'ben', amount: 5, split: { type: 'equal', among: ['chen', 'Ben'] } });
  assert.equal(e2.id, 'e2'); assert.equal(e2.payer, 'Ben');
  assert.deepEqual(e2.shares, { Chen: 3, Ben: 2 });
  assert.deepEqual(Object.keys(e2.shares), ['Chen', 'Ben']);
});
test('exact split', () => {
  const b = book();
  assert.deepEqual(exp(b, { amount: 1000, split: { type: 'exact', values: { Ben: 600, Chen: 400 } } }).shares, { Ben: 600, Chen: 400 });
  code(() => exp(b, { amount: 1000, split: { type: 'exact', values: { Ben: 600, Chen: 300 } } }), 'INVALID');
});
test('percent split, largest remainder', () => {
  const b = book();
  assert.deepEqual(exp(b, { amount: 1000, split: { type: 'percent', values: { Asha: 33.33, Ben: 33.33, Chen: 33.34 } } }).shares, { Asha: 333, Ben: 333, Chen: 334 });
  assert.deepEqual(exp(b, { amount: 101, split: { type: 'percent', values: { Asha: 50, Ben: 50 } } }).shares, { Asha: 51, Ben: 50 });
  assert.deepEqual(exp(b, { amount: 7, split: { type: 'percent', values: { Chen: 10, Asha: 60, Ben: 30 } } }).shares, { Chen: 1, Asha: 4, Ben: 2 });
  code(() => exp(b, { split: { type: 'percent', values: { Asha: 50, Ben: 49.99 } } }), 'INVALID');
  code(() => exp(b, { split: { type: 'percent', values: { Asha: 50.005, Ben: 49.995 } } }), 'INVALID');
  code(() => exp(b, { split: { type: 'percent', values: { Asha: 100, Ben: 0 } } }), 'INVALID');
});
test('shares split', () => {
  const b = book();
  assert.deepEqual(exp(b, { amount: 1000, split: { type: 'shares', values: { Asha: 1, Ben: 2 } } }).shares, { Asha: 333, Ben: 667 });
  assert.deepEqual(exp(b, { amount: 10, split: { type: 'shares', values: { Asha: 1, Ben: 1, Chen: 1 } } }).shares, { Asha: 4, Ben: 3, Chen: 3 });
  assert.deepEqual(exp(b, { amount: 11, split: { type: 'shares', values: { Asha: 3, Ben: 3, Chen: 2 } } }).shares, { Asha: 4, Ben: 4, Chen: 3 });
  code(() => exp(b, { split: { type: 'shares', values: { Asha: 1.5 } } }), 'INVALID');
});
test('shares always sum to the amount', () => {
  const b = book();
  for (const [amount, values] of [[99999, { Asha: 7, Ben: 11, Chen: 13 }], [1, { Asha: 1, Ben: 1, Chen: 1 }], [12345, { Asha: 2, Ben: 5 }]]) {
    const e = exp(b, { amount, split: { type: 'shares', values } });
    assert.equal(Object.values(e.shares).reduce((x, y) => x + y, 0), amount);
  }
});
test('validation codes and no change on failure', () => {
  const b = book();
  code(() => exp(b, { payer: 'Zed' }), 'NOT_FOUND');
  code(() => S.addExpense(b, 'Nope', { payer: 'Asha', amount: 100, description: 'x' }), 'NOT_FOUND');
  code(() => exp(b, { amount: 0 }), 'INVALID');
  code(() => exp(b, { amount: 1.5 }), 'INVALID');
  code(() => exp(b, { description: '  ' }), 'INVALID');
  code(() => exp(b, { date: '2026-02-30' }), 'INVALID');
  code(() => exp(b, { split: { type: 'equal', among: ['Asha', 'asha'] } }), 'INVALID');
  code(() => exp(b, { split: { type: 'equal', among: ['Asha', 'Zed'] } }), 'NOT_FOUND');
  code(() => exp(b, { split: { type: 'thirds' } }), 'INVALID');
  assert.equal(exp(b, {}).id, 'e1', 'failed calls must not use ids');
});
test('default date is today (local)', () => {
  const b = book();
  const d = new Date(); const t = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  assert.equal(S.addExpense(b, 'Goa Trip', { payer: 'Asha', amount: 100, description: 'x' }).date, t);
});
