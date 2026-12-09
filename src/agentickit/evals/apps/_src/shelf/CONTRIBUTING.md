# Contributing to shelf

Thanks for helping out. shelf is small on purpose: no runtime dependencies,
Node 20+, ES modules, tests with `node:test`. Please keep it that way — if you
think you need a package, open an issue first.

## Workflow

1. `node --test` must pass before and after your change.
2. Add or update tests for behaviour you change (`tests/*.test.js`;
   `tests/helpers.js` has `setup()` for an app with a fresh data dir, a fake
   clock and a librarian + member).
3. Keep commits focused; describe user-visible changes in CHANGELOG.md.

## Layout

```
bin/shelf.js         CLI
src/app.js           createApp() / createServer()
src/config.js        all configuration and secrets (from the environment)
src/http/            router, auth guard, errors, request/response helpers
src/routes/          one file per area; thin — parse input, call a service
src/services/        business logic; no HTTP knowledge
src/storage/         JSON-file store and migrations
src/util/            small pure helpers
```

## Conventions (these are enforced in review)

**Paths.** Any file path that includes a value from a user — a request
parameter, a body field, a CSV cell, a stored file name — is built with
`resolveInside(root, name)` from `src/util/safePath.js`. Never `path.join()`
untrusted input. `resolveInside` throws a `PathError`, which `publicError()`
turns into a 400.

**Roles.** Every route declares who may call it as its first handler:
`requireRole('public' | 'member' | 'librarian')` (the router refuses routes
without one). `member` means "any signed-in account". When a member acts on a
resource that belongs to a member (a loan, a hold, a profile), check ownership
with `assertSelfOrLibrarian(ctx, ownerId)`; another member's resource is a
**403**, not a 404 and certainly not a 200.

**Errors.** Throw the helpers in `src/http/errors.js` (`badRequest`,
`notFound`, `conflict`, …) for anything the client should know about; their
messages are shown to users, so write them for humans. Everything sent to a
client goes through `publicError()`, which never includes stack traces,
file system paths, or messages of unexpected errors (those become a generic
500 and are logged server-side with the stack).

**Logging.** Use the logger (`ctx.log` / `createLogger`). Tokens, passwords and
`Authorization` headers are never logged — pass objects through `redact()`
(the logger does this for structured fields; do it yourself if you build
strings).

**Secrets and settings.** Anything that differs per deployment, and every
secret (peppers, API keys, webhook secrets, SMTP passwords…), is read from the
environment in `src/config.js` and accessed as `config.<name>`. Never commit a
real secret — not in code, defaults, tests, fixtures or docs. Tests use
obviously fake values.

**Data format.** The on-disk format has a version (`data/SCHEMA.md`,
`CURRENT_VERSION` in `src/storage/migrate.js`). Migration steps in
`src/storage/migrations/` that have been released are **never edited** — real
data dirs have already run them, so an edit only affects new installs and the
two diverge. To change the format, add a new step
(`00N-short-name.js`), register it in `migrate.js`, document it in
`data/SCHEMA.md`, and add a test that migrates an old data dir.

**Time.** Never call `new Date()` in services; use the injected `now()` so
tests can control the clock. Calendar days (due dates) are in the library's
timezone, `config.timezone`; use `src/util/dates.js`.

**Money** is integer cents.

## Style

Two-space indent, single quotes, semicolons, trailing commas in multi-line
literals, max ~120 columns. Prefer small named functions over clever ones.
