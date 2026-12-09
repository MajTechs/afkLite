import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { setup } from './helpers.js';

const CSV = fs.readFileSync(fileURLToPath(new URL('./fixtures/books.csv', import.meta.url)), 'utf8');

test('librarians add books with copies', async (t) => {
  const s = setup(t);
  const res = await s.call('POST', '/books', {
    token: s.librarianToken,
    body: { title: 'Dune', author: 'Frank Herbert', isbn: '978-0-441-17271-9', copies: 3 },
  });
  assert.equal(res.status, 201);
  assert.equal(res.body.book.isbn, '9780441172719');
  assert.equal(res.body.book.copies, 3);
  assert.equal(res.body.book.available, 3);
});

test('members cannot add books', async (t) => {
  const s = setup(t);
  const res = await s.call('POST', '/books', { token: s.memberToken, body: { title: 'X', author: 'Y' } });
  assert.equal(res.status, 403);
});

test('invalid books are rejected with a 400 and a reason', async (t) => {
  const s = setup(t);
  const res = await s.call('POST', '/books', { token: s.librarianToken, body: { title: 'X', author: 'Y', isbn: '123' } });
  assert.equal(res.status, 400);
  assert.match(res.body.error.message, /isbn/);
});

test('search matches title or author, case-insensitively, sorted by title', async (t) => {
  const s = setup(t);
  s.addBook({ title: 'Persuasion', author: 'Jane Austen' });
  s.addBook({ title: 'Emma', author: 'Jane Austen' });
  s.addBook({ title: 'Dracula', author: 'Bram Stoker' });
  const res = await s.call('GET', '/books?q=AUSTEN', { token: s.memberToken });
  assert.equal(res.status, 200);
  assert.deepEqual(res.body.items.map((b) => b.title), ['Emma', 'Persuasion']);
  assert.equal(res.body.total, 2);
});

test('search results are paginated', async (t) => {
  const s = setup(t);
  for (let i = 1; i <= 20; i++) s.addBook({ title: `Book ${String(i).padStart(2, '0')}` });
  const res = await s.call('GET', '/books?page=2&pageSize=10', { token: s.memberToken });
  assert.equal(res.body.items.length, 10);
  assert.equal(res.body.items[0].title, 'Book 11');
  assert.equal(res.body.total, 20);
  assert.equal(res.body.totalPages, 2);
  assert.equal((await s.call('GET', '/books?pageSize=500', { token: s.memberToken })).status, 400);
});

test('search can filter by language and availability', async (t) => {
  const s = setup(t);
  s.addBook({ title: 'Le Petit Prince', language: 'fr' });
  const none = s.addBook({ title: 'Gone', language: 'fr', copies: 0 });
  s.addBook({ title: 'Matilda', language: 'en' });
  const fr = await s.call('GET', '/books?language=FR', { token: s.memberToken });
  assert.deepEqual(fr.body.items.map((b) => b.title), ['Gone', 'Le Petit Prince']);
  const avail = await s.call('GET', '/books?language=fr&available=1', { token: s.memberToken });
  assert.ok(!avail.body.items.some((b) => b.id === none.id));
});

test('CSV import adds every row', async (t) => {
  const s = setup(t);
  const res = await s.call('POST', '/books/import', {
    token: s.librarianToken,
    headers: { 'content-type': 'text/csv' },
    body: CSV,
  });
  assert.equal(res.status, 201);
  assert.equal(res.body.imported, 3);
  const es = await s.call('GET', '/books?language=es', { token: s.memberToken });
  assert.equal(es.body.items[0].author, 'Gabriel García Márquez');
});

test('CSV import requires text/csv', async (t) => {
  const s = setup(t);
  const res = await s.call('POST', '/books/import', { token: s.librarianToken, body: { csv: CSV } });
  assert.equal(res.status, 415);
});
