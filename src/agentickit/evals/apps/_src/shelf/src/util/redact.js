// Strip credentials before anything is logged or written to the event log.

const SENSITIVE_KEYS = new Set([
  'authorization',
  'password',
  'passwordhash',
  'token',
  'tokenhash',
  'secret',
  'cookie',
  'set-cookie',
]);

const TOKEN_RE = /\bshl_[A-Za-z0-9]{8,}\b/g;
const BEARER_RE = /\b(Bearer)\s+[^\s"']+/gi;

export const REDACTED = '[redacted]';

function redactString(s) {
  return s.replace(BEARER_RE, `$1 ${REDACTED}`).replace(TOKEN_RE, REDACTED);
}

/**
 * Return a deep copy of `value` with sensitive keys masked and anything that
 * looks like a bearer token removed from strings. Safe on cycles.
 */
export function redact(value, seen = new WeakSet()) {
  if (typeof value === 'string') return redactString(value);
  if (value === null || typeof value !== 'object') return value;
  if (value instanceof Error) {
    return { name: value.name, message: redactString(value.message) };
  }
  if (seen.has(value)) return '[circular]';
  seen.add(value);
  if (Array.isArray(value)) return value.map((v) => redact(v, seen));
  const out = {};
  for (const [k, v] of Object.entries(value)) {
    out[k] = SENSITIVE_KEYS.has(k.toLowerCase()) ? REDACTED : redact(v, seen);
  }
  return out;
}
