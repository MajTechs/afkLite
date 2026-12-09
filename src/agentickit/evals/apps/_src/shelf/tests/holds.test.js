import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.js';

function placeHold(s, token, bookId) {
  return s.call('POST', '/holds', { token, body: { bookId } });
}

test('holds can only be placed when no copy is on the shelf', async (t) => {
  const s = setup(t);
  const book = s.addBook();
  assert.equal((await placeHold(s, s.memberToken, book.id)).status, 409);
  const other = s.addMember('Olga');
  await s.checkout(other.id, s.firstCopy(book.id).id);
  const res = await placeHold(s, s.memberToken, book.id);
  assert.equal(res.status, 201);
  assert.equal(res.body.hold.status, 'waiting');
  assert.equal((await placeHold(s, s.memberToken, book.id)).status, 409);
});

test('a returned copy goes to the member who has waited longest', async (t) => {
  const s = setup(t);
  const book = s.addBook();
  const holder = s.addMember('Holder');
  const loan = await s.checkout(holder.id, s.firstCopy(book.id).id);
  const first = s.addMember('First');
  const second = s.addMember('Second');
  await placeHold(s, first.token, book.id);
  s.clock.advanceDays(1);
  await placeHold(s, second.token, book.id);

  const before = await s.call('GET', '/me/holds', { token: second.token });
  assert.equal(before.body.holds[0].position, 2);

  await s.checkin(loan.id);
  const firstHolds = await s.call('GET', '/me/holds', { token: first.token });
  assert.equal(firstHolds.body.holds[0].status, 'ready');
  const secondHolds = await s.call('GET', '/me/holds', { token: second.token });
  assert.equal(secondHolds.body.holds[0].position, 1);
});

test('a copy on hold can only be checked out by the member it is held for', async (t) => {
  const s = setup(t);
  const book = s.addBook();
  const copy = s.firstCopy(book.id);
  const loan = await s.checkout(s.addMember('Holder').id, copy.id);
  const waiting = s.addMember('Waiting');
  await placeHold(s, waiting.token, book.id);
  await s.checkin(loan.id);

  const walkIn = s.addMember('Walk In');
  const denied = await s.call('POST', '/loans', { token: s.librarianToken, body: { memberId: walkIn.id, copyId: copy.id } });
  assert.equal(denied.status, 409);
  await s.checkout(waiting.id, copy.id);
  const holds = await s.call('GET', '/me/holds', { token: waiting.token });
  assert.deepEqual(holds.body.holds, []);
});

test('members can cancel their own waiting holds but not other people\'s', async (t) => {
  const s = setup(t);
  const book = s.addBook();
  await s.checkout(s.addMember('Holder').id, s.firstCopy(book.id).id);
  const hold = (await placeHold(s, s.memberToken, book.id)).body.hold;
  const other = s.addMember('Other');
  assert.equal((await s.call('DELETE', `/holds/${hold.id}`, { token: other.token })).status, 403);
  const res = await s.call('DELETE', `/holds/${hold.id}`, { token: s.memberToken });
  assert.equal(res.status, 200);
  assert.equal(res.body.hold.status, 'cancelled');
});
