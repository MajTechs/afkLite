// Member administration (librarians).
import { requireRole } from '../http/auth.js';
import { created, ok } from '../http/respond.js';
import { pageParams, paginate } from '../util/paginate.js';

export function memberRoutes(router) {
  router.get('/members', requireRole('librarian'), async (ctx) => {
    const list = ctx.services.members.list({ q: ctx.query.get('q') });
    return ok(paginate(list, pageParams(ctx.query)));
  });

  router.post('/members', requireRole('librarian'), async (ctx) => {
    const member = ctx.services.members.create(await ctx.json(), ctx.member);
    return created({ member });
  });

  router.get('/members/:id', requireRole('librarian'), async (ctx) =>
    ok({ member: ctx.services.members.get(ctx.params.id) }),
  );

  router.patch('/members/:id', requireRole('librarian'), async (ctx) => {
    const patch = await ctx.json();
    const member = ctx.services.members.update(ctx.params.id, patch, ctx.member);
    if (patch.active === false) ctx.services.tokens.revokeAllFor(member.id);
    return ok({ member });
  });

  router.post('/members/:id/payments', requireRole('librarian'), async (ctx) => {
    const { amountCents } = await ctx.json();
    const member = ctx.services.members.recordPayment(ctx.params.id, amountCents, ctx.member);
    return ok({ member });
  });
}
