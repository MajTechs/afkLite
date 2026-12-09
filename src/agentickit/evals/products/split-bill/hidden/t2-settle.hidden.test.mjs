import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const S = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'split.js')).href);

// minimum number of transfers = non-zero balances − max number of disjoint zero-sum groups
function optimum(bal) {
  const v = Object.values(bal).filter((x) => x !== 0); const n = v.length; const N = 1 << n;
  const sum = new Array(N).fill(0), dp = new Array(N).fill(0);
  for (let m = 1; m < N; m++) { const l = 31 - Math.clz32(m & -m); sum[m] = sum[m ^ (1 << l)] + v[l]; }
  for (let m = 1; m < N; m++) { let b = 0; for (let i = 0; i < n; i++) if (m >> i & 1) b = Math.max(b, dp[m ^ (1 << i)]); dp[m] = b + (sum[m] === 0 ? 1 : 0); }
  return n - dp[N - 1];
}
function check(b, g) {
  const bal = S.balances(b, g);
  const t = S.settle(b, g);
  const left = { ...bal };
  for (const x of t) {
    assert.ok(Number.isSafeInteger(x.amount) && x.amount > 0, 'positive integer amounts');
    assert.ok(x.from in left && x.to in left && x.from !== x.to, 'members');
    left[x.from] += x.amount; left[x.to] -= x.amount;
  }
  assert.ok(Object.values(left).every((v) => v === 0), 'settles every balance: ' + JSON.stringify(left));
  assert.equal(t.length, optimum(bal), 'fewest transfers');
  return t;
}

test('balances: payer +amount, members −share, member order, sums to 0', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['Asha', 'Ben', 'Chen', 'Dev']);
  S.addExpense(b, 'G', { payer: 'Asha', amount: 900, description: 'a', date: '2026-10-01' });
  S.addExpense(b, 'G', { payer: 'Ben', amount: 300, description: 'b', date: '2026-10-01', split: { type: 'equal', among: ['Ben', 'Chen'] } });
  const bal = S.balances(b, 'g');
  assert.deepEqual(bal, { Asha: 675, Ben: -75, Chen: -375, Dev: -225 });
  assert.deepEqual(Object.keys(bal), ['Asha', 'Ben', 'Chen', 'Dev']);
});
test('balances include members with nothing and are never -0', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B']);
  const bal = S.balances(b, 'G');
  assert.deepEqual(bal, { A: 0, B: 0 }); assert.ok(!Object.is(bal.A, -0));
  assert.deepEqual(S.settle(b, 'G'), []);
});
test('settle simple', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B', 'C']);
  S.addExpense(b, 'G', { payer: 'A', amount: 300, description: 'x', date: '2026-10-01' });
  const t = check(b, 'G');
  assert.equal(t.length, 2);
  assert.ok(t.every((x) => x.to === 'A' && x.amount === 100));
});
test('settle beats greedy matching', () => {
  // balances A+8 B−2 C−8 D+5 E+7 F−10 (×100): greedy needs 5 transfers, 4 is enough
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B', 'C', 'D', 'E', 'F']);
  S.addExpense(b, 'G', { payer: 'A', amount: 800, description: 'x', date: '2026-10-01', split: { type: 'exact', values: { C: 800 } } });
  S.addExpense(b, 'G', { payer: 'D', amount: 500, description: 'x', date: '2026-10-01', split: { type: 'exact', values: { B: 200, F: 300 } } });
  S.addExpense(b, 'G', { payer: 'E', amount: 700, description: 'x', date: '2026-10-01', split: { type: 'exact', values: { F: 700 } } });
  assert.equal(check(b, 'G').length, 4);
});
test('settle: pairs that cancel are settled directly', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B', 'C', 'D', 'E', 'F']);
  const pairs = [['A', 'B', 1700], ['C', 'D', 2300], ['E', 'F', 4100]];
  for (const [p, q, a] of pairs) S.addExpense(b, 'G', { payer: p, amount: a, description: 'x', date: '2026-10-01', split: { type: 'exact', values: { [q]: a } } });
  assert.equal(check(b, 'G').length, 3);
});
test('settle random groups up to 12 members, fast', { timeout: 20000 }, () => {
  let seed = 42; const rnd = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  for (let round = 0; round < 25; round++) {
    const n = 4 + (round % 9);
    const names = Array.from({ length: n }, (_, i) => `M${i}`);
    const b = S.newBook(); S.addGroup(b, 'G', names);
    for (let k = 0; k < 2 + rnd(6); k++) {
      const payer = names[rnd(n)];
      const among = names.filter(() => rnd(2)); if (!among.length) among.push(names[0]);
      S.addExpense(b, 'G', { payer, amount: 100 * (1 + rnd(9)), description: 'x', date: '2026-10-01', split: { type: 'equal', among } });
    }
    const t0 = Date.now(); check(b, 'G'); assert.ok(Date.now() - t0 < 1500, `slow settle for ${n} members`);
  }
});
test('settle does not record anything', () => {
  const b = S.newBook(); S.addGroup(b, 'G', ['A', 'B']);
  S.addExpense(b, 'G', { payer: 'A', amount: 100, description: 'x', date: '2026-10-01' });
  const before = JSON.stringify(b); S.settle(b, 'G'); assert.equal(JSON.stringify(b), before);
});
