import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const G = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'gst.js')).href);

test('RATES', () => assert.deepEqual(G.RATES, [0, 0.25, 3, 5, 12, 18, 28]));
test('splitTax intra and inter', () => {
  assert.deepEqual(G.splitTax(10050, 18, true), { cgst: 905, sgst: 905, igst: 0 });
  assert.deepEqual(G.splitTax(10050, 18, false), { cgst: 0, sgst: 0, igst: 1809 });
  assert.deepEqual(G.splitTax(0, 28, true), { cgst: 0, sgst: 0, igst: 0 });
  assert.deepEqual(G.splitTax(100000, 0.25, false), { cgst: 0, sgst: 0, igst: 250 });
  assert.deepEqual(G.splitTax(333, 5, true), { cgst: 8, sgst: 8, igst: 0 });
});
test('splitTax rounds half up', () => {
  assert.deepEqual(G.splitTax(250, 12, false), { cgst: 0, sgst: 0, igst: 30 });
  assert.deepEqual(G.splitTax(25, 18, false), { cgst: 0, sgst: 0, igst: 5 });     // 4.5 -> 5
  assert.deepEqual(G.splitTax(50, 18, true), { cgst: 5, sgst: 5, igst: 0 });     // 4.5 -> 5 each
});
test('splitTax errors', () => {
  for (const r of [10, -5, '18', 2.5]) assert.throws(() => G.splitTax(100, r, true), RangeError, String(r));
  for (const t of [-1, 1.5, '100', NaN]) assert.throws(() => G.splitTax(t, 18, true), TypeError, String(t));
});
test('isStateCode', () => {
  for (const c of ['01', '27', '38', '97']) assert.equal(G.isStateCode(c), true, c);
  for (const c of ['00', '39', '96', '98', '7', '007', 27, null, 'AB']) assert.equal(G.isStateCode(c), false, String(c));
});
test('validateGstin accepts valid checksums', () => {
  for (const g of ['27AAPFU0939F1ZV', '29AAGCB7383J1Z4', '33AAACH7409R1Z8', '27AAACR5055K1Z7', '07AABCS1429B1ZW', '97AAAAA0000A1ZV'])
    assert.equal(G.validateGstin(g), true, g);
});
test('validateGstin rejects bad check characters and shapes', () => {
  for (const g of ['27AAPFU0939F1ZA', '29AAGCB7383J1Z5', '27aapfu0939f1zv', '27AAPFU0939F1YV', '27AAPF00939F1ZV',
    '99AAPFU0939F1ZV', '27AAPFU0939F0ZV', '27AAPFU0939F1Z', '27AAPFU0939F1ZVV', '', null, 27])
    assert.equal(G.validateGstin(g), false, String(g));
});
test('stateOfGstin', () => assert.equal(G.stateOfGstin('29AAGCB7383J1Z4'), '29'));
test('validateHsn', () => {
  for (const h of ['7318', '731815', '73181500', '998314']) assert.equal(G.validateHsn(h), true, h);
  for (const h of ['731', '73181', '7318150', '731815001', 'ABCD', 7318, '']) assert.equal(G.validateHsn(h), false, String(h));
});
