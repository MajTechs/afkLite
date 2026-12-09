// Data-dir migrations. The on-disk format version lives in meta.json and is
// documented in data/SCHEMA.md.
//
// Rules (see CONTRIBUTING.md):
//   * steps are applied in order, each one moves the data from version N-1 to N
//   * a step that has shipped is never edited -- data dirs in the wild have
//     already run it. To change the format, add a new step and bump
//     CURRENT_VERSION.
//   * steps are pure functions of the in-memory data; this file does the I/O.
import fs from 'node:fs';
import path from 'node:path';
import { COLLECTIONS } from './collections.js';
import { readJsonFile, writeJsonAtomic } from './files.js';
import step001 from './migrations/001-initial.js';
import step002 from './migrations/002-copies.js';
import step003 from './migrations/003-book-defaults.js';

export const STEPS = Object.freeze([step001, step002, step003]);
export const CURRENT_VERSION = STEPS.length;

export function readVersion(dataDir) {
  const meta = readJsonFile(path.join(dataDir, 'meta.json'), null);
  if (meta === null) return 0;
  if (!Number.isInteger(meta.version) || meta.version < 0) {
    throw new Error('meta.json has no valid version');
  }
  return meta.version;
}

/** Apply every step after `fromVersion` to `data` (an object of collection arrays). */
export function migrateData(data, fromVersion, ctx) {
  let out = data;
  for (const step of STEPS) {
    if (step.version <= fromVersion) continue;
    out = step.up(out, ctx);
  }
  return out;
}

function backup(dataDir, fromVersion, now) {
  const stamp = now().toISOString().replace(/[:.]/g, '-');
  const dir = path.join(dataDir, 'backups', `v${fromVersion}-${stamp}`);
  fs.mkdirSync(dir, { recursive: true });
  for (const f of fs.readdirSync(dataDir)) {
    if (f.endsWith('.json')) fs.copyFileSync(path.join(dataDir, f), path.join(dir, f));
  }
  return dir;
}

/** Migrate a data dir in place (after taking a backup). Returns the new version. */
export function migrateDir(dataDir, { log, now = () => new Date() } = {}) {
  const from = readVersion(dataDir);
  if (from === CURRENT_VERSION) return from;
  const data = {};
  for (const name of COLLECTIONS) {
    const docs = readJsonFile(path.join(dataDir, `${name}.json`), null);
    if (docs !== null) data[name] = docs;
  }
  const backupDir = backup(dataDir, from, now);
  const migrated = migrateData(data, from, { now: now().toISOString() });
  for (const name of COLLECTIONS) {
    writeJsonAtomic(path.join(dataDir, `${name}.json`), migrated[name] ?? []);
  }
  writeJsonAtomic(path.join(dataDir, 'meta.json'), { version: CURRENT_VERSION });
  log?.info('migrated data dir', { dataDir, from, to: CURRENT_VERSION, backupDir });
  return CURRENT_VERSION;
}
