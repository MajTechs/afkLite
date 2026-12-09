---
language: csharp
title: C#
---
## Review
C#-specific checks (only on the changed C# code):
- Async: `async void` outside event handlers, `.Result`/`.Wait()` deadlocks, missing `ConfigureAwait` in libraries, un-awaited tasks.
- Disposal: `IDisposable` not in `using`; HttpClient created per request.
- Nullability: nullable reference warnings suppressed with `!`; null checks missing at public boundaries.
- LINQ: multiple enumeration of IEnumerable, queries executed in loops.
- Exceptions: `catch (Exception)` swallowing, `throw ex` losing stack.
- Security: string-built SQL, deserialization of untrusted input, secrets in appsettings committed.
- Tests: tests sharing static state; missing async exception tests.

## Coder rules
- `async` all the way down; no `.Result`/`.Wait()`.
- `using`/`await using` for disposables; reuse HttpClient via the factory.
- Keep nullable reference types on and warnings clean.
- `throw;` to rethrow; parameterised queries only.
