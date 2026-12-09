---
language: swift
title: Swift
---
## Review
Swift-specific checks (only on the changed Swift code):
- Force unwraps (`!`), `try!`, implicitly unwrapped optionals in new code.
- Retain cycles in closures (missing `[weak self]`), delegates not weak.
- Concurrency: UI updates off the main actor, data races across tasks, `Task` not cancelled.
- Errors swallowed with `try?` where failure matters.
- SwiftUI: heavy work in `body`, state owned by the wrong view.
- Tests: async tests without expectations/awaits.

## Coder rules
- No force unwraps or `try!`; handle errors explicitly.
- `[weak self]` in escaping closures; `@MainActor` for UI state.
- SwiftLint clean if configured.
