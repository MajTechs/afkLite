---
language: typescript
title: TypeScript
---
## Review
TypeScript-specific checks (only on the changed TypeScript code):
- `any`, unchecked `as` casts and non-null `!` that hide real undefined values; `@ts-ignore` without a reason.
- Promises: missing `await`, floating promises, `forEach` with async callbacks, unhandled rejections.
- Narrowing: unions not exhaustively handled (no `never` check); optional chaining that silently skips required work.
- Equality and coercion: `==`, truthiness checks on numbers/empty strings that are valid values.
- Re-render side effects: focus lost to `<body>` after a list/view re-render, focus stolen from the field being typed in, unsaved drafts reset by an unrelated update.
- React (if present): effects with missing deps, state updates on unmounted components, keys from array index, derived state duplicated in state.
- Security: `innerHTML`/`dangerouslySetInnerHTML` with user data, `eval`/`new Function`, unvalidated input reaching fetch URLs.
- Modules: circular imports, default exports where the project uses named ones, side effects at import time.
- Tests: mocks that assert the implementation instead of behaviour; missing error-path tests.

## Coder rules
- Keep `strict` type safety: no `any`, no non-null `!` without a guard; model states with discriminated unions.
- Always `await` or explicitly handle promises; use `for…of` with `await`, never async `forEach`.
- Validate external data at the boundary (API responses, storage, URL params) before trusting its type.
- Write DOM text with `textContent`, never `innerHTML` with dynamic data.
- Match the project's lint/format config and test runner; run them before committing.
