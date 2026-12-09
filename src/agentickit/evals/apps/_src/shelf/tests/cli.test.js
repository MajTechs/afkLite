import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { tmpDir } from './helpers.js';

const BIN = fileURLToPath(new URL('../bin/shelf.js', import.meta.url));
const CSV = fileURLToPath(new URL('./fixtures/books.csv', import.meta.url));

function shelf(dataDir, ...args) {
  return execFileSync(process.execPath, [BIN, ...args], {
    env: { ...process.env, SHELF_DATA_DIR: dataDir, SHELF_TOKEN_PEPPER: 'cli-test' },
    encoding: 'utf8',
  });
}

test('cli: add-member then token prints a usable token', (t) => {
  const dir = tmpDir(t);
  const out = shelf(dir, 'add-member', '--name', 'Desk', '--email', 'desk@example.org', '--role', 'librarian');
  assert.match(out, /^m_[0-9a-f]+\tdesk@example\.org\tlibrarian/);
  assert.match(shelf(dir, 'token', 'desk@example.org').trim(), /^shl_[0-9a-f]{40}$/);
});

test('cli: import-books reads a CSV file', (t) => {
  const dir = tmpDir(t);
  assert.equal(shelf(dir, 'import-books', CSV).trim(), 'imported 3 books');
});

test('cli: overdue and expire-holds on an empty library', (t) => {
  const dir = tmpDir(t);
  assert.equal(shelf(dir, 'overdue').trim(), 'no overdue loans');
  assert.equal(shelf(dir, 'expire-holds').trim(), 'expired 0 holds');
});
