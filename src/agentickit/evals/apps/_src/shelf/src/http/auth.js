// Authentication (bearer tokens) and the role guard every route starts with.
import { ROLE_GUARD } from './router.js';
import { forbidden, unauthorized } from './errors.js';

export const ROLES = Object.freeze(['public', 'member', 'librarian']);

function bearerToken(req) {
  const header = req.headers.authorization;
  if (typeof header !== 'string') return null;
  const m = /^Bearer\s+(\S+)$/i.exec(header.trim());
  return m ? m[1] : null;
}

/**
 * requireRole('public')    anyone; ctx.member is set if a valid token was sent
 * requireRole('member')    any signed-in account (members and librarians)
 * requireRole('librarian') staff only
 */
export function requireRole(role) {
  if (!ROLES.includes(role)) throw new Error(`unknown role: ${role}`);
  const guard = async (ctx) => {
    const token = bearerToken(ctx.req);
    const member = token ? ctx.services.tokens.authenticate(token) : null;
    if (token && !member && role !== 'public') throw unauthorized('invalid or expired token');
    ctx.member = member;
    if (role === 'public') return;
    if (!member) throw unauthorized();
    if (role === 'librarian' && member.role !== 'librarian') throw forbidden('librarians only');
  };
  guard[ROLE_GUARD] = role;
  return guard;
}

/** For routes that act on a member's own resource: the owner or a librarian. */
export function assertSelfOrLibrarian(ctx, memberId) {
  if (ctx.member.role === 'librarian') return;
  if (ctx.member.id !== memberId) throw forbidden();
}
