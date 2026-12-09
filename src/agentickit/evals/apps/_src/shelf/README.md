# shelf

A small lending service for community libraries: members, books and their
physical copies, loans with due dates and fines, a holds queue, and a JSON
HTTP API. No database and no dependencies — data lives in JSON files in a
directory you choose, and everything runs on Node 20+.

## Quick start

```sh
export SHELF_DATA_DIR=./data
export SHELF_TOKEN_PEPPER="$(node -e 'console.log(crypto.randomBytes(32).toString("hex"))')"
node bin/shelf.js init
node bin/shelf.js add-member --name "Front Desk" --email desk@library.example --role librarian --password 'change me now'
node bin/shelf.js import-books tests/fixtures/books.csv
node bin/shelf.js serve            # http://localhost:8080
```

Sign in with `POST /auth/login` and send the returned token as
`Authorization: Bearer <token>`, or mint one with `node bin/shelf.js token <email>`.

## Tests

```sh
node --test
```

Tests drive the app in-process through `app.inject()`; nothing listens on a
port. `tests/helpers.js` sets up a fresh data dir, a controllable clock and a
librarian and member.

## Configuration

All settings come from the environment (see `src/config.js`):

| variable             | default            | |
|----------------------|--------------------|---|
| `SHELF_DATA_DIR`     | `./data`           | JSON files, event log |
| `SHELF_UPLOADS_DIR`  | `<data>/uploads`   | avatars and covers |
| `SHELF_PORT`         | `8080`             | |
| `SHELF_TIMEZONE`     | `UTC`              | IANA zone; due dates are calendar days here |
| `SHELF_TOKEN_PEPPER` | –                  | secret for token hashes; **required** when `NODE_ENV=production` |
| `SHELF_TOKEN_TTL_DAYS` | `30`             | |
| `SHELF_LOG_LEVEL`    | `info`             | logs are JSON lines on stderr |

Lending rules: 14-day loans, at most 5 books out, 25¢ per day late, members
with $5 or more in unpaid fines cannot borrow, holds wait 3 days for pickup.

## API

Every response is JSON except images. Errors look like
`{"error": {"code": "conflict", "message": "copy is onloan"}}`. List endpoints
take `?page=` (1-based) and `?pageSize=` (max 100) and answer
`{items, page, pageSize, total, totalPages}`.

| method | path | who | |
|---|---|---|---|
| GET | `/health` | anyone | |
| POST | `/auth/login` | anyone | `{email, password}` → `{token, expiresAt, member}` |
| POST | `/auth/logout` | signed in | revokes the token used |
| GET | `/me` | signed in | own profile incl. `balanceCents`, `avatar` |
| GET | `/me/loans` | signed in | own loans, newest first, incl. returned |
| GET | `/me/holds` | signed in | own active holds with queue `position` |
| PUT | `/me/avatar` | signed in | raw png/jpeg/webp body → `{avatar: "<filename>"}` |
| GET | `/members` | librarian | `?q=` name/email search, paginated |
| POST | `/members` | librarian | `{name, email, role?, password?}` |
| GET/PATCH | `/members/:id` | librarian | |
| POST | `/members/:id/payments` | librarian | `{amountCents}` |
| GET | `/books` | signed in | `?q=&language=&available=1`, paginated |
| POST | `/books` | librarian | `{title, author, isbn?, year?, language?, format?, tags?, copies?}` |
| POST | `/books/import` | librarian | `text/csv` body: `title,author,isbn,year,copies,language` |
| GET/PATCH | `/books/:id` | signed in / librarian | |
| GET/POST | `/books/:id/copies` | librarian | |
| GET/PUT | `/books/:id/cover` | signed in / librarian | |
| POST | `/loans` | librarian | `{memberId, copyId}` or `{memberId, barcode}` |
| GET | `/loans/overdue` | librarian | |
| GET | `/loans/:id` | owner or librarian | |
| POST | `/loans/:id/return` | librarian | → `{loan, fineCents}` |
| POST | `/holds` | signed in | `{bookId}` |
| DELETE | `/holds/:id` | owner or librarian | |
| GET | `/events` | librarian | activity log, `?type=` |

## Using it as a library

```js
import { createApp, createServer } from './src/app.js';
import { loadConfig } from './src/config.js';

const app = createApp({ config: loadConfig(process.env), now: () => new Date() });
const res = await app.inject({ method: 'GET', url: '/books?q=austen', token });
app.services.members.create({ name: 'Ada', email: 'ada@example.org' }); // what the CLI uses
```

`createServer(options)` wraps the same handler in a `node:http` server.

## CLI

```
node bin/shelf.js --help
```

`serve`, `init`, `migrate`, `add-member`, `token`, `import-books`, `overdue`,
`expire-holds`, `events`. The CLI reads the same environment variables as the
server.

## Data

See [data/SCHEMA.md](data/SCHEMA.md). Data dirs are upgraded in place
(after a backup) when opened by a newer version.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) — especially the conventions section.
Security issues: [SECURITY.md](SECURITY.md).
