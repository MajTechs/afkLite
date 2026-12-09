# Data directory format

The data dir (`$SHELF_DATA_DIR`, default `./data`) holds one JSON array per
collection plus `meta.json`:

```
meta.json        { "version": 3 }
members.json     [{ id, name, email, role, active, balanceCents, avatar, passwordHash, createdAt }]
tokens.json      [{ id, memberId, label, hash, createdAt, expiresAt, revokedAt }]
books.json       [{ id, title, author, isbn, year, format, language, tags, cover, createdAt }]
copies.json      [{ id, bookId, barcode, status }]           status: available | onloan | onhold | withdrawn
loans.json       [{ id, copyId, bookId, memberId, checkedOutAt, dueDate, returnedAt, fineCents }]
holds.json       [{ id, seq, bookId, memberId, status, createdAt, copyId, readyAt, expiresAt }]
                                                              status: waiting | ready | fulfilled | cancelled | expired
events.log       one JSON event per line (append only)
uploads/         avatars/ and covers/ (unless $SHELF_UPLOADS_DIR is set)
backups/         copies of the JSON files taken before each migration
```

Timestamps are ISO-8601 UTC. `dueDate` is a calendar day (`YYYY-MM-DD`) in the
library's timezone (`$SHELF_TIMEZONE`). Money is integer cents.

## Versions

The current version is `CURRENT_VERSION` in `src/storage/migrate.js`. Data
dirs are migrated automatically when the app or CLI opens them (a backup is
taken first), or explicitly with `node bin/shelf.js migrate`.

| version | step                              | change |
|---------|-----------------------------------|--------|
| 0       | –                                 | pre-0.4: no meta.json, members without roles |
| 1       | `migrations/001-initial.js`       | meta.json, member roles and balances, empty tokens/holds |
| 2       | `migrations/002-copies.js`        | `books[].copies` count split into `copies.json`; loans reference `copyId` |
| 3       | `migrations/003-book-defaults.js` | books get `format`, `language`, `tags`; ISBNs stored without dashes |

Shipped steps are never edited. To change the format, add the next numbered
step, register it in `migrate.js`, and add a row here.
