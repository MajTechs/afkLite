---
language: javascript
title: JavaScript
---
## Review
JavaScript-specific checks (only on the changed JavaScript code):
- Coercion bugs: `==`, truthiness on 0/''/NaN, `parseInt` without radix, floating point money.
- Async: missing `await`, async `forEach`, unhandled rejections, race conditions between event handlers.
- Scope: accidental globals, `var` hoisting, `this` lost in callbacks.
- DOM: `innerHTML` with dynamic data, listeners never removed, layout thrash in loops.
- Re-render side effects: focus lost to `<body>` after a list/view re-render (toggle, delete, Escape), focus stolen from the field being typed in, unsaved drafts reset by an unrelated update.
- Storage: `localStorage` JSON parsed without try/catch or shape checks; quota errors unhandled.
- Modules: mixed CJS/ESM, side effects at import, circular imports.
- Security: `eval`/`new Function`, prototype pollution via object merge of user data, open redirects.
- Tests: tests that depend on order or real time; missing error-path coverage.

## Coder rules
- Use `const`/`let`, `===`, and explicit number parsing (`Number(x)` + `Number.isFinite`).
- Handle every promise; no async callbacks in `forEach`.
- Wrap storage reads in try/catch and validate the parsed shape.
- Write DOM text with `textContent`; build elements, don't concatenate HTML.
- Follow the project's module style (ESM/CJS) and lint config.
