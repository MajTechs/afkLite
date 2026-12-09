---
name: build-test
description: Build and test this project the right way — never sleep blindly on a long build; poll a status file. Fill the {{PLACEHOLDERS}} once per project.
---
# build-test (TEMPLATE)

Run builds and tests through `run_with_status.sh`, which writes a log plus a one-word status
file (RUNNING / OK / FAILED), and `wait.sh`, which polls it — so you never guess how long a
build takes or sleep blindly.

## Commands (fill these in)
- Build:   `{{BUILD_CMD}}`
- Test:    `{{TEST_CMD}}`
- Gate:    `{{GATE_CMD}}`   (optional secondary gate: lint, a portability build, …)
- Package: `{{PACKAGE_CMD}}` (optional)

## How to run (language-agnostic)
```
bash .claude/skills/build-test/run_with_status.sh build "{{BUILD_CMD}}"
bash .claude/skills/build-test/wait.sh build        # blocks until OK/FAILED, prints the tail
```
- Redirect all build/test output to the log; show only the tail / failing lines, never the
  whole log (it would sit in your context and be re-read every turn).
- Iterate with INCREMENTAL builds while working; do ONE clean build + the FULL test run before
  your final commit — that clean result is what you report.
- Report counts + failing test names, not logs. End with FINAL: BUILT / FINAL: BLOCKED <reason>.
