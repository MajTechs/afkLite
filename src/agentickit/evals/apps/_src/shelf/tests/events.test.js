import { test } from 'node:test';
import assert from 'node:assert/strict';
import { setup } from './helpers.js';

test('circulation is recorded in the event log, newest first', async (t) => {
  const s = setup(t);
  const loan = await s.checkout(s.member.id, s.firstCopy(s.addBook().id).id);
  await s.checkin(loan.id);
  const res = await s.call('GET', '/events?type=loan.returned', { token: s.librarianToken });
  assert.equal(res.body.total, 1);
  assert.equal(res.body.items[0].data.loanId, loan.id);
  const all = await s.call('GET', '/events', { token: s.librarianToken });
  assert.equal(all.body.items[0].type, 'loan.returned');
  assert.equal(all.body.items[1].type, 'loan.checked_out');
});

test('only librarians can read the event log', async (t) => {
  const s = setup(t);
  assert.equal((await s.call('GET', '/events', { token: s.memberToken })).status, 403);
});
