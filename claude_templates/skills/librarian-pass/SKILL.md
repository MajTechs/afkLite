---
name: librarian-pass
description: Keep the knowledge wiki current and lean — current-only state page, prune lessons that became tests, lint links, mirror to the vault, commit in the wiki repo. Use for a periodic knowledge-base upkeep pass.
---
# librarian-pass

- **State page is current-only.** `{{WIKI}}/system/state.md` describes how things ARE now; move
  history out. A generated `system/recent-merges.md` (by the watcher) carries the log.
- **Prune lessons that became tests.** A lesson now enforced by a test/gate is deleted from the
  wiki (the test is the source of truth) with a one-line pointer.
- **Lint.** No dead wikilinks, no orphan pages; headings consistent; LF-pinned (`.gitattributes`).
- **Mirror** the wiki into the human's vault location if the project uses one.
- **Commit** in the wiki repo with a clear message. Never touch product source in this pass.
