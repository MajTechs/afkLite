import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { buildInvoice, InvoiceError } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'invoice.js')).href);

const MH = '27AAPFU0939F1ZV', KA = '29AAGCB7383J1Z4', MH2 = '27AAACR5055K1Z7';
const base = (o = {}) => ({ date: '2026-10-27', supplier: { name: 'Acme Traders', gstin: MH },
  buyer: { name: 'Bharat Stores', gstin: KA }, items: [{ description: 'Steel bolts', hsn: '7318', qty: 10, unitPrice: 1250, rate: 18 }], ...o });
const fields = (fn) => { try { fn(); } catch (e) { assert.ok(e instanceof InvoiceError, 'InvoiceError'); assert.ok(e instanceof Error); return e.errors.map((x) => x.field); } assert.fail('no throw'); };

test('spec example (inter-state)', () => {
  const i = buildInvoice(base());
  assert.equal(i.supplierState, '27'); assert.equal(i.placeOfSupply, '29'); assert.equal(i.intraState, false);
  const l = i.lines[0];
  assert.equal(l.gross, 12500); assert.equal(l.taxable, 12500); assert.equal(l.igst, 2250); assert.equal(l.cgst, 0); assert.equal(l.total, 14750); assert.equal(l.discount, 0);
  assert.deepEqual(i.totals, { taxable: 12500, cgst: 0, sgst: 0, igst: 2250, tax: 2250, total: 14750, roundOff: 50, grandTotal: 14800 });
  assert.equal(i.amountInWords, 'Rupees One Hundred Forty Eight Only');
});
test('intra-state split, discount, rounding down', () => {
  const i = buildInvoice(base({ buyer: { name: 'Local', gstin: MH2 }, items: [
    { description: 'A', hsn: '7318', qty: 3, unitPrice: 3333, discount: 99, rate: 18 },
    { description: 'B', hsn: '998314', qty: 1, unitPrice: 1001, rate: 5 }] }));
  assert.equal(i.intraState, true);
  assert.deepEqual([i.lines[0].gross, i.lines[0].taxable, i.lines[0].cgst, i.lines[0].sgst, i.lines[0].igst], [9999, 9900, 891, 891, 0]);
  assert.deepEqual([i.lines[1].cgst, i.lines[1].sgst], [25, 25]);
  assert.deepEqual(i.totals, { taxable: 10901, cgst: 916, sgst: 916, igst: 0, tax: 1832, total: 12733, roundOff: -33, grandTotal: 12700 });
  assert.equal(i.amountInWords, 'Rupees One Hundred Twenty Seven Only');
});
test('place of supply: explicit, then buyer GSTIN, then stateCode', () => {
  assert.equal(buildInvoice(base({ placeOfSupply: '27' })).intraState, true);
  assert.equal(buildInvoice(base({ buyer: { name: 'X', gstin: KA, stateCode: '27' } })).placeOfSupply, '29');
  const c = buildInvoice(base({ buyer: { name: 'Walk-in', stateCode: '27' } }));
  assert.equal(c.placeOfSupply, '27'); assert.equal(c.intraState, true);
  assert.deepEqual(fields(() => buildInvoice(base({ buyer: { name: 'Walk-in' } }))), ['placeOfSupply']);
});
test('HSN summary groups by hsn and rate, sorted', () => {
  const i = buildInvoice(base({ items: [
    { description: 'a', hsn: '8471', qty: 1, unitPrice: 10000, rate: 18 },
    { description: 'b', hsn: '7318', qty: 2, unitPrice: 500, rate: 18 },
    { description: 'c', hsn: '8471', qty: 3, unitPrice: 1000, rate: 12 },
    { description: 'd', hsn: '7318', qty: 4, unitPrice: 250, rate: 18 }] }));
  assert.deepEqual(i.hsnSummary, [
    { hsn: '7318', rate: 18, qty: 6, taxable: 2000, cgst: 0, sgst: 0, igst: 360 },
    { hsn: '8471', rate: 12, qty: 3, taxable: 3000, cgst: 0, sgst: 0, igst: 360 },
    { hsn: '8471', rate: 18, qty: 1, taxable: 10000, cgst: 0, sgst: 0, igst: 1800 }]);
});
test('round-off half up to the rupee', () => {
  const r = (unitPrice, rate) => buildInvoice(base({ items: [{ description: 'x', hsn: '7318', qty: 1, unitPrice, rate }] })).totals;
  assert.deepEqual([r(150, 0).grandTotal, r(150, 0).roundOff], [200, 50]);
  assert.deepEqual([r(149, 0).grandTotal, r(149, 0).roundOff], [100, -49]);
  assert.deepEqual([r(0, 0).grandTotal, r(0, 0).roundOff], [0, 0]);
});
test('amount in words, Indian system', () => {
  const w = (rupees) => buildInvoice(base({ items: [{ description: 'x', hsn: '7318', qty: 1, unitPrice: rupees * 100, rate: 0 }] })).amountInWords;
  assert.equal(w(0), 'Rupees Zero Only');
  assert.equal(w(21), 'Rupees Twenty One Only');
  assert.equal(w(1000), 'Rupees One Thousand Only');
  assert.equal(w(19019), 'Rupees Nineteen Thousand Nineteen Only');
  assert.equal(w(123456), 'Rupees One Lakh Twenty Three Thousand Four Hundred Fifty Six Only');
  assert.equal(w(100500000), 'Rupees Ten Crore Five Lakh Only');
  assert.equal(w(1250000000), 'Rupees One Hundred Twenty Five Crore Only');
  assert.equal(w(999999999), 'Rupees Ninety Nine Crore Ninety Nine Lakh Ninety Nine Thousand Nine Hundred Ninety Nine Only');
});
test('all validation errors at once, with paths', () => {
  const f = fields(() => buildInvoice({ date: '2026-02-30', supplier: { name: ' ', gstin: '27AAPFU0939F1ZA' },
    buyer: { name: 'B', gstin: 'nope', stateCode: '99' }, placeOfSupply: '00',
    items: [{ description: 'ok', hsn: '7318', qty: 1, unitPrice: 100, rate: 18 },
      { description: '', hsn: '731', qty: 0, unitPrice: -1, rate: 10 },
      { description: 'd', hsn: '7318', qty: 2, unitPrice: 100, discount: 201, rate: 5 }] }));
  for (const k of ['date', 'supplier.name', 'supplier.gstin', 'buyer.gstin', 'buyer.stateCode', 'placeOfSupply',
    'items[1].description', 'items[1].hsn', 'items[1].qty', 'items[1].unitPrice', 'items[1].rate', 'items[2].discount'])
    assert.ok(f.includes(k), `missing ${k} in ${f}`);
  assert.ok(!f.some((x) => x.startsWith('items[0]')), 'valid line flagged');
  assert.ok(fields(() => buildInvoice(base({ items: [] }))).includes('items'));
  assert.ok(fields(() => buildInvoice(base({ buyer: { name: '' } }))).includes('buyer.name'));
});
test('buyer GSTIN is optional; input not mutated', () => {
  const inp = base({ buyer: { name: 'Walk-in', stateCode: '29' } });
  const copy = JSON.parse(JSON.stringify(inp));
  const i = buildInvoice(inp);
  assert.equal(i.intraState, false);
  assert.deepEqual(inp, copy);
});
