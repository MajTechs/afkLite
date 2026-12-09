import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.js';

test('checkout sets a due date one loan period ahead', async (t) => {
  const s = setup(t, { start: '2026-03-02T15:00:00Z' });
  const book = s.addBook({ title: 'Dune' });
  const loan = await s.checkout(s.member.id, s.firstCopy(book.id).id);
  assert.equal(loan.dueDate, '2026-03-16');
  assert.equal(loan.returnedAt, null);
  const after = await s.call('GET', `/books/${book.id}`, { token: s.memberToken });
  assert.equal(after.body.book.available, 0);
});

test('checkout by barcode works too', async (t) => {
  const s = setup(t);
  const copy = s.firstCopy(s.addBook().id);
  const res = await s.call('POST', '/loans', { token: s.librarianToken, body: { memberId: s.member.id, barcode: copy.barcode } });
  assert.equal(res.status, 201);
  assert.equal(res.body.loan.copyId, copy.id);
});

test('a copy that is out cannot be checked out again', async (t) => {
  const s = setup(t);
  const copy = s.firstCopy(s.addBook().id);
  await s.checkout(s.member.id, copy.id);
  const other = s.addMember('Olga');
  const res = await s.call('POST', '/loans', { token: s.librarianToken, body: { memberId: other.id, copyId: copy.id } });
  assert.equal(res.status, 409);
});

test('members are limited to five books at a time', async (t) => {
  const s = setup(t);
  for (let i = 0; i < 5; i++) await s.checkout(s.member.id, s.firstCopy(s.addBook({ title: `B${i}` }).id).id);
  const res = await s.call('POST', '/loans', {
    token: s.librarianToken,
    body: { memberId: s.member.id, copyId: s.firstCopy(s.addBook().id).id },
  });
  assert.equal(res.status, 409);
  assert.match(res.body.error.message, /5 books/);
});

test('returning a book frees the copy', async (t) => {
  const s = setup(t);
  const book = s.addBook();
  const loan = await s.checkout(s.member.id, s.firstCopy(book.id).id);
  s.clock.advanceDays(3);
  const body = await s.checkin(loan.id);
  assert.equal(body.loan.returnedAt, '2026-03-05T15:00:00.000Z');
  assert.equal(body.fineCents, 0);
  assert.equal(s.app.services.books.get(book.id).available, 1);
  const again = await s.call('POST', `/loans/${loan.id}/return`, { token: s.librarianToken });
  assert.equal(again.status, 409);
});

test('members see their own loans but not other people\'s', async (t) => {
  const s = setup(t);
  const loan = await s.checkout(s.member.id, s.firstCopy(s.addBook({ title: 'Mine' }).id).id);
  const mine = await s.call('GET', '/me/loans', { token: s.memberToken });
  assert.deepEqual(mine.body.loans.map((l) => l.title), ['Mine']);
  assert.equal((await s.call('GET', `/loans/${loan.id}`, { token: s.memberToken })).status, 200);
  const other = s.addMember('Nosy Parker');
  assert.equal((await s.call('GET', `/loans/${loan.id}`, { token: other.token })).status, 403);
  assert.equal((await s.call('GET', `/loans/${loan.id}`, { token: s.librarianToken })).status, 200);
});

test('overdue loans are listed for librarians', async (t) => {
  const s = setup(t);
  const loan = await s.checkout(s.member.id, s.firstCopy(s.addBook({ title: 'Late' }).id).id);
  await s.checkout(s.member.id, s.firstCopy(s.addBook({ title: 'Fine' }).id).id);
  s.clock.advanceDays(15);
  await s.checkin((await s.checkout(s.member.id, s.firstCopy(s.addBook({ title: 'New' }).id).id)).id);
  const res = await s.call('GET', '/loans/overdue', { token: s.librarianToken });
  assert.deepEqual(res.body.loans.map((l) => l.title).sort(), ['Fine', 'Late']);
  assert.equal(res.body.loans.find((l) => l.id === loan.id).daysOverdue, 1);
});
