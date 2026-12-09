#!/usr/bin/env node
// shelf command line. Reads configuration from the environment (src/config.js).
import fs from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { createServer } from '../src/app.js';
import { loadConfig } from '../src/config.js';
import { createServices } from '../src/services/index.js';
import { CURRENT_VERSION, migrateDir, readVersion } from '../src/storage/migrate.js';
import { createLogger } from '../src/util/log.js';

const USAGE = `usage: shelf <command> [options]

commands:
  serve                              start the HTTP API on $SHELF_PORT
  init                               create an empty data dir
  migrate                            upgrade the data dir to the current format
  add-member --name N --email E [--role member|librarian] [--password P]
  token <email>                      issue an API token for a member
  import-books <file.csv>            import books from a CSV file
  overdue                            list overdue loans
  expire-holds                       expire ready holds nobody collected
  events [--type T] [--limit N]      print recent events
`;

function fail(message, code = 1) {
  process.stderr.write(`shelf: ${message}\n`);
  process.exit(code);
}

function open(config) {
  const log = createLogger({ level: config.logLevel === 'info' ? 'warn' : config.logLevel });
  return createServices({ config, log });
}

const commands = {
  serve(config) {
    const log = createLogger({ level: config.logLevel });
    const server = createServer({ config, log });
    server.listen(config.port, () => log.info('listening', { port: config.port, dataDir: config.dataDir }));
    const stop = () => server.close(() => process.exit(0));
    process.on('SIGINT', stop);
    process.on('SIGTERM', stop);
  },

  init(config) {
    open(config);
    console.log(`data dir ready: ${config.dataDir} (format v${CURRENT_VERSION})`);
  },

  migrate(config) {
    if (!fs.existsSync(path.join(config.dataDir))) fail(`no data dir at ${config.dataDir}`);
    const from = readVersion(config.dataDir);
    if (from === CURRENT_VERSION) {
      console.log(`already at v${CURRENT_VERSION}`);
      return;
    }
    migrateDir(config.dataDir, { log: createLogger({ level: config.logLevel }) });
    console.log(`migrated v${from} -> v${CURRENT_VERSION}`);
  },

  'add-member'(config, argv) {
    const { values } = parseArgs({
      args: argv,
      options: {
        name: { type: 'string' },
        email: { type: 'string' },
        role: { type: 'string', default: 'member' },
        password: { type: 'string' },
      },
    });
    const member = open(config).members.create(values);
    console.log(`${member.id}\t${member.email}\t${member.role}`);
  },

  token(config, argv) {
    const [email] = argv;
    if (!email) fail('token needs an email');
    const services = open(config);
    const member = services.members.findByEmail(email);
    if (!member) fail(`no member with email ${email}`);
    const issued = services.tokens.issue(member.id, { label: 'cli' });
    // Printed once, never logged.
    console.log(issued.token);
  },

  'import-books'(config, argv) {
    const [file] = argv;
    if (!file) fail('import-books needs a CSV file');
    const text = fs.readFileSync(file, 'utf8');
    try {
      const books = open(config).books.importCsv(text);
      console.log(`imported ${books.length} books`);
    } catch (err) {
      if (err.name === 'CsvError') fail(`${file}: ${err.message}`);
      throw err;
    }
  },

  overdue(config) {
    const services = open(config);
    const loans = services.loans.overdue();
    if (loans.length === 0) {
      console.log('no overdue loans');
      return;
    }
    for (const loan of loans) {
      const member = services.members.get(loan.memberId);
      console.log(`${loan.dueDate}\t${loan.daysOverdue}d\t${member.email}\t${loan.title}`);
    }
  },

  'expire-holds'(config) {
    const n = open(config).holds.expireUncollected();
    console.log(`expired ${n} hold${n === 1 ? '' : 's'}`);
  },

  events(config, argv) {
    const { values } = parseArgs({
      args: argv,
      options: { type: { type: 'string' }, limit: { type: 'string', default: '20' } },
    });
    const list = open(config).events.list({ type: values.type }).slice(0, Number(values.limit));
    for (const e of list) console.log(`${e.ts}\t${e.type}\t${JSON.stringify(e.data)}`);
  },
};

async function main() {
  const [command, ...rest] = process.argv.slice(2);
  if (!command || command === '--help' || command === '-h') {
    process.stdout.write(USAGE);
    return;
  }
  const run = commands[command];
  if (!run) fail(`unknown command: ${command}\n\n${USAGE}`, 2);
  let config;
  try {
    config = loadConfig(process.env);
  } catch (err) {
    fail(err.message);
  }
  try {
    await run(config, rest);
  } catch (err) {
    fail(err.expose ? err.message : `unexpected error: ${err.message}`);
  }
}

main();
