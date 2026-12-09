---
name: third-party-intake
description: Bring an external dependency or snippet into the project safely — verify the licence at the source, permissive-only, ASK before downloading, record provenance + SHA-256. Use before adding any third-party code.
---
# third-party-intake

- **Ask first.** Never download or vendor anything without explicit human approval — raise
  `NEEDS HUMAN: approve dependency <name> (<licence>, <url>)`.
- **Licence at the source.** Read the actual LICENSE in the repo/release, not a summary.
  Permissive only (MIT / BSD / Apache-2.0 / MPL-2.0 for dev-only tools). Copyleft (GPL/AGPL) and
  share-alike (CC-BY-SA) are rejected for shipped code — record why and find an alternative.
- **Provenance.** Record name, version/commit, licence, URL and the SHA-256 of what you fetched
  in the project's `THIRD_PARTY.md` (shipped) or `tools/DEV-TOOLS.md` (dev-only).
- Keep the LICENSE file alongside any vendored code.
