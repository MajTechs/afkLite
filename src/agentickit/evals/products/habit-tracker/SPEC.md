# Habit tracker

A browser habit tracker: habits with schedules, daily check-offs, streaks, a weekly grid, time-zone aware "today",
and import / export. Vanilla JavaScript ES modules, data in `localStorage`, **no dependencies and no build step**.
The logic lives in modules that also run under Node 20+ (they never touch `window` or `document`).

## Files
- `src/dates.js` (ticket 1), `src/store.js` (ticket 2), `src/streaks.js` (ticket 3), `src/views.js` (ticket 4),
  `src/transfer.js` (ticket 5) — logic modules, importable in Node.
- `index.html` (repo root) and `src/app.js` — the page (ticket 5). Opening `index.html` from any static web server
  works.
- `tests/*.test.js` — your own tests, runnable with `node --test`.

Dates are `YYYY-MM-DD` strings for calendar days. Weeks start on **Monday**. Weekdays are ISO numbers: 1 = Monday
… 7 = Sunday.

## 1. `src/dates.js`
- `isValidTimeZone(tz)` → true for an IANA name the runtime's `Intl` accepts (e.g. `Asia/Kolkata`, `UTC`),
  false otherwise (including non-strings and `''`).
- `localDate(ms, timeZone)` → the calendar date in that time zone at the instant `ms` (milliseconds since the
  epoch). An invalid time zone → `RangeError`.
- `addDays(date, n)` → the date `n` days later (`n` may be negative). `daysBetween(a, b)` → whole days from `a` to
  `b` (negative if `b` is earlier). `isoWeekday(date)` → 1–7. `weekStart(date)` → the Monday on or before `date`.
- `isDate(s)` → true for a real calendar date in `YYYY-MM-DD` form.
- Calendar arithmetic must not drift across daylight-saving changes.

## 2. `src/store.js`
- `class HabitError extends Error` with `code`: `'NOT_FOUND'`, `'DUPLICATE'` or `'INVALID'`.
- `createStore(storage, { now = Date.now, timeZone } = {})` → a store. `storage` is anything with
  `getItem(key)` / `setItem(key, value)` (like `localStorage`). `now()` returns epoch ms. `timeZone` defaults to the
  one saved in storage, else the runtime's (`Intl.DateTimeFormat().resolvedOptions().timeZone`).
- Everything is saved as JSON under the key `habit-tracker.v1` after every change. A new store over the same storage
  sees all of it. If the saved value isn't valid JSON or isn't `{ "version": 1, … }`, the store starts empty and
  first copies the bad value, unchanged, to `habit-tracker.v1.backup`.
- A habit is `{ id, name, schedule, createdOn, archived, checks }`; `checks` is a sorted array of distinct dates.
  Every method returns copies — changing a returned object never changes the store.
- Schedules: `{ type: 'daily' }`, `{ type: 'weekdays', days: [1, 3, 5] }` (non-empty, distinct 1–7, stored sorted),
  `{ type: 'weekly', times: 3 }` (an integer 1–7: that many check-offs any days of the week).
- Methods:
  - `today()` → `localDate(now(), timeZone)`. `timeZone()` → the current zone. `setTimeZone(tz)` → saves it
    (`INVALID` if not valid). Check-offs are calendar dates and never move when the zone changes; only "today" does.
  - `createdOn` is informational: it never limits check-offs or streaks (earlier dates may be checked).
  - `addHabit(name, schedule = { type: 'daily' })` → the habit, id `h1`, `h2`, … (never reused), `createdOn` =
    today, `archived: false`, `checks: []`. Names are trimmed, 1–60 characters, unique (case-insensitive) among
    habits that aren't archived (`DUPLICATE`). A bad schedule → `INVALID`.
  - `renameHabit(id, name)` (same name rules as `addHabit`), `archiveHabit(id)` → the habit. `get(id)` → the habit. Unknown ids → `NOT_FOUND`.
  - `list({ includeArchived = false } = {})` → habits in creation order.
  - `check(id, date = today())`, `uncheck(id, date = today())` → the habit. Checking twice or unchecking an unchecked
    date changes nothing. A date after today, or not a real date → `INVALID`.

