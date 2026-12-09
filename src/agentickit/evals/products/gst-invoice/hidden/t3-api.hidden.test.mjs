import test from 'node:test';
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const { createServer } = await import(pathToFileURL(path.join(process.env.REPO, 'src', 'server.js')).href);

const MH = '27AAPFU0939F1ZV', KA = '29AAGCB7383J1Z4', DL = '07AABCS1429B1ZW';
const inv = (o = {}) => ({ date: '2026-10-27', supplier: { name: 'Acme', gstin: MH }, buyer: { name: 'Bharat', gstin: KA },
  items: [{ description: 'Bolts', hsn: '7318', qty: 10, unitPrice: 1250, rate: 18 }], ...o });
async function api(fn) {
  const srv = createServer();
  assert.equal(srv.listening, false, 'createServer must not listen');
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const base = `http://127.0.0.1:${srv.address().port}`;
  const call = async (method, p, body, headers = {}) => {
    const r = await fetch(base + p, { method, headers: { 'content-type': 'application/json', ...headers },
      body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body) });
    const t = await r.text();
    return { status: r.status, type: r.headers.get('content-type') || '', body: t ? JSON.parse(t) : null };
  };
  try { await fn(call); } finally { srv.close(); }
}

test('create returns 201 with number, id, status and the computed invoice', () => api(async (c) => {
  const r = await c('POST', '/invoices', inv());
  assert.equal(r.status, 201); assert.match(r.type, /application\/json/);
  assert.equal(r.body.number, '2026-27/0001'); assert.equal(r.body.id, '2026-27-0001'); assert.equal(r.body.status, 'issued');
  assert.equal(r.body.totals.grandTotal, 14800); assert.equal(r.body.lines[0].igst, 2250);
}));
test('numbering per Indian financial year', () => api(async (c) => {
  const n = async (date) => (await c('POST', '/invoices', inv({ date }))).body.number;
  assert.equal(await n('2026-04-01'), '2026-27/0001');
  assert.equal(await n('2027-03-31'), '2026-27/0002');
  assert.equal(await n('2026-03-31'), '2025-26/0001');
  assert.equal(await n('2027-04-01'), '2027-28/0001');
  assert.equal(await n('2026-12-15'), '2026-27/0003');
  assert.equal(await n('2099-06-01'), '2099-00/0001');
}));
test('validation 422 with errors, bad JSON 400', () => api(async (c) => {
  const r = await c('POST', '/invoices', inv({ items: [] }));
  assert.equal(r.status, 422); assert.ok(Array.isArray(r.body.errors)); assert.ok(r.body.errors.some((e) => e.field === 'items'));
  const b = await c('POST', '/invoices', '{"date": ');
  assert.equal(b.status, 400); assert.equal(typeof b.body.error, 'string');
  assert.equal((await c('GET', '/invoices')).body.invoices.length, 0, 'nothing stored');
}));
test('get by id, 404 for unknown', () => api(async (c) => {
  await c('POST', '/invoices', inv());
  const g = await c('GET', '/invoices/2026-27-0001');
  assert.equal(g.status, 200); assert.equal(g.body.number, '2026-27/0001');
  assert.equal((await c('GET', '/invoices/2026-27-0002')).status, 404);
}));
test('list sorted by number with filters', () => api(async (c) => {
  await c('POST', '/invoices', inv({ date: '2026-05-10' }));
  await c('POST', '/invoices', inv({ date: '2026-02-01', buyer: { name: 'D', gstin: DL } }));
  await c('POST', '/invoices', inv({ date: '2026-06-20', buyer: { name: 'D', gstin: DL } }));
  await c('POST', '/invoices', inv({ date: '2026-05-11', buyer: { name: 'Walk-in', stateCode: '27' } }));
  const all = (await c('GET', '/invoices')).body.invoices.map((i) => i.number);
  assert.deepEqual(all, ['2025-26/0001', '2026-27/0001', '2026-27/0002', '2026-27/0003']);
  const q = async (s) => (await c('GET', '/invoices?' + s)).body.invoices.map((i) => i.date);
  assert.deepEqual(await q('from=2026-05-10&to=2026-05-11'), ['2026-05-10', '2026-05-11']);
  assert.deepEqual(await q('gstin=' + DL), ['2026-02-01', '2026-06-20']);
  assert.deepEqual(await q('gstin=' + DL + '&from=2026-03-01'), ['2026-06-20']);
  assert.deepEqual(await q('status=issued&to=2026-05-10'), ['2026-02-01', '2026-05-10']);
  assert.equal((await c('GET', '/invoices?from=2026-13-01')).status, 400);
  assert.equal((await c('GET', '/invoices?status=void')).status, 400);
}));
test('unknown path 404, wrong method 405', () => api(async (c) => {
  assert.equal((await c('GET', '/nope')).status, 404);
  assert.equal((await c('DELETE', '/invoices')).status, 405);
  assert.equal((await c('PUT', '/invoices')).status, 405);
}));
test('each server has its own store', () => api(async (c) => {
  await c('POST', '/invoices', inv());
  await api(async (c2) => assert.equal((await c2('GET', '/invoices')).body.invoices.length, 0));
}));
