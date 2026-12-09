// Holds queue. A member can place a hold on a book when no copy is on the
// shelf. When a copy comes back it is set aside ("onhold") for the member who
// has been waiting longest; they then have config.holdPickupDays to collect it.
import { conflict, notFound } from '../http/errors.js';
import { addDaysToInstant } from '../util/dates.js';
import { newId } from '../util/ids.js';

const ACTIVE = ['waiting', 'ready'];

export function createHoldService({ store, config, now, events }) {
  function getRaw(id) {
    const hold = store.get('holds', id);
    if (!hold) throw notFound('hold not found');
    return hold;
  }

  /** Waiting holds for a book, first come first served. */
  function queueFor(bookId) {
    return store
      .filter('holds', (h) => h.bookId === bookId && h.status === 'waiting')
      .sort((a, b) => a.createdAt.localeCompare(b.createdAt) || a.seq - b.seq);
  }

  function place({ memberId, bookId }, actor) {
    const book = store.get('books', bookId);
    if (!book) throw notFound('book not found');
    if (store.find('holds', (h) => h.bookId === bookId && h.memberId === memberId && ACTIVE.includes(h.status))) {
      throw conflict('you already have a hold on this book');
    }
    if (store.find('loans', (l) => l.bookId === bookId && l.memberId === memberId && !l.returnedAt)) {
      throw conflict('you already have this book');
    }
    if (store.find('copies', (c) => c.bookId === bookId && c.status === 'available')) {
      throw conflict('a copy is available on the shelf');
    }
    const hold = {
      id: newId('hold'),
      seq: store.all('holds').length + 1,
      bookId,
      memberId,
      status: 'waiting',
      createdAt: now().toISOString(),
      copyId: null,
      readyAt: null,
      expiresAt: null,
    };
    store.insert('holds', hold);
    events.record('hold.placed', { actorId: actor?.id ?? null, holdId: hold.id, bookId, memberId });
    return hold;
  }

  /** Give a copy that just came back to the next person in line, or shelve it. */
  function onCopyReturned(copy) {
    const [next] = queueFor(copy.bookId);
    if (!next) {
      store.update('copies', copy.id, { status: 'available' });
      return null;
    }
    const at = now();
    const ready = store.update('holds', next.id, {
      status: 'ready',
      copyId: copy.id,
      readyAt: at.toISOString(),
      expiresAt: addDaysToInstant(at, config.holdPickupDays).toISOString(),
    });
    store.update('copies', copy.id, { status: 'onhold' });
    events.record('hold.ready', { holdId: next.id, memberId: next.memberId, copyId: copy.id });
    return ready;
  }

  function cancel(holdId, actor) {
    const hold = getRaw(holdId);
    if (!ACTIVE.includes(hold.status)) throw conflict(`hold is already ${hold.status}`);
    const updated = store.update('holds', hold.id, { status: 'cancelled' });
    if (hold.status === 'ready' && hold.copyId) {
      store.update('copies', hold.copyId, { status: 'available' });
    }
    events.record('hold.cancelled', { actorId: actor?.id ?? null, holdId: hold.id });
    return updated;
  }

  /** Ready holds nobody collected in time. Run daily (`shelf expire-holds`). */
  function expireUncollected() {
    const at = now().getTime();
    const expired = store.filter('holds', (h) => h.status === 'ready' && Date.parse(h.expiresAt) < at);
    for (const hold of expired) {
      store.update('holds', hold.id, { status: 'expired' });
      store.update('copies', hold.copyId, { status: 'available' });
      events.record('hold.expired', { holdId: hold.id, memberId: hold.memberId });
    }
    return expired.length;
  }

  function readyHoldForCopy(copyId) {
    return store.find('holds', (h) => h.copyId === copyId && h.status === 'ready');
  }

  function markFulfilled(holdId) {
    return store.update('holds', holdId, { status: 'fulfilled' });
  }

  /** A member's active holds; waiting ones include their place in the queue. */
  function listForMember(memberId) {
    return store
      .filter('holds', (h) => h.memberId === memberId && ACTIVE.includes(h.status))
      .sort((a, b) => a.createdAt.localeCompare(b.createdAt))
      .map((h) => {
        if (h.status !== 'waiting') return { ...h, position: null };
        const position = queueFor(h.bookId).findIndex((q) => q.id === h.id) + 1;
        return { ...h, position };
      });
  }

  return { place, cancel, onCopyReturned, expireUncollected, readyHoldForCopy, markFulfilled, listForMember, getRaw, queueFor };
}
