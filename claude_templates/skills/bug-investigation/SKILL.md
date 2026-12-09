---
name: bug-investigation
description: Find a bug's root cause before touching code — reproduce it, keep a running log, time-box ~60 min, then write a diagnosis or raise NEEDS HUMAN. Use for any "it's broken / flaky / crashes" ticket.
---
# bug-investigation

Adapted from obra/superpowers `systematic-debugging` (MIT), credited.

1. **Reproduce first.** A failing command or test that shows the bug every time. No repro → say so
   and ask for one (`NEEDS HUMAN:`), don't guess-fix.
2. **Root cause before fix.** Form one hypothesis at a time; test it with the smallest probe
   (a log line, a unit test, a git bisect). Keep a running log of what you tried and what it showed.
3. **Time-box ~60 min.** If you don't have the cause by then, write the diagnosis-so-far (what it
   is NOT, the narrowed area, the next probe) and raise `NEEDS HUMAN:` rather than thrashing.
4. **Fix = cause, not symptom.** Then add a regression test (see tdd-regression-first) that fails
   before the fix and passes after.
5. Report: root cause, the fix, the regression test, anything still uncertain.
