// Sign-in and "my account" endpoints.
import { requireRole } from '../http/auth.js';
import { badRequest, unauthorized } from '../http/errors.js';
import { contentTypeOf, created, ok } from '../http/respond.js';

export function accountRoutes(router) {
  router.post('/auth/login', requireRole('public'), async (ctx) => {
    const { email, password } = await ctx.json();
    if (typeof email !== 'string' || typeof password !== 'string') throw badRequest('email and password are required');
    const member = ctx.services.members.login(email, password);
    if (!member) {
      ctx.log.warn('login failed', { email });
      throw unauthorized('wrong email or password');
    }
    const issued = ctx.services.tokens.issue(member.id, { label: 'login' });
    return created({ token: issued.token, expiresAt: issued.expiresAt, member });
  });

  router.post('/auth/logout', requireRole('member'), async (ctx) => {
    const token = ctx.req.headers.authorization.replace(/^Bearer\s+/i, '').trim();
    ctx.services.tokens.revoke(token);
    return ok({ ok: true });
  });

  router.get('/me', requireRole('member'), async (ctx) => ok({ member: ctx.services.members.get(ctx.member.id) }));

  router.get('/me/loans', requireRole('member'), async (ctx) =>
    ok({ loans: ctx.services.loans.listForMember(ctx.member.id) }),
  );

  router.get('/me/holds', requireRole('member'), async (ctx) =>
    ok({ holds: ctx.services.holds.listForMember(ctx.member.id) }),
  );

  // Body is the raw image; Content-Type says which kind.
  router.put('/me/avatar', requireRole('member'), async (ctx) => {
    const buffer = await ctx.raw();
    const avatar = ctx.services.uploads.saveAvatar(ctx.member.id, buffer, contentTypeOf(ctx.req));
    return ok({ avatar });
  });
}
