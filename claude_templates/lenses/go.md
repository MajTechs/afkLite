---
language: go
title: Go
---
## Review
Go-specific checks (only on the changed Go code):
- Errors: ignored `err`, errors wrapped without `%w`, `panic` in library code, sentinel errors compared with `==` after wrapping.
- Concurrency: goroutine leaks (no cancellation), unbuffered channels that deadlock, shared maps without locks, `sync.WaitGroup` misuse, loop-variable capture.
- Context: `context.Context` not passed through or not first parameter; `context.Background()` deep in call chains.
- Resources: `defer` inside loops, unclosed bodies (`resp.Body.Close()`), files not closed on error paths.
- Nil: nil maps written to, nil interface vs typed nil, nil pointer receivers.
- API: exported identifiers without doc comments, interfaces declared on the implementer side.
- Security: SQL built with fmt.Sprintf, `exec.Command("sh","-c",…)` with input, path traversal in file servers.
- Tests: table tests missing failure cases; `t.Parallel` with shared state.

## Coder rules
- Check every error; wrap with `fmt.Errorf("…: %w", err)`; use `errors.Is/As`.
- Pass `ctx` first; every goroutine has a way to stop.
- `defer` closes right after a successful open; never `defer` in a loop body.
- gofmt/go vet clean; table-driven tests with failure cases.
