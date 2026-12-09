# Backlog

## E1 — Habit tracker
- E1-T1 | todo | P1 | Date helpers with time zones (SPEC.md §1) | deps: -
  module: app
  kind: feature
  tier: standard
  - src/dates.js exports isValidTimeZone, localDate, addDays, daysBetween, isoWeekday, weekStart, isDate as SPEC.md §1 says
  - no drift across daylight-saving changes
  - `node --test` passes with meaningful tests; work committed to git

- E1-T2 | todo | P1 | Habit store on localStorage: habits, schedules, check-offs (SPEC.md §2) | deps: E1-T1
  module: app
  kind: feature
  tier: standard
  - src/store.js exports createStore and HabitError as SPEC.md §2 says, saved under habit-tracker.v1 with the corrupt-data backup
  - `node --test` passes with meaningful tests; work committed to git

- E1-T3 | todo | P1 | Streaks for daily, weekday and weekly habits (SPEC.md §3) | deps: E1-T2
  module: app
  kind: feature
  tier: standard
  - src/streaks.js exports isDue, currentStreak, longestStreak as SPEC.md §3 says
  - `node --test` passes with meaningful tests; work committed to git

- E1-T4 | todo | P2 | Weekly view model (SPEC.md §4) | deps: E1-T3
  module: app
  kind: feature
  tier: standard
  - src/views.js exports weekView as SPEC.md §4 says
  - `node --test` passes with meaningful tests; work committed to git

- E1-T5 | todo | P2 | Import / export and the page (SPEC.md §5) | deps: E1-T4
  module: app
  kind: feature
  tier: standard
  - src/transfer.js exports exportData, importData as SPEC.md §5 says
  - index.html + src/app.js with the element ids and behaviour in SPEC.md §5, everything survives a reload
  - `node --test` passes with meaningful tests; work committed to git
