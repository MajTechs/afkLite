import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const S = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'split.js')).href);
const BIN = path.join(process.env.REPO, 'bin', 'split.js');
function cli() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'split-'));
  const data = path.join(dir, 'book.json');
  return (...args) => { const r = spawnSync(process.execPath, [BIN, ...args, '--data', data], { cwd: dir, encoding: 'utf8' });
    return { code: r.status, err: r.stderr, lines: r.stdout.split('\n').filter(Boolean), out: r.stdout }; };
}
const code = (fn, c) => { try { fn(); } catch (e) { assert.equal(e.code, c); return; } assert.fail('no throw'); };

test('library: payments move balances, ids p1 p2', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B', 'C']);
  S.addExpense(b, 'G', { payer: 'A', amount: 300, description: 'x', date: '2026-10-01' });
  assert.deepEqual(S.addPayment(b, 'g', { from: 'b', to: 'A', amount: 100, date: '2026-10-02' }), { id: 'p1', date: '2026-10-02', from: 'B', to: 'A', amount: 100 });
  assert.deepEqual(S.balances(b, 'G'), { A: 100, B: 0, C: -100 });
  assert.equal(S.addPayment(b, 'G', { from: 'C', to: 'A', amount: 100, date: '2026-10-02' }).id, 'p2');
  assert.deepEqual(S.settle(b, 'G'), []);
  code(() => S.addPayment(b, 'G', { from: 'A', to: 'a', amount: 5 }), 'INVALID');
  code(() => S.addPayment(b, 'G', { from: 'A', to: 'Zed', amount: 5 }), 'NOT_FOUND');
  code(() => S.addPayment(b, 'G', { from: 'A', to: 'B', amount: -5 }), 'INVALID');
});
test('library: removeExpense, ids never reused', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B']);
  S.addExpense(b, 'G', { payer: 'A', amount: 200, description: 'x', date: '2026-10-01' });
  S.addExpense(b, 'G', { payer: 'B', amount: 50, description: 'y', date: '2026-10-01' });
  assert.equal(S.removeExpense(b, 'G', 'e2').id, 'e2');
  assert.deepEqual(S.balances(b, 'G'), { A: 100, B: -100 });
  code(() => S.removeExpense(b, 'G', 'e2'), 'NOT_FOUND');
  assert.equal(S.addExpense(b, 'G', { payer: 'B', amount: 50, description: 'z', date: '2026-10-01' }).id, 'e3');
});
test('library: history by date then creation order across kinds', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B']);
  S.addExpense(b, 'G', { payer: 'A', amount: 200, description: 'late', date: '2026-10-05' });
  S.addPayment(b, 'G', { from: 'B', to: 'A', amount: 50, date: '2026-10-03' });
  S.addExpense(b, 'G', { payer: 'B', amount: 80, description: 'same day', date: '2026-10-03' });
  S.addPayment(b, 'G', { from: 'A', to: 'B', amount: 10, date: '2026-10-05' });
  const h = S.history(b, 'G');
  assert.deepEqual(h.map((r) => [r.id, r.type]), [['p1', 'payment'], ['e2', 'expense'], ['e1', 'expense'], ['p2', 'payment']]);
});
test('cli: member add, pay, expense rm, history', () => {
  const run = cli();
  run('group', 'add', 'Trip', 'Asha', 'Ben');
  assert.deepEqual(run('member', 'add', 'trip', 'Chen').lines, ['Added Chen to Trip']);
  assert.equal(run('member', 'add', 'Trip', 'chen').code, 1);
  run('expense', 'add', 'Trip', '--payer', 'Asha', '--amount', '300', '--desc', 'Hotel', '--date', '2026-10-02');
  run('expense', 'add', 'Trip', '--payer', 'Ben', '--amount', '30', '--desc', 'Taxi', '--date', '2026-10-01');
  const p = run('pay', 'Trip', '--from', 'ben', '--to', 'asha', '--amount', '50.5', '--date', '2026-10-02');
  assert.equal(p.code, 0, p.err); assert.deepEqual(p.lines, ['Recorded p1: Ben paid Asha 50.50']);
  assert.deepEqual(run('history', 'Trip').lines, [
    '2026-10-01 e2 Ben paid 30.00 for Taxi',
    '2026-10-02 e1 Asha paid 300.00 for Hotel',
    '2026-10-02 p1 Ben paid Asha 50.50']);
  assert.deepEqual(run('expense', 'rm', 'Trip', 'e2').lines, ['Removed e2']);
  assert.equal(run('expense', 'rm', 'Trip', 'e2').code, 1);
  assert.deepEqual(run('balances', 'Trip').lines, ['Asha: +149.50', 'Ben: -49.50', 'Chen: -100.00']);
  assert.equal(run('pay', 'Trip', '--from', 'Ben', '--to', 'Ben', '--amount', '1').code, 1);
  assert.equal(run('pay', 'Trip', '--from', 'Ben', '--amount', '1').code, 2);
});
