// API tokens. The plaintext token is shown exactly once, when issued; only an
// HMAC of it (keyed with config.tokenPepper) is stored.
import crypto from 'node:crypto';
import { newId } from '../util/ids.js';
import { addDaysToInstant } from '../util/dates.js';

export function createTokenService({ store, config, now }) {
  const hash = (token) => crypto.createHmac('sha256', config.tokenPepper).update(token).digest();

  function issue(memberId, { label = 'api' } = {}) {
    const token = `shl_${crypto.randomBytes(20).toString('hex')}`;
    const issuedAt = now();
    const record = {
      id: newId('token'),
      memberId,
      label,
      hash: hash(token).toString('hex'),
      createdAt: issuedAt.toISOString(),
      expiresAt: addDaysToInstant(issuedAt, config.tokenTtlDays).toISOString(),
      revokedAt: null,
    };
    store.insert('tokens', record);
    return { token, id: record.id, expiresAt: record.expiresAt };
  }

  function findRecord(token) {
    if (typeof token !== 'string' || !token.startsWith('shl_')) return null;
    const presented = hash(token);
    let found = null;
    // Compare against every record so timing does not depend on position.
    for (const rec of store.all('tokens')) {
      const stored = Buffer.from(rec.hash, 'hex');
      if (stored.length === presented.length && crypto.timingSafeEqual(stored, presented)) found = rec;
    }
    return found;
  }

  /** Returns the member a token belongs to, or null if invalid/expired/revoked. */
  function authenticate(token) {
    const rec = findRecord(token);
    if (!rec || rec.revokedAt) return null;
    if (Date.parse(rec.expiresAt) <= now().getTime()) return null;
    const member = store.get('members', rec.memberId);
    if (!member || member.active === false) return null;
    return member;
  }

  function revoke(token) {
    const rec = findRecord(token);
    if (rec && !rec.revokedAt) store.update('tokens', rec.id, { revokedAt: now().toISOString() });
    return Boolean(rec);
  }

  function revokeAllFor(memberId) {
    const ts = now().toISOString();
    for (const rec of store.filter('tokens', (t) => t.memberId === memberId && !t.revokedAt)) {
      store.update('tokens', rec.id, { revokedAt: ts });
    }
  }

  return { issue, authenticate, revoke, revokeAllFor };
}
