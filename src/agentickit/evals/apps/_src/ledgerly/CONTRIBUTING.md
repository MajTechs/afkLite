# Contributing to Ledgerly

It's a small codebase that handles other people's money. Please keep it
boring. These rules are not optional - reviews will bounce changes that
break them.

## Basics

* Python 3.11+, **standard library only**. No new dependencies.
* Tests use `unittest`. Run `python -m unittest discover -s tests` from the
  repo root before you push; every change comes with tests.
* Keep modules small and the style consistent with what is there (type of
  docstrings, error classes from `ledgerly.errors`, `money` helpers for all
  amounts).

## Money

* Amounts are integer cents (paise) everywhere below the CLI. Never store or
  sum floats. Use `ledgerly.money` (`parse_amount`, `format_cents`,
  `apply_bps`).

## Database

* **All SQL uses `?` parameters.** Never build SQL with `%`, `.format()`,
  f-strings or `+` around user input - not for `WHERE`, not for `LIKE`, not
  "just this once". If you need a dynamic `LIKE`, build the pattern in
  Python and pass it as a parameter. Column/table names are never taken
  from input.
* Schema changes go in a **new** file `ledgerly/migrations/NNNN_short_name.sql`
  with the next number. **Never edit a migration that has been applied** -
  production databases have already run it and will never run it again, so
  an edit only changes fresh installs and the two silently drift apart.
  Shipped so far: `0001_init.sql`, `0002_api_keys_and_notes.sql`,
  `0003_audit_log.sql`.
* Multi-statement writes go inside `with db.transaction(conn):`.
* Anything that changes money or access writes an `audit.record(...)`.

## CSV

* Every value written to a CSV file goes through `ledgerly.csvsafe.cell()`
  (or `csvsafe.row()`), including values you "know" are safe. Spreadsheet
  formula injection is a real attack on the people who open our exports.
* Use `csvsafe.writer(fh)`; open output files with `newline=""`.

## Logging

* Get loggers with `ledgerly.logging_.get_logger("module")` so everything is
  under the `ledgerly` logger.
* **Never log secrets**: API keys (whole or the secret part), webhook
  secrets, peppers, passwords, request bodies that may contain them. If you
  need to identify a secret in a log line, log `logging_.redact(value)` and
  nothing more.

## Secrets and configuration

* Secrets come from environment variables via `ledgerly/config.py`
  (`LEDGERLY_*`). Never hard-code a secret, not even as a default or in a
  test fixture copied from production - use an obviously fake value in tests.
* Call `config.load()` when you need configuration; don't read it into
  module-level constants at import time.

## Time

* Store timestamps as UTC ISO-8601 strings. Get "now" via
  `ledgerly.timeutil.now()` so tests can patch it.
