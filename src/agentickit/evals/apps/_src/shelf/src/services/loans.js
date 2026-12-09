import { conflict, notFound } from '../http/errors.js';
import { addDays, daysBetween, localDay } from '../util/dates.js';
import { newId } from '../util/ids.js';

export function createLoanService({ store, config, now, events, members, books, fines, holds }) {
  function getRaw(id) {
    const loan = store.get('loans', id);
    if (!loan) throw notFound('loan not found');
    return loan;
  }

  const activeFor = (memberId) => store.filter('loans', (l) => l.memberId === memberId && !l.returnedAt);

  /** Librarian checks a copy out to a member at the desk. */
  function checkout({ memberId, copyId, barcode }, actor) {
    const member = members.getRaw(memberId);
    if (member.active === false) throw conflict('member account is suspended');
    if (member.balanceCents >= config.blockBalanceCents) {
      throw conflict('member has unpaid fines', { balanceCents: member.balanceCents });
    }
    if (activeFor(member.id).length >= config.maxLoans) {
      throw conflict(`member already has ${config.maxLoans} books out`);
    }
    const copy = books.findCopy({ copyId, barcode });
    if (copy.status === 'onhold') {
      const hold = holds.readyHoldForCopy(copy.id);
      if (!hold || hold.memberId !== member.id) throw conflict('copy is on hold for another member');
      holds.markFulfilled(hold.id);
    } else if (copy.status !== 'available') {
      throw conflict(`copy is ${copy.status}`);
    }

    const at = now();
    const loan = {
      id: newId('loan'),
      copyId: copy.id,
      bookId: copy.bookId,
      memberId: member.id,
      checkedOutAt: at.toISOString(),
      dueDate: addDays(localDay(at, config.timezone), config.loanDays),
      returnedAt: null,
      fineCents: 0,
    };
    store.insert('loans', loan);
    store.update('copies', copy.id, { status: 'onloan' });
    events.record('loan.checked_out', { actorId: actor?.id ?? null, loanId: loan.id, memberId: member.id, copyId: copy.id });
    return loan;
  }

  function checkin(loanId, actor) {
    const loan = getRaw(loanId);
    if (loan.returnedAt) throw conflict('loan was already returned');
    const at = now();
    const fineCents = fines.fineFor(loan, at);
    const updated = store.update('loans', loan.id, { returnedAt: at.toISOString(), fineCents });
    if (fineCents > 0) members.adjustBalance(loan.memberId, fineCents);
    holds.onCopyReturned(store.get('copies', loan.copyId));
    events.record('loan.returned', { actorId: actor?.id ?? null, loanId: loan.id, memberId: loan.memberId, fineCents });
    return updated;
  }

  function decorate(loan) {
    const book = store.get('books', loan.bookId);
    const at = now();
    const out = { ...loan, title: book?.title ?? null };
    if (!loan.returnedAt) {
      out.overdue = fines.isOverdue(loan, at);
      out.daysOverdue = out.overdue ? daysBetween(loan.dueDate, localDay(at, config.timezone)) : 0;
    }
    return out;
  }

  /** All loans of a member, newest first (active and returned). */
  function listForMember(memberId) {
    return store
      .filter('loans', (l) => l.memberId === memberId)
      .sort((a, b) => b.checkedOutAt.localeCompare(a.checkedOutAt))
      .map(decorate);
  }

  function overdue() {
    const at = now();
    return store
      .filter('loans', (l) => fines.isOverdue(l, at))
      .sort((a, b) => a.dueDate.localeCompare(b.dueDate))
      .map(decorate);
  }

  const get = (id) => decorate(getRaw(id));

  return { checkout, checkin, get, getRaw, listForMember, activeFor, overdue };
}
