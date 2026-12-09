import { requireRole } from '../http/auth.js';
import { ok } from '../http/respond.js';
import { pageParams, paginate } from '../util/paginate.js';

export function adminRoutes(router) {
  router.get('/health', requireRole('public'), async () => ok({ ok: true }));

  // GET /events?type=loan.returned&page=2
  router.get('/events', requireRole('librarian'), async (ctx) => {
    const events = ctx.services.events.list({ type: ctx.query.get('type') || undefined });
    return ok(paginate(events, pageParams(ctx.query)));
  });
}
