// JSON-file document store. One file per collection under the data dir, an
// in-memory cache that is invalidated when the file changes on disk (the CLI
// and the server may both touch the same data dir), atomic writes.
import fs from 'node:fs';
import path from 'node:path';
import { fileStamp, readJsonFile, writeJsonAtomic } from './files.js';
import { CURRENT_VERSION, migrateDir, readVersion } from './migrate.js';
import { COLLECTIONS } from './collections.js';

export { COLLECTIONS };

function initDataDir(dataDir) {
  for (const name of COLLECTIONS) {
    const file = path.join(dataDir, `${name}.json`);
    if (!fs.existsSync(file)) writeJsonAtomic(file, []);
  }
  writeJsonAtomic(path.join(dataDir, 'meta.json'), { version: CURRENT_VERSION });
}

function looksEmpty(dataDir) {
  return !fs.readdirSync(dataDir).some((f) => f.endsWith('.json'));
}

export function openStore(dataDir, { log, now = () => new Date() } = {}) {
  fs.mkdirSync(dataDir, { recursive: true });
  if (looksEmpty(dataDir)) {
    initDataDir(dataDir);
    log?.info('initialised data dir', { dataDir, version: CURRENT_VERSION });
  } else {
    const version = readVersion(dataDir);
    if (version > CURRENT_VERSION) {
      throw new Error(`data dir is version ${version}, this build understands up to ${CURRENT_VERSION}`);
    }
    if (version < CURRENT_VERSION) migrateDir(dataDir, { log, now });
  }

  const cache = new Map(); // name -> { stamp, docs }

  function fileFor(name) {
    if (!COLLECTIONS.includes(name)) throw new Error(`unknown collection: ${name}`);
    return path.join(dataDir, `${name}.json`);
  }

  function load(name) {
    const file = fileFor(name);
    const stamp = fileStamp(file);
    const hit = cache.get(name);
    if (hit && hit.stamp === stamp) return hit.docs;
    const docs = readJsonFile(file, []);
    if (!Array.isArray(docs)) throw new Error(`corrupt collection ${file}: expected an array`);
    cache.set(name, { stamp, docs });
    return docs;
  }

  function persist(name) {
    const file = fileFor(name);
    const docs = cache.get(name).docs;
    writeJsonAtomic(file, docs);
    cache.set(name, { stamp: fileStamp(file), docs });
  }

  return {
    dataDir,
    all(name) {
      return load(name).slice();
    },
    get(name, id) {
      return load(name).find((d) => d.id === id) ?? null;
    },
    find(name, pred) {
      return load(name).find(pred) ?? null;
    },
    filter(name, pred) {
      return load(name).filter(pred);
    },
    insert(name, doc) {
      load(name).push(doc);
      persist(name);
      return doc;
    },
    update(name, id, patch) {
      const docs = load(name);
      const idx = docs.findIndex((d) => d.id === id);
      if (idx === -1) throw new Error(`${name}/${id} does not exist`);
      docs[idx] = { ...docs[idx], ...patch };
      persist(name);
      return docs[idx];
    },
    remove(name, pred) {
      const docs = load(name);
      const keep = docs.filter((d) => !pred(d));
      const removed = docs.length - keep.length;
      if (removed) {
        cache.get(name).docs = keep;
        persist(name);
      }
      return removed;
    },
  };
}
