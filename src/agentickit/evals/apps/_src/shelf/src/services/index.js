// Wires the services together. Used by createApp() and by the CLI, so both
// see exactly the same behaviour.
import { openStore } from '../storage/store.js';
import { createBookService } from './books.js';
import { createEventService } from './events.js';
import { createFineService } from './fines.js';
import { createHoldService } from './holds.js';
import { createLoanService } from './loans.js';
import { createMemberService } from './members.js';
import { createTokenService } from './tokens.js';
import { createUploadService } from './uploads.js';

export function createServices({ config, now = () => new Date(), log }) {
  const store = openStore(config.dataDir, { log, now });
  const events = createEventService({ dataDir: config.dataDir, now });
  const members = createMemberService({ store, now, events });
  const tokens = createTokenService({ store, config, now });
  const books = createBookService({ store, now, events });
  const fines = createFineService({ config });
  const holds = createHoldService({ store, config, now, events });
  const loans = createLoanService({ store, config, now, events, members, books, fines, holds });
  const uploads = createUploadService({ config, members, books, events });
  return { store, events, members, tokens, books, fines, holds, loans, uploads };
}
