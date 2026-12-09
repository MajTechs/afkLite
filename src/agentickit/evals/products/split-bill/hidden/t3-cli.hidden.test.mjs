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
  const run = (...args) => {
    const r = spawnSync(process.execPath, [BIN, ...args, '--data', data], { cwd: dir, encoding: 'utf8' });
    return { code: r.status, out: r.stdout, err: r.stderr, lines: r.stdout.split('\n').filter(Boolean) };
  };
  return { run, dir, data };
}

test('group add and balances of an empty group', () => {
  const { run } = cli();
  const r = run('group', 'add', 'Goa', 'Asha', 'Ben', 'Chen');
  assert.equal(r.code, 0, r.err); assert.deepEqual(r.lines, ['Created group Goa with 3 members']);
  assert.deepEqual(run('balances', 'goa').lines, ['Asha: 0.00', 'Ben: 0.00', 'Chen: 0.00']);
  assert.deepEqual(run('settle', 'Goa').lines, ['All settled.']);
});
test('expense add equal, balances text and json', () => {
  const { run } = cli();
  run('group', 'add', 'Goa', 'Asha', 'Ben', 'Chen');
  const r = run('expense', 'add', 'Goa', '--payer', 'asha', '--amount', '1000', '--desc', 'Dinner, beach', '--date', '2026-10-01');
  assert.equal(r.code, 0, r.err); assert.deepEqual(r.lines, ['Added e1: Dinner, beach 1000.00 paid by Asha']);
  assert.deepEqual(run('balances', 'Goa').lines, ['Asha: +666.66', 'Ben: -333.33', 'Chen: -333.33']);
  const j = run('balances', 'Goa', '--json');
  assert.deepEqual(JSON.parse(j.out), { Asha: 66666, Ben: -33333, Chen: -33333 });
});
test('expense add with among, exact, percent, shares and decimal amounts', () => {
  const { run } = cli();
  run('group', 'add', 'Flat', 'A', 'B', 'C');
  assert.equal(run('expense', 'add', 'Flat', '--payer', 'A', '--amount', '12.5', '--desc', 'tea', '--among', 'A,B').code, 0);
  assert.equal(run('expense', 'add', 'Flat', '--payer', 'B', '--amount', '30', '--desc', 'x', '--split', 'exact', '--values', 'A=10.25,C=19.75').code, 0);
  assert.equal(run('expense', 'add', 'Flat', '--payer', 'C', '--amount', '10', '--desc', 'y', '--split', 'percent', '--values', 'A=33.33,B=33.33,C=33.34').code, 0);
  assert.equal(run('expense', 'add', 'Flat', '--payer', 'A', '--amount', '9', '--desc', 'z', '--split', 'shares', '--values', 'B=1,C=2').code, 0);
  // A: +12.50 -6.25 -10.25 -3.33 +9.00 = +1.67 ; B: -6.25 +30 -3.33 -3.00 = +17.42 ; C: -19.75 +10 -3.34 -6.00 = -19.09
  assert.deepEqual(JSON.parse(run('balances', 'Flat', '--json').out), { A: 167, B: 1742, C: -1909 });
  assert.deepEqual(run('balances', 'Flat').lines, ['A: +1.67', 'B: +17.42', 'C: -19.09']);
});
test('settle text and json settle every balance', () => {
  const { run } = cli();
  run('group', 'add', 'G', 'A', 'B', 'C');
  run('expense', 'add', 'G', '--payer', 'A', '--amount', '300', '--desc', 'x');
  const t = JSON.parse(run('settle', 'G', '--json').out);
  assert.equal(t.length, 2);
  assert.ok(t.every((x) => x.to === 'A' && x.amount === 10000));
  assert.deepEqual(run('settle', 'G').lines.sort(), ['B -> A: 100.00', 'C -> A: 100.00']);
});
test('exit 1 with error: for rule violations, nothing changed', () => {
  const { run, data } = cli();
  run('group', 'add', 'G', 'A', 'B');
  const before = fs.readFileSync(data, 'utf8');
  for (const args of [['group', 'add', 'g', 'X'], ['balances', 'Nope'], ['expense', 'add', 'G', '--payer', 'Zed', '--amount', '5', '--desc', 'x'],
    ['expense', 'add', 'G', '--payer', 'A', '--amount', '5', '--desc', 'x', '--split', 'exact', '--values', 'A=1,B=1'],
    ['expense', 'add', 'G', '--payer', 'A', '--amount', '0', '--desc', 'x']]) {
    const r = run(...args);
    assert.equal(r.code, 1, args.join(' ') + ' → ' + r.code + r.err); assert.match(r.err, /^error: /, args.join(' '));
  }
  assert.equal(fs.readFileSync(data, 'utf8'), before);
});
test('exit 2 for malformed arguments', () => {
  const { run, data } = cli();
  run('group', 'add', 'G', 'A', 'B');
  const before = fs.readFileSync(data, 'utf8');
  for (const args of [['frobnicate'], ['expense', 'add', 'G', '--payer', 'A', '--amount', '12.345', '--desc', 'x'],
    ['expense', 'add', 'G', '--payer', 'A', '--desc', 'x'], ['expense', 'add', 'G', '--payer', 'A', '--amount', 'ten', '--desc', 'x'],
    ['balances', 'G', '--colour'], ['group', 'add'], ['expense', 'add', 'G', '--payer', 'A', '--amount', '5', '--desc', 'x', '--date', '2026-13-01']]) {
    assert.equal(run(...args).code, 2, args.join(' '));
  }
  assert.equal(fs.readFileSync(data, 'utf8'), before);
});
test('default data file is split-data.json in the working directory', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'split-'));
  const r = spawnSync(process.execPath, [BIN, 'group', 'add', 'G', 'A'], { cwd: dir, encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  assert.ok(fs.existsSync(path.join(dir, 'split-data.json')));
  const b = spawnSync(process.execPath, [BIN, 'balances', 'G'], { cwd: dir, encoding: 'utf8' });
  assert.equal(b.stdout.trim(), 'A: 0.00');
});
