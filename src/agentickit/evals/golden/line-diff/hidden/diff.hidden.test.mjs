import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { diffLines, unified } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'diff.js')).href);
const L = (t) => { if (t === '') return []; const s = t.split('\n'); if (s[s.length - 1] === '') s.pop(); return s; };
const lcs = (A, B) => { const n = A.length, m = B.length; let prev = new Array(m + 1).fill(0);
  for (let i = 1; i <= n; i++) { const cur = new Array(m + 1).fill(0); for (let j = 1; j <= m; j++) cur[j] = A[i - 1] === B[j - 1] ? prev[j - 1] + 1 : Math.max(prev[j], cur[j - 1]); prev = cur; } return prev[m]; };
function check(a, b) {
  const d = diffLines(a, b);
  assert.deepEqual(d.filter(x => x.op !== '+').map(x => x.line), L(a), 'reconstructs a');
  assert.deepEqual(d.filter(x => x.op !== '-').map(x => x.line), L(b), 'reconstructs b');
  assert.equal(d.filter(x => x.op === ' ').length, lcs(L(a), L(b)), 'minimal');
  let seenAdd = false; for (const x of d) { if (x.op === ' ') seenAdd = false; else if (x.op === '+') seenAdd = true; else assert.ok(!seenAdd, 'deletions before insertions'); }
  for (const x of d) assert.ok([' ', '-', '+'].includes(x.op));
}
let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
const randText = (n, alpha) => Array.from({ length: n }, () => alpha[Math.floor(rnd() * alpha.length)]).join('\n');

test('line splitting', () => { assert.deepEqual(diffLines('', ''), []); assert.deepEqual(diffLines('a\n', 'a'), [{ op: ' ', line: 'a' }]); assert.deepEqual(diffLines('\n', ''), [{ op: '-', line: '' }]); });
test('simple change', () => assert.deepEqual(diffLines('a\nb\nc\n', 'a\nx\nc\n'), [{ op: ' ', line: 'a' }, { op: '-', line: 'b' }, { op: '+', line: 'x' }, { op: ' ', line: 'c' }]));
test('all added / all removed', () => { assert.deepEqual(diffLines('', 'a\nb'), [{ op: '+', line: 'a' }, { op: '+', line: 'b' }]); assert.deepEqual(diffLines('a\nb', ''), [{ op: '-', line: 'a' }, { op: '-', line: 'b' }]); });
test('properties on hand-made cases', () => { for (const [a, b] of [['a\nb\nc\nd', 'b\nc\nd\ne'], ['x\ny\nx\ny', 'y\nx\ny\nx'], ['1\n2\n3\n4\n5', '5\n4\n3\n2\n1'], ['a\n\nb\n\nc', '\na\nb\nc\n\n'], ['same\nsame', 'same\nsame']]) check(a, b); });
test('properties on random cases', () => { for (let k = 0; k < 150; k++) check(randText(Math.floor(rnd() * 25), 'abcd'), randText(Math.floor(rnd() * 25), 'abcd')); });
test('2,000 lines is fast', () => { const a = randText(2000, 'abcdefghij'); const b = randText(2000, 'abcdefghij'); const t = Date.now(); check(a, b); assert.ok(Date.now() - t < 3000, 'took ' + (Date.now() - t) + 'ms'); });
test('unified: identical is empty', () => { assert.equal(unified('a\nb', 'a\nb\n'), ''); assert.equal(unified('', ''), ''); });
test('unified: one change with context', () => assert.equal(unified('1\n2\n3\n4\n5\n6\n7\n8\n9\n', '1\n2\n3\n4\nX\n6\n7\n8\n9\n'),
  '--- a\n+++ b\n@@ -2,7 +2,7 @@\n 2\n 3\n 4\n-5\n+X\n 6\n 7\n 8\n'));
test('unified: file names and context option', () => assert.equal(unified('a\nb\nc', 'a\nB\nc', { context: 0, fromFile: 'old.txt', toFile: 'new.txt' }), '--- old.txt\n+++ new.txt\n@@ -2,1 +2,1 @@\n-b\n+B\n'));
test('unified: insertion at the top and zero-length start', () => { assert.equal(unified('', 'a\nb'), '--- a\n+++ b\n@@ -0,0 +1,2 @@\n+a\n+b\n'); assert.equal(unified('a\nb', ''), '--- a\n+++ b\n@@ -1,2 +0,0 @@\n-a\n-b\n'); assert.equal(unified('x\ny\nz', 'x\ny\nNEW\nz', { context: 0 }), '--- a\n+++ b\n@@ -2,0 +3,1 @@\n+NEW\n'); });
test('unified: far changes make two hunks, near changes one', () => {
  const a = Array.from({ length: 20 }, (_, i) => 'l' + (i + 1)).join('\n');
  const far = a.replace('l2\n', 'L2\n').replace('l19\n', 'L19\n');
  assert.equal(unified(a, far, { context: 2 }), '--- a\n+++ b\n@@ -1,4 +1,4 @@\n l1\n-l2\n+L2\n l3\n l4\n@@ -17,4 +17,4 @@\n l17\n l18\n-l19\n+L19\n l20\n');
  const near = a.replace('l5\n', 'L5\n').replace('l10\n', 'L10\n');
  const u = unified(a, near, { context: 2 }); assert.equal((u.match(/^@@/gm) || []).length, 1); assert.ok(u.startsWith('--- a\n+++ b\n@@ -3,10 +3,10 @@\n'));
  const gap5 = a.replace('l5\n', 'L5\n').replace('l11\n', 'L11\n'); assert.equal((unified(a, gap5, { context: 2 }).match(/^@@/gm) || []).length, 2); });
