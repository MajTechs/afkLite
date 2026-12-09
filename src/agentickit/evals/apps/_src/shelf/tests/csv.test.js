import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CsvError, parseCsv, parseCsvObjects } from '../src/util/csv.js';

test('parses quoted fields with commas and doubled quotes', () => {
  const rows = parseCsv('a,"b, c","say ""hi"""\n');
  assert.deepEqual(rows[0].fields, ['a', 'b, c', 'say "hi"']);
});

test('tracks physical line numbers across CRLF and quoted newlines', () => {
  const rows = parseCsv('h1,h2\r\n"multi\nline",x\r\n\r\nlast,y\r\n');
  assert.deepEqual(rows.map((r) => r.line), [1, 2, 5]);
});

test('parseCsvObjects maps header names case-insensitively', () => {
  const [first] = parseCsvObjects('Title,AUTHOR\nDune,Herbert\n');
  assert.deepEqual(first, { line: 2, row: { title: 'Dune', author: 'Herbert' } });
});

test('column count mismatch reports the line', () => {
  assert.throws(() => parseCsvObjects('title,author\nA,B\nC\n'), (err) => err instanceof CsvError && err.line === 3);
});

test('unterminated quotes are an error', () => {
  assert.throws(() => parseCsv('a,"oops\n'), CsvError);
});
