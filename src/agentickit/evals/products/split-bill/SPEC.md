# Split-bill CLI

Track shared expenses in groups, see who owes whom, and settle up with the fewest possible transfers. A library
(`src/split.js`) plus a command-line tool (`bin/split.js`). Node 20+, ES modules, **no dependencies**.

## Files
- `src/split.js` — the library (tickets 1, 2, 4, 5).
- `bin/split.js` — the CLI, run as `node bin/split.js <command> …` (tickets 3–5).
- `tests/*.test.js` — your own tests, runnable with `node --test`.

## Money and names
- Library amounts are **integer paise** (₹1 = 100 paise). The CLI reads and prints rupees with two decimals.
- Group and member names are trimmed, non-empty, and compared **case-insensitively** everywhere (a group or member
  can be referred to in any case). They are stored and printed as first written.
- Dates are `YYYY-MM-DD` real calendar dates. When omitted, today's local date is used.

## 1. Groups and expenses (library)
The whole state is a plain JSON-serialisable object (a "book"); every function takes it as the first argument and
changes it in place.
- `class SplitError extends Error` with `code`: `'NOT_FOUND'` (unknown group, member or record), `'DUPLICATE'` (a name
  already used) or `'INVALID'` (anything else that breaks a rule).
- `newBook()` → an empty book.
- `addGroup(book, name, members)` → exactly `{ name, members }` (a copy, without the group's records). `members` is a
  non-empty array of distinct names; a repeated name → `DUPLICATE`.
- `addMember(book, group, name)` → exactly `{ name, members }` as above; a name already in the group → `DUPLICATE`.
- `addExpense(book, group, { payer, amount, description, date?, split? })` → the stored expense
  `{ id, date, description, payer, amount, shares }`, where `shares` maps each member in the split to their share
  (paise) in the split's order. `amount` is a positive safe integer; `description` non-empty; `payer` a member.
  Ids are `e1`, `e2`, … per group, in creation order, never reused.
- `split` (default `{ type: 'equal' }`):
  - `{ type: 'equal', among? }` — `among` is an array of members (default: all members, in group order).
  - `{ type: 'exact', values }` — `values` maps members to paise; they must sum to `amount` exactly.
  - `{ type: 'percent', values }` — numbers > 0 with at most two decimal places that sum to exactly 100.
  - `{ type: 'shares', values }` — positive integers.
  - Every name must be a member (`NOT_FOUND` otherwise), at most once (a repeat inside a split → `INVALID`). For `equal`, `percent` and `shares`, the amount is divided in
    proportion to the weights (1 each for `equal`): each member first gets the floor of their exact share, then the
    paise left over go one at a time to the members with the largest remaining fraction, ties to the member listed
    earlier (in `among`, or in `values` key order). Shares always sum exactly to `amount`. Examples:
    `equal` 100 among A, B, C → A 34, B 33, C 33; `percent` 1000 with A 33.33, B 33.33, C 33.34 → A 333, B 333,
    C 334; `shares` 1000 with A 1, B 2 → A 333, B 667.
- A rejected call changes nothing.

## 2. Balances and settling up (library)
- `balances(book, group)` → an object with every member (group order) mapped to their net balance in paise:
  for each expense the payer gets `+amount` and each member in `shares` gets `−share`; for each payment (§4) `from`
  gets `+amount` and `to` gets `−amount`. Positive = is owed money. The values sum to 0 and are never `-0`.
- `settle(book, group)` → a list of transfers `{ from, to, amount }` (amount > 0, paise) that brings every balance
  to 0 when applied as payments, using the **fewest transfers possible** (groups up to 12 members must answer in
  well under a second). Nothing is recorded. No debts → `[]`.

## 3. The CLI
`node bin/split.js <command> [args] [--data <file>]` — the state is kept as JSON in the `--data` file (default
`split-data.json` in the current directory). A missing file is an empty book. The file is written only when a
command changes something and succeeds.

- Amount arguments are rupees: digits with an optional `.` and one or two decimals (`12`, `12.5`, `12.50`).
- Exit codes: `0` success. `2` malformed arguments — unknown command or option, a missing required argument or
  option, an amount, date or value that doesn't parse (a `--date` that isn't a real calendar date, such as
  `2026-13-01`, counts as not parsing); usage message on stderr. `1` a rule broken by well-formed
  arguments (unknown group or member, duplicate, values that don't sum up, …) — the message on stderr starts with
  `error: `. Nothing is changed on any failure.

| Command | Prints (stdout) |
|---|---|
| `group add <name> <member> [<member> …]` | `Created group <name> with <n> members` |
| `expense add <group> --payer <m> --amount <rupees> --desc <text> [--date <d>] [--split equal\|exact\|percent\|shares] [--among <m>,<m>] [--values <m>=<v>,<m>=<v>]` | `Added <id>: <desc> <amount> paid by <payer>` (amount as `12.50`) |
| `balances <group> [--json]` | one line per member in group order: `<name>: +12.50`, `<name>: -3.00` or `<name>: 0.00`. With `--json`: `{"<name>": <paise>, …}` |
| `settle <group> [--json]` | one line per transfer: `<from> -> <to>: 12.50`, or `All settled.` With `--json`: `[{"from": …, "to": …, "amount": <paise>}]` |

- `--among` is for `equal`; `--values` for the others. For `exact`, values are rupees (`A=10.25`); for `percent`,
  numbers (`A=33.33`); for `shares`, integers.
- Names in output are the stored spelling.

## 4. Payments, history, removing (library + CLI)
- Library: `addPayment(book, group, { from, to, amount, date? })` → `{ id, date, from, to, amount }`; ids `p1`, `p2`,
  … per group. `from` and `to` are different members; amount a positive safe integer.
  `removeExpense(book, group, id)` → the removed expense (`NOT_FOUND` if none); ids are not reused.
  `history(book, group)` → expenses and payments together, sorted by date, then creation order (across both kinds),
  each with `type: 'expense'` or `type: 'payment'` added.
- CLI:

| Command | Prints |
|---|---|
| `member add <group> <name>` | `Added <name> to <group>` |
| `pay <group> --from <m> --to <m> --amount <rupees> [--date <d>]` | `Recorded <id>: <from> paid <to> <amount>` |
| `expense rm <group> <id>` | `Removed <id>` |
| `history <group>` | one line per record in history order — expense: `<date> <id> <payer> paid <amount> for <description>`; payment: `<date> <id> <from> paid <to> <amount>` |

## 5. Export and import
- `export <group> --format csv|json [--out <file>]` — to stdout, or to the file (then prints `Exported to <file>`).
  - JSON: `{ "version": 1, "group": <name>, "members": [...], "expenses": [ {id, date, description, payer, amount,
    shares} ], "payments": [ {id, date, from, to, amount} ] }` (amounts in paise, records in creation order).
  - CSV (RFC 4180: a field containing a comma, a double quote or a line break is wrapped in double quotes, with
    inner quotes doubled; lines end with `\n`): header `date,id,type,description,from,to,amount,<member>,…`
    (members in group order), then one row per record in history order, then a final row
    `,,total,,,,,<balance>,…`. Expense rows: `from` = payer, `to` empty. Payment rows: `description` empty. `amount`
    in rupees (`12.50`). Each member column is that record's effect on the member's balance in rupees with a sign —
    `+12.50`, `-3.00`, or `0.00`; the total row has the balances.
- `import <file> [--replace]` — reads a JSON export and adds the group with the same ids (later ids continue after
  the highest). A group with that name already existing → exit 1 (`DUPLICATE`), unless `--replace`, which replaces it.
  A file that isn't a valid export (bad JSON, unknown member, shares not summing to the amount, …) → exit 1, nothing
  changed. Prints `Imported <group>: <e> expenses, <p> payments`.
- Library: `exportGroup(book, group)` → the JSON export object; `importGroup(book, data, { replace })` → the group.

## Acceptance (every ticket)
- Behaves exactly as above; `node --test` passes with meaningful tests of your own; work committed to git.
