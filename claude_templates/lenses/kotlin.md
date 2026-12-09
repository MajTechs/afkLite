---
language: kotlin
title: Kotlin
---
## Review
Kotlin-specific checks (only on the changed Kotlin code):
- `!!` on values that can be null; platform types from Java treated as non-null.
- Coroutines: `GlobalScope`, blocking calls in coroutines, missing structured concurrency, swallowed `CancellationException`.
- `lateinit` accessed before init; mutable state in `object` singletons.
- Data classes with mutable collections exposed; `copy()` breaking invariants.
- Android (if present): leaking Context/Activity, work on the main thread, lifecycle-unaware collectors.
- Security: SQL/string concatenation, exported components without permissions.
- Tests: `runBlocking` in tests instead of `runTest`; flaky timing.

## Coder rules
- No `!!`; model absence with nullable types and handle it.
- Structured concurrency only (scoped launches); rethrow `CancellationException`.
- Immutable data classes with read-only collections.
- ktlint/detekt clean if configured; `runTest` for coroutine tests.
