---
language: php
title: PHP
---
## Review
PHP-specific checks (only on the changed PHP code):
- SQL built with concatenation; missing prepared statements.
- XSS: echoing user data without escaping; raw output in templates.
- Loose comparisons (`==`) with strings/numbers; `empty()` on "0".
- File handling: includes/paths from user input, uploads without type/size checks.
- Errors suppressed with `@`; exceptions swallowed.
- Framework (Laravel/Symfony): mass assignment, missing authorization policies, N+1 queries.

## Coder rules
- Prepared statements / the ORM only; escape all output.
- Strict types (`declare(strict_types=1)`) and `===`.
- Follow the project's PHPStan/Psalm level and coding standard.
