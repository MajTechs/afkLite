// Shared test scaffolding: a fresh data dir, a controllable clock, an app,
// and a librarian + member with tokens.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createApp } from '../src/app.js';
import { loadConfig } from '../src/config.js';
import { createLogger, memoryStream } from '../src/util/log.js';

export const PNG = Buffer.from('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489', 'hex');

export function tmpDir(t, prefix = 'shelf-test-') {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

export function makeClock(start = '2026-03-02T15:00:00Z') {
  let current = new Date(start);
  return {
    now: () => new Date(current),
    set(iso) {
      current = new Date(iso);
    },
    advanceDays(days) {
      current = new Date(current.getTime() + days * 86_400_000);
    },
  };
}

export function setup(t, { config: overrides = {}, start, dataDir } = {}) {
  const dir = dataDir ?? tmpDir(t);
  const clock = makeClock(start);
  const logStream = memoryStream();
  const config = loadConfig({}, { dataDir: dir, tokenPepper: 'test-pepper', tokenTtlDays: 400, ...overrides });
  const log = createLogger({ level: 'debug', stream: logStream, now: clock.now });
  const app = createApp({ config, now: clock.now, log });
  const { members, tokens } = app.services;

  const librarian = members.create({ name: 'Lena Librarian', email: 'lena@example.org', role: 'librarian' });
  const member = members.create({ name: 'Max Member', email: 'max@example.org' });
  const ctx = {
    app,
    clock,
    config,
    dataDir: dir,
    logStream,
    librarian,
    member,
    librarianToken: tokens.issue(librarian.id).token,
    memberToken: tokens.issue(member.id).token,
    call: (method, url, opts = {}) => app.inject({ method, url, ...opts }),
    addMember(name, email = `${name.toLowerCase().replace(/\W+/g, '.')}@example.org`) {
      const m = members.create({ name, email });
      return { ...m, token: tokens.issue(m.id).token };
    },
    addBook(fields = {}) {
      return app.services.books.create({ title: 'Untitled', author: 'Anon', copies: 1, ...fields });
    },
    firstCopy(bookId) {
      return app.services.books.copiesOf(bookId)[0];
    },
    async checkout(memberId, copyId) {
      const res = await ctx.call('POST', '/loans', { token: ctx.librarianToken, body: { memberId, copyId } });
      if (res.status !== 201) throw new Error(`checkout failed: ${res.status} ${res.text}`);
      return res.body.loan;
    },
    async checkin(loanId) {
      const res = await ctx.call('POST', `/loans/${loanId}/return`, { token: ctx.librarianToken });
      if (res.status !== 200) throw new Error(`return failed: ${res.status} ${res.text}`);
      return res.body;
    },
  };
  return ctx;
}
