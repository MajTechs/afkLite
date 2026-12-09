import crypto from 'node:crypto';
import { badRequest, conflict, notFound } from '../http/errors.js';
import { newId } from '../util/ids.js';

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const SCRYPT_KEYLEN = 32;

export function hashPassword(password) {
  const salt = crypto.randomBytes(16);
  const key = crypto.scryptSync(password, salt, SCRYPT_KEYLEN);
  return `scrypt$${salt.toString('hex')}$${key.toString('hex')}`;
}

export function verifyPassword(password, stored) {
  if (typeof stored !== 'string') return false;
  const [scheme, saltHex, keyHex] = stored.split('$');
  if (scheme !== 'scrypt' || !saltHex || !keyHex) return false;
  const expected = Buffer.from(keyHex, 'hex');
  const actual = crypto.scryptSync(String(password), Buffer.from(saltHex, 'hex'), expected.length);
  return crypto.timingSafeEqual(expected, actual);
}

/** What leaves the service boundary. Never includes the password hash. */
export function publicMember(m) {
  if (!m) return null;
  const { passwordHash, ...rest } = m;
  return rest;
}

export function createMemberService({ store, now, events }) {
  function normaliseEmail(email) {
    if (typeof email !== 'string' || !EMAIL_RE.test(email.trim())) throw badRequest('a valid email is required');
    return email.trim().toLowerCase();
  }

  function create({ name, email, role = 'member', password } = {}, actor = null) {
    if (typeof name !== 'string' || !name.trim()) throw badRequest('name is required');
    const normalised = normaliseEmail(email);
    if (!['member', 'librarian'].includes(role)) throw badRequest('role must be member or librarian');
    if (password !== undefined && (typeof password !== 'string' || password.length < 8)) {
      throw badRequest('password must be at least 8 characters');
    }
    if (store.find('members', (m) => m.email === normalised)) throw conflict('a member with that email already exists');
    const member = {
      id: newId('member'),
      name: name.trim(),
      email: normalised,
      role,
      active: true,
      balanceCents: 0,
      avatar: null,
      passwordHash: password ? hashPassword(password) : null,
      createdAt: now().toISOString(),
    };
    store.insert('members', member);
    events.record('member.created', { actorId: actor?.id ?? null, memberId: member.id, role });
    return publicMember(member);
  }

  function getRaw(id) {
    const m = store.get('members', id);
    if (!m) throw notFound('member not found');
    return m;
  }

  const get = (id) => publicMember(getRaw(id));

  function findByEmail(email) {
    const e = String(email ?? '').trim().toLowerCase();
    return publicMember(store.find('members', (m) => m.email === e));
  }

  function list({ q } = {}) {
    const needle = (q ?? '').trim().toLowerCase();
    return store
      .all('members')
      .filter((m) => !needle || m.name.toLowerCase().includes(needle) || m.email.includes(needle))
      .sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id))
      .map(publicMember);
  }

  function update(id, patch, actor) {
    const m = getRaw(id);
    const changes = {};
    if (patch.name !== undefined) {
      if (typeof patch.name !== 'string' || !patch.name.trim()) throw badRequest('name must not be empty');
      changes.name = patch.name.trim();
    }
    if (patch.email !== undefined) {
      const e = normaliseEmail(patch.email);
      if (e !== m.email && store.find('members', (x) => x.email === e)) throw conflict('email already in use');
      changes.email = e;
    }
    if (patch.active !== undefined) {
      if (typeof patch.active !== 'boolean') throw badRequest('active must be a boolean');
      changes.active = patch.active;
    }
    if (patch.password !== undefined) {
      if (typeof patch.password !== 'string' || patch.password.length < 8) {
        throw badRequest('password must be at least 8 characters');
      }
      changes.passwordHash = hashPassword(patch.password);
    }
    const updated = store.update('members', id, changes);
    events.record('member.updated', { actorId: actor?.id ?? null, memberId: id, fields: Object.keys(changes) });
    return publicMember(updated);
  }

  /** Returns the member for valid credentials, otherwise null. */
  function login(email, password) {
    const e = String(email ?? '').trim().toLowerCase();
    const m = store.find('members', (x) => x.email === e);
    // Verify against a dummy hash for unknown emails so timing does not leak.
    const ok = verifyPassword(password ?? '', m?.passwordHash ?? DUMMY_HASH);
    if (!m || !ok || m.active === false) return null;
    return publicMember(m);
  }

  function adjustBalance(id, deltaCents) {
    const m = getRaw(id);
    return publicMember(store.update('members', id, { balanceCents: m.balanceCents + deltaCents }));
  }

  function recordPayment(id, amountCents, actor) {
    if (!Number.isInteger(amountCents) || amountCents <= 0) throw badRequest('amountCents must be a positive integer');
    const m = getRaw(id);
    if (amountCents > m.balanceCents) throw badRequest('payment is larger than the outstanding balance');
    const updated = adjustBalance(id, -amountCents);
    events.record('fine.paid', { actorId: actor?.id ?? null, memberId: id, amountCents });
    return updated;
  }

  function setAvatar(id, filename) {
    getRaw(id);
    return publicMember(store.update('members', id, { avatar: filename }));
  }

  return { create, get, getRaw, findByEmail, list, update, login, adjustBalance, recordPayment, setAvatar };
}

const DUMMY_HASH = hashPassword(crypto.randomBytes(12).toString('hex'));
