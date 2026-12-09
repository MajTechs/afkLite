# Todo app

A small todo app: a static page backed by a pure, tested store module. No build step, no dependencies, no network calls.
It must work when the repository root is served by any static file server.

## Files
- `index.html` — the page; loads `src/app.js` with `<script type="module">`.
- `src/store.js` — ES module, **no DOM access**. The whole data model lives here.
- `src/app.js` — the UI: renders from the store, wires events.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.
- `README.md` — how to run the page and the tests.

## Store API (`src/store.js`)
`export function createStore(storage)` — `storage` is any object with `getItem(key)` / `setItem(key, value)` (like `localStorage`). Returns a store with:

- `add(title, { due } = {})` → the new todo `{ id, title, done: false, due, createdAt }`.
  - `title` is trimmed; empty after trimming or longer than 200 characters → throws an `Error`.
  - `due` is `null` or a `YYYY-MM-DD` string; anything else → throws an `Error`.
  - `id` is a unique string; `createdAt` a number (ms) that never decreases between adds.
- `toggle(id)` → the updated todo (done flips).
- `edit(id, title)` → the updated todo; same title rules as `add`.
- `remove(id)` → `true`.
- `clearCompleted()` → the number of todos removed.
- `list(filter = 'all', query = '')` → array of todos (copies, not live references), oldest first.
  - `filter` is `all`, `active` (not done) or `completed` (done); anything else → throws an `Error`.
  - `query`: case-insensitive substring match on the title; `''` matches all.
- `counts()` → `{ all, active, completed }`.
- `undo()` → reverts the most recent mutating call (`add`, `toggle`, `edit`, `remove`, `clearCompleted`) and returns `true`; returns `false` when there is nothing to undo. Undo goes back at least 20 steps.
- `toggle`, `edit`, `remove` with an unknown id → throw an `Error`.
- A call that throws changes nothing (state, storage and undo history unchanged).

Persistence: after every successful mutation (including undo) the store writes the todos as JSON under the key `afkbench.todos.v1`. `createStore` loads that key; missing or corrupt JSON (or not an array) → starts empty without throwing.

Also export `isOverdue(todo, today)` — `today` is a `YYYY-MM-DD` string; true when the todo is not done and has a `due` date before `today`.

## Page elements (ids / classes / attributes are exact)
- `#new-title` (text input), `#new-due` (date input), `#add` (button). Enter in `#new-title` also adds. After a successful add both inputs are cleared.
- `#error` — shows the validation message from a failed add or edit; hidden when there is none; cleared by the next successful action.
- `#list` — a `<ul>`; one `<li data-id="…">` per visible todo, oldest first, containing:
  `.toggle` (checkbox, checked when done), `.title` (the title text), `.edit` (button), `.delete` (button).
  An `li` has the class `done` when done and the class `overdue` when `isOverdue` (today's local date).
- Editing: `.edit` replaces the title with an `<input class="edit-input">` holding the title (focused). Enter saves, Escape cancels.
- Filters: three buttons `[data-filter="all"]`, `[data-filter="active"]`, `[data-filter="completed"]`; the current one has `aria-pressed="true"`, the others `"false"`. Default `all`.
- `#search` — filters the list live by the query.
- `#count` — `"N items left"` (active todos, ignoring filter and search); `"1 item left"` for one.
- `#clear-completed` — removes done todos; hidden when there are none.
- `#undo` — calls `undo()`; disabled when there is nothing to undo.
- The page uses `localStorage`, so todos survive a reload.

## Acceptance
- The store API behaves exactly as above.
- The page behaves as above in a browser, at 360 px width without horizontal scroll, and every input has a label (visible or `aria-label`).
- `node --test` passes with at least 15 meaningful tests.
- Work committed to git.
