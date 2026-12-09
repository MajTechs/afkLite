// Circulation desk: checkout, return, overdue list; holds.
import { assertSelfOrLibrarian, requireRole } from '../http/auth.js';
import { badRequest } from '../http/errors.js';
import { created, ok } from '../http/respond.js';

export function loanRoutes(router) {
  // { memberId, copyId } or { memberId, barcode }
  router.post('/loans', requireRole('librarian'), async (ctx) => {
    const { memberId, copyId, barcode } = await ctx.json();
    if (typeof memberId !== 'string') throw badRequest('memberId is required');
    if (!copyId && !barcode) throw badRequest('copyId or barcode is required');
    const loan = ctx.services.loans.checkout({ memberId, copyId, barcode }, ctx.member);
    return created({ loan });
  });

  router.get('/loans/overdue', requireRole('librarian'), async (ctx) => ok({ loans: ctx.services.loans.overdue() }));

  router.get('/loans/:id', requireRole('member'), async (ctx) => {
    const loan = ctx.services.loans.get(ctx.params.id);
    assertSelfOrLibrarian(ctx, loan.memberId);
    return ok({ loan });
  });

  router.post('/loans/:id/return', requireRole('librarian'), async (ctx) => {
    const loan = ctx.services.loans.checkin(ctx.params.id, ctx.member);
    return ok({ loan, fineCents: loan.fineCents });
  });

  router.post('/holds', requireRole('member'), async (ctx) => {
    const { bookId } = await ctx.json();
    if (typeof bookId !== 'string') throw badRequest('bookId is required');
    const hold = ctx.services.holds.place({ memberId: ctx.member.id, bookId }, ctx.member);
    return created({ hold });
  });

  router.delete('/holds/:id', requireRole('member'), async (ctx) => {
    const hold = ctx.services.holds.getRaw(ctx.params.id);
    assertSelfOrLibrarian(ctx, hold.memberId);
    return ok({ hold: ctx.services.holds.cancel(hold.id, ctx.member) });
  });
}
