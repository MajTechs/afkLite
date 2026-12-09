// v1 -> v2
// Books used to carry a `copies: <number>` count and loans pointed at the
// book. Physical copies became their own collection (each with a barcode and
// status) and every loan now points at the copy that went out.
import crypto from 'node:crypto';

function barcode() {
  return `3${String(crypto.randomInt(0, 1e9)).padStart(9, '0')}`;
}

export default {
  version: 2,
  name: 'copies',
  up(data) {
    const copies = [];
    const books = data.books.map((book) => {
      const { copies: count = 1, ...rest } = book;
      for (let i = 0; i < count; i++) {
        copies.push({
          id: `c_${crypto.randomBytes(6).toString('hex')}`,
          bookId: book.id,
          barcode: barcode(),
          status: 'available',
        });
      }
      return rest;
    });

    const loans = data.loans.map((loan) => {
      if (loan.copyId) return loan;
      let copy = copies.find((c) => c.bookId === loan.bookId && c.status === 'available');
      if (!copy) {
        // More historic loans than copies: invent a withdrawn copy so the
        // history still resolves.
        copy = { id: `c_${crypto.randomBytes(6).toString('hex')}`, bookId: loan.bookId, barcode: barcode(), status: 'withdrawn' };
        copies.push(copy);
      }
      if (!loan.returnedAt) copy.status = 'onloan';
      return { ...loan, copyId: copy.id };
    });

    return { ...data, books, loans, copies };
  },
};
