# Security

Please report vulnerabilities privately to security@shelf.example.org rather
than in a public issue. We aim to reply within three working days.

What we consider in scope: anything that lets a member read or change another
member's data, act as a librarian, read files outside the uploads directory,
recover tokens or passwords, or learn about server internals (paths, stack
traces, configuration) from API responses or logs.

Ground rules the code follows (details in CONTRIBUTING.md):

- passwords are hashed with scrypt; API tokens are stored as HMACs and
  compared with `crypto.timingSafeEqual`
- every route declares the role it requires
- user-supplied file names are resolved with `resolveInside()`
- client-facing errors go through `publicError()`
- secrets only ever come from the environment
