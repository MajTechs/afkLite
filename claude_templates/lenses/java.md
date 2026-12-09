---
language: java
title: Java
---
## Review
Java-specific checks (only on the changed Java code):
- Null handling: unchecked nulls from maps/APIs, `Optional.get()` without check, Optional as field/parameter.
- Resources: streams, connections, readers not in try-with-resources.
- Equality: `==` on strings/boxed numbers, `equals` without `hashCode`.
- Concurrency: shared mutable state without synchronisation, `SimpleDateFormat` shared, thread pools never shut down.
- Exceptions: catch-and-ignore, catching `Exception`/`Throwable`, checked exceptions wrapped without cause.
- Collections: modifying while iterating, returning internal mutable collections.
- Security: SQL concatenation, deserialization of untrusted data, XXE in XML parsers, logging secrets.
- Tests: mocks verifying internals; missing boundary tests.

## Coder rules
- try-with-resources for every closeable; never swallow exceptions — wrap with cause.
- Prefer immutable types and `List.of`/records; return defensive copies.
- PreparedStatement / the project's query builder only; no string-built SQL.
- Follow the build's formatter and static analysis (Checkstyle/SpotBugs/Error Prone if configured).
