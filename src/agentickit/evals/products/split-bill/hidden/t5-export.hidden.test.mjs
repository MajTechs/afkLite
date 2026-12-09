import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const BIN = path.join(process.env.REPO, 'bin', 'split.js');
function cli() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'split-'));
  const data = path.join(dir, 'book.json');
  const run = (...args) => { const r = spawnSync(process.execPath, [BIN, ...args, '--data', data], { cwd: dir, encoding: 'utf8' });
    return { code: r.status, err: r.stderr, lines: r.stdout.split('\n').filter(Boolean), out: r.stdout }; };
  return { run, dir, data };
}
function seed(run) {
  run('group', 'add', 'Trip', 'Asha', 'Ben', 'Chen');
  run('expense', 'add', 'Trip', '--payer', 'Asha', '--amount', '300', '--desc', 'Hotel, "sea view"', '--date', '2026-10-02');
  run('expense', 'add', 'Trip', '--payer', 'Ben', '--amount', '30', '--desc', 'Taxi', '--date', '2026-10-01', '--among', 'Ben,Chen');
  run('pay', 'Trip', '--from', 'Chen', '--to', 'Asha', '--amount', '50', '--date', '2026-10-03');
}

test('csv export: header, rows in history order, effects, total, RFC 4180 quoting', () => {
  const { run } = cli(); seed(run);
  const r = run('export', 'trip', '--format', 'csv');
  assert.equal(r.code, 0, r.err);
  assert.equal(r.out,
    'date,id,type,description,from,to,amount,Asha,Ben,Chen\n' +
    '2026-10-01,e2,expense,Taxi,Ben,,30.00,0.00,+15.00,-15.00\n' +
    '2026-10-02,e1,expense,"Hotel, ""sea view""",Asha,,300.00,+200.00,-100.00,-100.00\n' +
    '2026-10-03,p1,payment,,Chen,Asha,50.00,-50.00,0.00,+50.00\n' +
    ',,total,,,,,+150.00,-85.00,-65.00\n');
});
test('json export shape', () => {
  const { run } = cli(); seed(run);
  const d = JSON.parse(run('export', 'Trip', '--format', 'json').out);
  assert.equal(d.version, 1); assert.equal(d.group, 'Trip'); assert.deepEqual(d.members, ['Asha', 'Ben', 'Chen']);
  assert.deepEqual(d.expenses.map((e) => e.id), ['e1', 'e2']);
  assert.deepEqual(d.expenses[1], { id: 'e2', date: '2026-10-01', description: 'Taxi', payer: 'Ben', amount: 3000, shares: { Ben: 1500, Chen: 1500 } });
  assert.deepEqual(d.payments, [{ id: 'p1', date: '2026-10-03', from: 'Chen', to: 'Asha', amount: 5000 }]);
});
test('export --out writes the file', () => {
  const { run, dir } = cli(); seed(run);
  const f = path.join(dir, 'trip.csv');
  assert.deepEqual(run('export', 'Trip', '--format', 'csv', '--out', f).lines, [`Exported to ${f}`]);
  assert.ok(fs.readFileSync(f, 'utf8').startsWith('date,id,type,'));
  assert.equal(run('export', 'Trip', '--format', 'xml').code, 2);
  assert.equal(run('export', 'Nope', '--format', 'csv').code, 1);
});
test('import round trip into another book, ids continue', () => {
  const a = cli(); seed(a.run);
  const f = path.join(a.dir, 'trip.json');
  a.run('export', 'Trip', '--format', 'json', '--out', f);
  const b = cli();
  const r = b.run('import', f);
  assert.equal(r.code, 0, r.err); assert.deepEqual(r.lines, ['Imported Trip: 2 expenses, 1 payments']);
  assert.deepEqual(b.run('balances', 'Trip').lines, ['Asha: +150.00', 'Ben: -85.00', 'Chen: -65.00']);
  assert.match(b.run('expense', 'add', 'Trip', '--payer', 'Asha', '--amount', '1', '--desc', 'x').lines[0], /^Added e3: /);
  assert.match(b.run('pay', 'Trip', '--from', 'Ben', '--to', 'Asha', '--amount', '1').lines[0], /^Recorded p2: /);
});
test('import refuses a duplicate group unless --replace', () => {
  const a = cli(); seed(a.run);
  const f = path.join(a.dir, 'trip.json');
  a.run('export', 'Trip', '--format', 'json', '--out', f);
  a.run('expense', 'add', 'Trip', '--payer', 'Asha', '--amount', '99', '--desc', 'extra');
  const before = fs.readFileSync(a.data, 'utf8');
  const r = a.run('import', f);
  assert.equal(r.code, 1); assert.match(r.err, /^error: /);
  assert.equal(fs.readFileSync(a.data, 'utf8'), before);
  assert.equal(a.run('import', f, '--replace').code, 0);
  assert.deepEqual(a.run('balances', 'Trip').lines, ['Asha: +150.00', 'Ben: -85.00', 'Chen: -65.00']);
});
test('import rejects invalid exports and changes nothing', () => {
  const a = cli(); seed(a.run);
  const good = JSON.parse(a.run('export', 'Trip', '--format', 'json').out);
  const b = cli(); b.run('group', 'add', 'Other', 'X');
  const before = fs.readFileSync(b.data, 'utf8');
  const bads = [
    '{not json',
    JSON.stringify({ ...good, expenses: [{ ...good.expenses[0], shares: { Asha: 1, Ben: 1 } }] }),
    JSON.stringify({ ...good, payments: [{ ...good.payments[0], to: 'Zed' }] }),
  ];
  for (const [i, text] of bads.entries()) {
    const f = path.join(b.dir, `bad${i}.json`); fs.writeFileSync(f, text);
    const r = b.run('import', f);
    assert.equal(r.code, 1, `bad${i}: ${r.code} ${r.err}`);
    assert.equal(fs.readFileSync(b.data, 'utf8'), before, `bad${i} changed the book`);
  }
});
