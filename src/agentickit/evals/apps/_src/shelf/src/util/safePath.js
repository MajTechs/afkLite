// The one place that turns user-supplied names into filesystem paths.
// See CONTRIBUTING.md: never path.join() a value that came from a request.
import path from 'node:path';

export class PathError extends Error {
  constructor(message) {
    super(message);
    this.name = 'PathError';
  }
}

/**
 * Resolve `untrusted` relative to `root` and guarantee the result stays inside
 * `root`. Throws PathError for absolute paths, traversal, NUL bytes and empty
 * names. Returns an absolute path.
 */
export function resolveInside(root, untrusted) {
  if (typeof untrusted !== 'string' || untrusted.length === 0) {
    throw new PathError('empty path');
  }
  if (untrusted.includes('\0')) {
    throw new PathError('invalid path');
  }
  if (path.isAbsolute(untrusted) || path.win32.isAbsolute(untrusted)) {
    throw new PathError('absolute paths are not allowed');
  }
  const base = path.resolve(root);
  const target = path.resolve(base, untrusted);
  const rel = path.relative(base, target);
  if (rel === '' || rel.startsWith('..') || path.isAbsolute(rel)) {
    throw new PathError('path escapes its directory');
  }
  return target;
}

/** A conservative file-name filter for names we generate ourselves. */
export function isPlainFileName(name) {
  return typeof name === 'string' && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(name) && !name.includes('..');
}
