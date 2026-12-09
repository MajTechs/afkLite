import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createServer } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'server.js')).href);

const MH = '27AAPFU0939F1ZV', KA = '29AAGCB7383J1Z4', DL = '07AABCS1429B1ZW', MH2 = '27AAACR5055K1Z7';
const it = (hsn, qty, unitPrice, rate) => ({ description: 'x', hsn, qty, unitPrice, rate });
const inv = (date, buyer, items) => ({ date, supplier: { name: 'Acme', gstin: MH }, buyer, items });
async function api(fn) {
  const srv = createServer();
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${srv.address().port}`;
  const call = async (method, p, body) => {
    const r = await fetch(base + p, { method, headers: { 'content-type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) });
    const t = await r.text();
    return { status: r.status, body: t ? JSON.parse(t) : null };
  };
  try { await fn(call); } finally { srv.close(); }
}

test('cancel: 200 then 409, 404 unknown, number kept and not reused', () => api(async (c) => {
  await c('POST', '/invoices', inv('2026-10-01', { name: 'K', gstin: KA }, [it('7318', 1, 1000, 18)]));
  const r = await c('POST', '/invoices/2026-27-0001/cancel');
  assert.equal(r.status, 200); assert.equal(r.body.status, 'cancelled'); assert.equal(r.body.number, '2026-27/0001');
  assert.equal((await c('POST', '/invoices/2026-27-0001/cancel')).status, 409);
  assert.equal((await c('POST', '/invoices/2026-27-0009/cancel')).status, 404);
  assert.equal((await c('GET', '/invoices/2026-27-0001')).body.status, 'cancelled');
  const n = await c('POST', '/invoices', inv('2026-10-02', { name: 'K', gstin: KA }, [it('7318', 1, 1000, 18)]));
  assert.equal(n.body.number, '2026-27/0002');
  assert.deepEqual((await c('GET', '/invoices?status=cancelled')).body.invoices.map((i) => i.number), ['2026-27/0001']);
  assert.deepEqual((await c('GET', '/invoices?status=issued')).body.invoices.map((i) => i.number), ['2026-27/0002']);
}));

async function seed(c) {
  // 0001 b2b KA, 0002 b2b DL, 0003 b2b KA, 0004 b2cl (inter, > 1 lakh), 0005 b2cs inter small, 0006 b2cs intra, 0007 other month, 0008 cancelled
  await c('POST', '/invoices', inv('2026-10-03', { name: 'K', gstin: KA }, [it('7318', 10, 1250, 18), it('8471', 1, 50000, 12)]));
  await c('POST', '/invoices', inv('2026-10-04', { name: 'D', gstin: DL }, [it('7318', 2, 1000, 18)]));
  await c('POST', '/invoices', inv('2026-10-05', { name: 'K', gstin: KA }, [it('7318', 1, 2000, 18)]));
  await c('POST', '/invoices', inv('2026-10-06', { name: 'Big', stateCode: '07' }, [it('8471', 1, 10000000, 18)]));
  await c('POST', '/invoices', inv('2026-10-07', { name: 'Small', stateCode: '07' }, [it('8471', 1, 100000, 18), it('7318', 1, 1000, 5)]));
  await c('POST', '/invoices', inv('2026-10-08', { name: 'Local', stateCode: '27' }, [it('7318', 3, 1000, 18)]));
  await c('POST', '/invoices', inv('2026-11-01', { name: 'K', gstin: KA }, [it('7318', 1, 1000, 18)]));
  await c('POST', '/invoices', inv('2026-10-09', { name: 'Local', gstin: MH2 }, [it('7318', 1, 1000, 18)]));
  await c('POST', '/invoices/2026-27-0008/cancel');
}

test('GSTR-1 b2b rows per buyer GSTIN, sorted', () => api(async (c) => {
  await seed(c);
  const r = await c('GET', '/reports/gstr1?month=2026-10');
  assert.equal(r.status, 200); assert.equal(r.body.month, '2026-10');
  assert.deepEqual(r.body.b2b, [
    { gstin: DL, invoices: 1, taxable: 2000, cgst: 0, sgst: 0, igst: 360 },
    { gstin: KA, invoices: 2, taxable: 64500, cgst: 0, sgst: 0, igst: 8610 }]);
}));
test('GSTR-1 b2cl and b2cs', () => api(async (c) => {
  await seed(c);
  const r = (await c('GET', '/reports/gstr1?month=2026-10')).body;
  assert.deepEqual(r.b2cl, [{ number: '2026-27/0004', placeOfSupply: '07', taxable: 10000000, igst: 1800000, grandTotal: 11800000 }]);
  assert.deepEqual(r.b2cs, [
    { placeOfSupply: '07', rate: 5, taxable: 1000, cgst: 0, sgst: 0, igst: 50 },
    { placeOfSupply: '07', rate: 18, taxable: 100000, cgst: 0, sgst: 0, igst: 18000 },
    { placeOfSupply: '27', rate: 18, taxable: 3000, cgst: 270, sgst: 270, igst: 0 }]);
}));
test('GSTR-1 hsn and totals leave out cancelled and other months', () => api(async (c) => {
  await seed(c);
  const r = (await c('GET', '/reports/gstr1?month=2026-10')).body;
  assert.deepEqual(r.hsn, [
    { hsn: '7318', rate: 5, qty: 1, taxable: 1000, cgst: 0, sgst: 0, igst: 50 },
    { hsn: '7318', rate: 18, qty: 16, taxable: 19500, cgst: 270, sgst: 270, igst: 2970 },
    { hsn: '8471', rate: 12, qty: 1, taxable: 50000, cgst: 0, sgst: 0, igst: 6000 },
    { hsn: '8471', rate: 18, qty: 2, taxable: 10100000, cgst: 0, sgst: 0, igst: 1818000 }]);
  assert.deepEqual(r.totals, { invoices: 6, taxable: 10170500, cgst: 270, sgst: 270, igst: 1827020, tax: 1827560 });
}));
test('GSTR-1 boundary: exactly 1 lakh grand total stays in b2cs', () => api(async (c) => {
  await c('POST', '/invoices', inv('2026-10-03', { name: 'B', stateCode: '29' }, [it('8471', 1, 10000000, 0)]));
  const r = (await c('GET', '/reports/gstr1?month=2026-10')).body;
  assert.deepEqual(r.b2cl, []); assert.equal(r.b2cs.length, 1);
}));
test('GSTR-1 month validation and empty month', () => api(async (c) => {
  assert.equal((await c('GET', '/reports/gstr1')).status, 400);
  assert.equal((await c('GET', '/reports/gstr1?month=2026-13')).status, 400);
  assert.equal((await c('GET', '/reports/gstr1?month=26-10')).status, 400);
  const r = (await c('GET', '/reports/gstr1?month=2030-01')).body;
  assert.deepEqual(r, { month: '2030-01', b2b: [], b2cl: [], b2cs: [], hsn: [], totals: { invoices: 0, taxable: 0, cgst: 0, sgst: 0, igst: 0, tax: 0 } });
}));
