import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createServer } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'server.js')).href);

const MH = '27AAPFU0939F1ZV', KA = '29AAGCB7383J1Z4', MH2 = '27AAACR5055K1Z7';
const inv = (o = {}) => ({ date: '2026-10-27', supplier: { name: 'Acme Traders', gstin: MH }, buyer: { name: 'Bharat Stores', gstin: KA },
  items: [{ description: 'Steel bolts', hsn: '7318', qty: 10, unitPrice: 1250, rate: 18 }], ...o });
async function api(fn) {
  const srv = createServer();
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${srv.address().port}`;
  const call = async (method, p, body, headers = {}) => {
    const r = await fetch(base + p, { method, headers: { 'content-type': 'application/json', ...headers }, body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body) });
    const t = await r.text();
    return { status: r.status, body: t ? JSON.parse(t) : null };
  };
  try { await fn(call); } finally { srv.close(); }
}

test('print layout, inter-state (spec example)', () => api(async (c) => {
  await c('POST', '/invoices', inv());
  const r = await c('GET', '/invoices/2026-27-0001/print');
  assert.equal(r.status, 200);
  assert.deepEqual(r.body, { title: 'Tax Invoice', number: '2026-27/0001', date: '27-10-2026',
    supplier: { name: 'Acme Traders', gstin: MH, state: '27' }, buyer: { name: 'Bharat Stores', gstin: KA, state: '29' },
    columns: ['#', 'Description', 'HSN', 'Qty', 'Rate', 'Taxable', 'IGST', 'Total'],
    rows: [['1', 'Steel bolts', '7318', '10', '₹12.50', '₹125.00', '₹22.50', '₹147.50']],
    totals: [['Taxable value', '₹125.00'], ['IGST', '₹22.50'], ['Round off', '₹0.50'], ['Grand total', '₹148.00']],
    amountInWords: 'Rupees One Hundred Forty Eight Only' });
}));
test('print layout, intra-state, Indian grouping, no buyer GSTIN', () => api(async (c) => {
  await c('POST', '/invoices', inv({ date: '2026-04-05', buyer: { name: 'Walk-in', stateCode: '27' }, items: [
    { description: 'Server', hsn: '8471', qty: 1, unitPrice: 123456789, rate: 18 },
    { description: 'Cable', hsn: '8544', qty: 2, unitPrice: 4999, discount: 98, rate: 12 }] }));
  const r = (await c('GET', '/invoices/2026-27-0001/print')).body;
  assert.equal(r.date, '05-04-2026');
  assert.deepEqual(r.buyer, { name: 'Walk-in', gstin: '', state: '27' });
  assert.deepEqual(r.columns, ['#', 'Description', 'HSN', 'Qty', 'Rate', 'Taxable', 'CGST', 'SGST', 'Total']);
  assert.deepEqual(r.rows[0], ['1', 'Server', '8471', '1', '₹12,34,567.89', '₹12,34,567.89', '₹1,11,111.11', '₹1,11,111.11', '₹14,56,790.11']);
  assert.deepEqual(r.rows[1], ['2', 'Cable', '8544', '2', '₹49.99', '₹99.00', '₹5.94', '₹5.94', '₹110.88']);
  assert.deepEqual(r.totals, [['Taxable value', '₹12,34,666.89'], ['CGST', '₹1,11,117.05'], ['SGST', '₹1,11,117.05'],
    ['Round off', '₹0.01'], ['Grand total', '₹14,56,901.00']]);
  assert.equal(r.amountInWords, 'Rupees Fourteen Lakh Fifty Six Thousand Nine Hundred One Only');
}));
test('print: negative round-off and crore grouping', () => api(async (c) => {
  await c('POST', '/invoices', inv({ items: [{ description: 'Plant', hsn: '8479', qty: 1, unitPrice: 1234567849, rate: 0 }] }));
  const r = (await c('GET', '/invoices/2026-27-0001/print')).body;
  assert.deepEqual(r.totals.slice(-2), [['Round off', '-₹0.49'], ['Grand total', '₹1,23,45,678.00']]);
}));
test('print: cancelled title and 404', () => api(async (c) => {
  await c('POST', '/invoices', inv());
  await c('POST', '/invoices/2026-27-0001/cancel');
  assert.equal((await c('GET', '/invoices/2026-27-0001/print')).body.title, 'Tax Invoice (Cancelled)');
  assert.equal((await c('GET', '/invoices/2026-27-0002/print')).status, 404);
}));
test('idempotency: same key + same body returns the same invoice once', () => api(async (c) => {
  const a = await c('POST', '/invoices', inv(), { 'Idempotency-Key': 'k-1' });
  assert.equal(a.status, 201);
  const reordered = JSON.stringify({ items: inv().items, buyer: inv().buyer, supplier: inv().supplier, date: '2026-10-27' });
  const b = await c('POST', '/invoices', reordered, { 'Idempotency-Key': 'k-1' });
  assert.equal(b.status, 200); assert.equal(b.body.number, a.body.number);
  assert.equal((await c('GET', '/invoices')).body.invoices.length, 1);
}));
test('idempotency: same key + different body 409; no key never deduplicates', () => api(async (c) => {
  await c('POST', '/invoices', inv(), { 'Idempotency-Key': 'k-2' });
  const d = await c('POST', '/invoices', inv({ date: '2026-10-28' }), { 'Idempotency-Key': 'k-2' });
  assert.equal(d.status, 409);
  await c('POST', '/invoices', inv()); await c('POST', '/invoices', inv());
  const e = await c('POST', '/invoices', inv(), { 'Idempotency-Key': 'k-3' });
  assert.equal(e.body.number, '2026-27/0004');
  assert.equal((await c('GET', '/invoices')).body.invoices.length, 4);
}));
