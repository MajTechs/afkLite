// Structured logger: one JSON object per line. Everything passes through
// redact() so callers can hand it request headers without thinking twice.
import { redact } from './redact.js';

const LEVELS = { debug: 10, info: 20, warn: 30, error: 40, silent: 100 };

export function createLogger({ level = 'info', stream = process.stderr, now = () => new Date() } = {}) {
  const threshold = LEVELS[level] ?? LEVELS.info;
  const write = (lvl, msg, fields) => {
    if (LEVELS[lvl] < threshold) return;
    const entry = { ts: now().toISOString(), level: lvl, msg, ...redact(fields ?? {}) };
    stream.write(`${JSON.stringify(entry)}\n`);
  };
  return {
    debug: (msg, fields) => write('debug', msg, fields),
    info: (msg, fields) => write('info', msg, fields),
    warn: (msg, fields) => write('warn', msg, fields),
    error: (msg, fields) => write('error', msg, fields),
  };
}

/** Collects lines in memory; handy in tests. */
export function memoryStream() {
  const lines = [];
  return {
    lines,
    write(chunk) {
      lines.push(...String(chunk).split('\n').filter(Boolean));
      return true;
    },
    text() {
      return lines.join('\n');
    },
  };
}
