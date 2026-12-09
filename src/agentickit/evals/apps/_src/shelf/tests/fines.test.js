import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.js';

async function lateReturn(s, daysAfterCheckout) {
  const loan = await s.checkout(s.member.id, s.firstCopy(s.addBook().id).id);
  s.clock.advanceDays(daysAfterCheckout);
  return s.checkin(loan.id);
}

test('a book returned on time has no fine', async (t) => {
  const s = setup(t);
  const { fineCents } = await lateReturn(s, 14);
  assert.equal(fineCents, 0);
  assert.equal(s.app.services.members.get(s.member.id).balanceCents, 0);
});

test('each day late costs the daily fine', async (t) => {
  const s = setup(t);
  const { fineCents } = await lateReturn(s, 17);
  assert.equal(fineCents, 3 * 25);
  const me = await s.call('GET', '/me', { token: s.memberToken });
  assert.equal(me.body.member.balanceCents, 75);
});

test('a long-overdue book is charged for every day it was late', async (t) => {
  const s = setup(t);
  const { fineCents } = await lateReturn(s, 14 + 60);
  assert.equal(fineCents, 60 * 25);
});

test('unpaid fines of five dollars or more block new checkouts', async (t) => {
  const s = setup(t);
  await lateReturn(s, 14 + 20);
  const res = await s.call('POST', '/loans', {
    token: s.librarianToken,
    body: { memberId: s.member.id, copyId: s.firstCopy(s.addBook().id).id },
  });
  assert.equal(res.status, 409);
  assert.equal(res.body.error.details.balanceCents, 500);
});

test('librarians record payments against the balance', async (t) => {
  const s = setup(t);
  await lateReturn(s, 14 + 4);
  const pay = (amountCents) =>
    s.call('POST', `/members/${s.member.id}/payments`, { token: s.librarianToken, body: { amountCents } });
  assert.equal((await pay(500)).status, 400);
  const res = await pay(60);
  assert.equal(res.status, 200);
  assert.equal(res.body.member.balanceCents, 40);
});
