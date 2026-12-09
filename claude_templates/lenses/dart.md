---
language: dart
title: Dart / Flutter
---
## Review
Dart / Flutter-specific checks (only on the changed Dart / Flutter code):
- Null safety: `!` on nullable values, `late` fields read before set.
- Async: missing `await`, `BuildContext` used after an await without `mounted` check, streams never cancelled.
- Widgets: `setState` after dispose, heavy work in `build`, missing `const` constructors, keys missing in lists.
- State: business logic in widgets, controllers (TextEditingController, AnimationController) not disposed.
- Platform: blocking I/O on the UI isolate; large images without caching/resize.
- Tests: widget tests without pumpAndSettle where animations run; golden tests not updated.

## Coder rules
- Sound null safety: no `!` without a guard; check `mounted` after awaits that use context.
- Dispose every controller and subscription; keep logic out of `build`.
- `const` widgets where possible; `flutter analyze` clean before committing.
