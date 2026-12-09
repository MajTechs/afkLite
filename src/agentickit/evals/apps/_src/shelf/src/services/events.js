// Append-only activity log (data/events.log, one JSON object per line).
// Librarians read it from GET /events. Payloads are redacted on the way in.
import fs from 'node:fs';
import path from 'node:path';
import { redact } from '../util/redact.js';

export function createEventService({ dataDir, now }) {
  const file = path.join(dataDir, 'events.log');

  function record(type, { actorId = null, ...data } = {}) {
    const event = { ts: now().toISOString(), type, actorId, data: redact(data) };
    fs.appendFileSync(file, `${JSON.stringify(event)}\n`);
    return event;
  }

  /** Newest first. Lines that fail to parse are skipped, not fatal. */
  function list({ type } = {}) {
    let text = '';
    try {
      text = fs.readFileSync(file, 'utf8');
    } catch (err) {
      if (err.code !== 'ENOENT') throw err;
    }
    const out = [];
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      try {
        const e = JSON.parse(line);
        if (!type || e.type === type) out.push(e);
      } catch {
        // TODO: count and surface corrupt lines somewhere
      }
    }
    return out.reverse();
  }

  return { record, list };
}
