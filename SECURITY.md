# Security

Please report vulnerabilities privately. In the preview repo (private), open an issue titled **security:** and mark it urgent, or contact the maintainer directly; once the project is public, use GitHub's **Security → Report a vulnerability**.

Include what you found, how to reproduce it, and the version (`afk --version`). You'll get an answer within a few days.

Scope notes: the daemon has no authentication and binds 127.0.0.1 by design (`--allow-remote` is an explicit opt-in); hooks are defence in depth, not a sandbox. Reports that bypass a guard rail (worktree boundary, git policy, web restriction, done-gate) are in scope.
