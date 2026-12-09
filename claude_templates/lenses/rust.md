---
language: rust
title: Rust
---
## Review
Rust-specific checks (only on the changed Rust code):
- `unwrap`/`expect` on fallible paths in non-test code; `panic!` in library code.
- Error types: stringly-typed errors, lost context (no `?` with context), error enums swallowing sources.
- Ownership: needless `clone()` in hot paths, `Rc<RefCell>` where borrowing works, lifetimes widened to `'static` to silence the checker.
- `unsafe`: blocks without a SAFETY comment stating the invariant; FFI without null/length checks.
- Concurrency: `Mutex` held across `.await`, blocking calls in async executors, `Arc<Mutex>` contention in loops.
- Integer: overflow in release builds (`as` casts, unchecked arithmetic on lengths).
- API: public types without docs, `pub` fields that break invariants.
- Tests: missing tests for error variants; property tests for parsers.

## Coder rules
- Return `Result` with a typed error (thiserror/anyhow per the crate's choice); no `unwrap` outside tests.
- Every `unsafe` gets a `// SAFETY:` comment; prefer safe APIs.
- Don't hold locks across `.await`; use the runtime's async primitives.
- `cargo clippy -- -D warnings` and `cargo fmt` clean before committing.
