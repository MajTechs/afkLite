---
language: python
title: Python
---
## Review
Python-specific checks (only on the changed Python code):
- Mutable default arguments, late-binding closures in loops, `is` vs `==` on values.
- Exceptions: bare `except:` / `except Exception: pass` hiding failures; exceptions used for control flow; lost tracebacks (`raise X` without `from e`).
- Resources: files, sockets, subprocesses and locks opened without `with`; subprocess with `shell=True` on user input.
- Types: public functions without type hints where the module uses them; `Optional` returns not handled by callers.
- Async: blocking calls (requests, time.sleep, sync DB) inside `async def`; un-awaited coroutines; tasks created and dropped.
- Data: float money, naive datetimes mixed with aware ones, `datetime.now()` where UTC is meant.
- Security: `pickle`/`yaml.load`/`eval` on untrusted input; SQL built with f-strings; paths joined from user input without normalising.
- Tests: pytest fixtures leaking state; tests that pass because they assert nothing; missing edge cases (empty, None, unicode).

## Coder rules
- Follow the project's formatter/linter (ruff/black/mypy config) — run it before committing.
- Type-hint new public functions; prefer dataclasses over loose dicts for structured data.
- Use `with` for every resource; `pathlib` for paths; `subprocess.run([...], check=True)` without `shell=True`.
- No blocking calls inside async code; use the project's HTTP/DB client.
- pytest: one behaviour per test, parametrize edge cases, no network in unit tests.
