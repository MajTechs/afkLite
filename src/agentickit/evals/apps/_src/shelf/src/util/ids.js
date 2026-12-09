import crypto from 'node:crypto';

const PREFIX = {
  member: 'm',
  book: 'b',
  copy: 'c',
  loan: 'l',
  hold: 'h',
  token: 't',
};

/** Short random ids like `b_3f9a1c2e7d10`. Not secret, just unique. */
export function newId(kind) {
  const p = PREFIX[kind];
  if (!p) throw new Error(`unknown id kind: ${kind}`);
  return `${p}_${crypto.randomBytes(6).toString('hex')}`;
}

/** Barcodes are printed on labels, so keep them numeric and 10 digits. */
export function newBarcode() {
  const n = crypto.randomInt(0, 1e9);
  return `3${String(n).padStart(9, '0')}`;
}