## 3. `src/streaks.js`
- `isDue(habit, date)` — daily: every day; weekdays: the listed days; weekly: every day (any day can count).
- `currentStreak(habit, today)` and `longestStreak(habit, today)` (only check-offs on or before `today` count):
  - **daily / weekdays** — in due days: the number of consecutive due days that are checked. The current streak
    ends at the latest due day on or before `today` and counts back; if `today` is due but not yet checked, it ends at
    the previous due day instead (today isn't over). Check-offs on days that aren't due are ignored — they neither
    count nor break a streak.
  - **weekly** — in weeks (Monday–Sunday): the number of consecutive weeks with at least `times` check-offs. The
    current week counts when it has reached `times`; when it hasn't yet, the streak ends at the previous week.
  - No check-offs → 0.

## 4. `src/views.js`
- `weekView(store, date)` → the week (Monday–Sunday) containing `date`, for habits that aren't archived:

```json
{ "start": "2026-10-26", "end": "2026-11-01", "today": "2026-10-28",
  "days": ["2026-10-26", "…7 dates…"],
  "habits": [ { "id": "h1", "name": "Read", "schedule": { "type": "daily" },
                "cells": [ { "date": "2026-10-26", "due": true, "done": true, "future": false }, "…7 cells…" ],
                "done": 3, "target": 7, "streak": 3 } ] }
```

  - `done`: check-offs this week on due days. `target`: daily 7, weekdays the number of listed days, weekly `times`.
    `future`: the date is after today. `streak`: `currentStreak(habit, today)`.

## 5. Import / export and the page
- `src/transfer.js`:
  - `exportData(store)` → a JSON string `{ "version": 1, "exportedAt": <new Date(now()).toISOString()>, "timeZone",
    "habits": [ …every habit, archived ones too… ] }`.
  - `importData(store, text, { mode = 'merge' } = {})` → `{ added, merged }`.
    - The whole file is validated first (version 1, a habits array, valid names, schedules and check dates); any
      problem → `HabitError` `INVALID` and the store is unchanged.
    - `replace`: the store's habits become the file's habits, in file order, with fresh ids `h1`, `h2`, …
    - `merge`: an imported habit that isn't archived and has the same name (case-insensitive) as a habit in the
      store that isn't archived is merged: check-offs are united, everything else of the store's habit stays.
      Every other imported habit is added with a new id.
    - Check-offs after today are dropped.
- The page (`index.html` + `src/app.js`): `index.html` loads it with `<script type="module" src="src/app.js">`; it uses `localStorage`, `Date.now()` and the browser's time zone by default.
  Element ids and classes are part of the spec:
  - Add: `#new-name` (text), `#new-schedule` (select: `daily`, `weekdays`, `weekly`), `#new-days` (text such as
    `1,3,5`, used for `weekdays`), `#new-times` (number, used for `weekly`), `#add` (button; Enter in `#new-name`
    also adds). On success `#new-name` is cleared. Any failed action shows its message in `#error` (visible, not
    empty); the next successful action hides / empties it.
  - Week: `#week-label` shows `<start> – <end>` (en dash with spaces); `#prev-week`, `#next-week`, `#this-week`.
    One `<tr data-habit-id="<id>">` per habit (not archived) inside `#week`, containing `.name` (the name),
    `.streak` (the current streak number, text only) and seven `button.cell` with `data-date`; a cell has
    `aria-pressed="true"` when checked and is `disabled` when its date is in the future; clicking toggles it.
    A `.archive` button in the row archives the habit at once (no confirmation dialog).
  - Time zone: `#tz` (text input with the current zone) and `#tz-save` (button).
  - Transfer: `#export` puts the export JSON into the `#transfer` textarea; `#import` imports the textarea's text
    with the mode chosen in `#import-mode` (select: `merge`, `replace`).
  - Everything survives a reload.

## Acceptance (every ticket)
- Behaves exactly as above; `node --test` passes with meaningful tests of your own; work committed to git.
