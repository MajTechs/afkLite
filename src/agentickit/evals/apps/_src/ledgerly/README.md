# Ledgerly

Small invoicing service for a one-person business: customers, invoices with
line items and GST, payments, API keys, an HTTP JSON API, a CLI and CSV
exports. Python 3.11+, standard library only, SQLite storage.

## Quick start

```
python -m ledgerly --db ledgerly.sqlite3 init
python -m ledgerly keys create "my laptop" --role admin      # prints the key once
python -m ledgerly customers add "Acme Traders" --email accounts@acme.example
python -m ledgerly invoices create 1 --line "Consulting:10:2500" --line "Travel:1:1,200.50"
python -m ledgerly invoices issue INV-0001
python -m ledgerly payments add INV-0001 15000 --method upi --reference UTR4411
python -m ledgerly invoices show INV-0001
python -m ledgerly export invoices --from 2026-03-01 --to 2026-03-31 --out march.csv
python -m ledgerly serve --port 8040
```

Amounts on the command line are rupees (`1500`, `1,499.50`, `₹99`); in the
API and the database they are always integer paise (`amount_cents`,
`unit_price_cents`, ...).

## Configuration

All configuration comes from environment variables (see `ledgerly/config.py`):

| variable                   | default            | meaning                               |
|----------------------------|--------------------|---------------------------------------|
| `LEDGERLY_DB`              | `ledgerly.sqlite3` | database file (`--db` overrides)      |
| `LEDGERLY_KEY_PEPPER`      | *(empty)*          | secret mixed into API key hashes      |
| `LEDGERLY_DEFAULT_TAX_BPS` | `1800`             | tax for new invoices, basis points    |
| `LEDGERLY_DEFAULT_CURRENCY`| `INR`              |                                       |
| `LEDGERLY_HOST` / `_PORT`  | `127.0.0.1` / 8040 | `serve` bind address                  |
| `LEDGERLY_LOG_LEVEL`       | `INFO`             |                                       |

## Invoices and money

* Invoices start as `draft`, become `issued` (this sets the issue date), then
  `paid` once payments cover the total. Drafts and issued invoices can be
  voided (admin only, and only before any payment is recorded).
* Invoice numbers are `INV-0001`, `INV-0002`, ...
* Line total = quantity x unit price. Tax is applied to the invoice subtotal
  at `tax_bps` and rounded to the nearest paisa, halves rounded up (that is
  what our CA and the GST portal do). Total = subtotal + tax.
* Date filters (`--from` / `--to`, `?from=&to=`) are inclusive calendar dates
  (`YYYY-MM-DD`, UTC) on the issue date.

## HTTP API

Every endpoint except `GET /health` needs `Authorization: Bearer <key>`.
Members can do day-to-day work; admins can additionally void invoices,
manage keys and read the audit log.

| method | path                                  | role   |
|--------|---------------------------------------|--------|
| GET    | `/health`                             | public |
| GET    | `/customers` (`?limit=&offset=`)      | member |
| POST   | `/customers`                          | member |
| GET    | `/customers/<id>`                     | member |
| PATCH  | `/customers/<id>`                     | member |
| GET    | `/invoices` (`?status=&customer_id=&from=&to=`) | member |
| POST   | `/invoices`                           | member |
| GET    | `/invoices/<number>`                  | member |
| POST   | `/invoices/<number>/issue`            | member |
| POST   | `/invoices/<number>/void`             | admin  |
| GET    | `/invoices/<number>/payments`         | member |
| POST   | `/invoices/<number>/payments`         | member |
| GET    | `/keys`, POST `/keys`, DELETE `/keys/<prefix>` | admin |
| GET    | `/audit`                              | admin  |

Errors are JSON: `{"error": "..."}` with 400 / 401 / 403 / 404 / 409.

Example:

```
POST /invoices
{"customer_id": 1, "tax_bps": 1800,
 "lines": [{"description": "Consulting", "quantity": 10, "unit_price_cents": 250000}]}
```

## Running the tests

From the repository root, no install step:

```
python -m unittest discover -s tests
```

`tests/helpers.py` has the fixtures: `DBTestCase` (fresh database per test),
`ApiTestCase` (adds an in-process `ApiClient` with admin and member keys) and
`run_cli(...)`.

## Layout

```
ledgerly/
  api.py          WSGI app + routes          cli.py        argparse CLI
  http_server.py  wsgiref server             config.py     env-based config
  db.py           connection + migrations    migrations/   NNNN_*.sql
  customers.py    invoices.py  payments.py   auth.py       API keys, roles
  export.py       CSV exports                csvsafe.py    safe CSV cells
  audit.py        audit log                  logging_.py   loggers, redact()
  money.py        cents, tax                 timeutil.py   UTC time helpers
```
