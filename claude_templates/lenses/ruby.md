---
language: ruby
title: Ruby
---
## Review
Ruby-specific checks (only on the changed Ruby code):
- `nil` errors from chained calls; `rescue => e` swallowing; `rescue Exception`.
- Rails (if present): N+1 queries, mass assignment without strong params, callbacks with side effects, missing indexes for new queries.
- SQL built with interpolation; `send`/`constantize` with user input.
- Mutable constants and class-level state shared between requests.
- Tests: factories creating far more than needed; missing request specs for auth.

## Coder rules
- Strong params, parameterised queries, eager loading for associations used in loops.
- Rescue specific errors; never `rescue Exception`.
- RuboCop clean per the project config.
