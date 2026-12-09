# Security

Please report vulnerabilities privately to security@ledgerly.invalid rather
than opening an issue.

What we care about most:

* API keys are stored as HMAC-SHA256 hashes (peppered via
  `LEDGERLY_KEY_PEPPER`) and compared with `hmac.compare_digest`. The full key
  is only ever shown once.
* No SQL is built from strings; everything is parameterised.
* CSV exports are neutralised against formula injection (`ledgerly.csvsafe`).
* Logs never contain secrets; see `ledgerly.logging_.redact`.
* Secrets live in the environment, never in the repository.

See CONTRIBUTING.md for the rules that keep these true.
