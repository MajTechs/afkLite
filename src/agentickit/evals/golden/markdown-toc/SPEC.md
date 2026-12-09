# Markdown table of contents

A dependency-free ES module that builds a table of contents for a Markdown document, with GitHub-style anchors.

## Files
- `src/toc.js` — ES module, no dependencies, exports `slugify` and `toc`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `slugify(text)`
Lower-case the text, remove every character that is not a letter, a digit, a space, a hyphen or an underscore (letters and digits in any script count — use Unicode classes), then turn each space into `-`. Nothing else: runs of hyphens are kept, nothing is trimmed after the removal. `slugify('Hello, World!')` → `hello-world`; `slugify('C++ & Rust')` → `c--rust`; `slugify('Café 2024')` → `café-2024`.

## `toc(markdown, { minLevel = 1, maxLevel = 6 } = {})` → string
- Headings are ATX headings only: 1–6 `#` at the start of a line (up to 3 leading spaces allowed), then at least one space or the end of the line. `#hashtag` is not a heading.
- The heading text is what follows, trimmed, with a closing sequence of `#`s removed when it is preceded by a space (`## Title ##` → `Title`). A heading with empty text is skipped.
- Lines inside fenced code blocks are never headings. A fence is a line starting (after up to 3 spaces) with at least three backticks or tildes; it closes at the next line starting with at least as many of the same character.
- Only headings with `minLevel <= level <= maxLevel` are listed.
- Anchors: `slugify(text)`; when an anchor was already used earlier in the document (counting every heading, also the ones outside the level range), add `-1`, `-2`, … in order (the first repeat gets `-1`).
- Each listed heading is one line: two spaces per level below the smallest listed level, then `- [text](#anchor)`. Lines are joined with `\n`, no trailing newline. No listed headings → `""`.

## Acceptance
- `slugify` and `toc` behave exactly as above.
- `node --test` passes with at least 10 meaningful tests.
- Work committed to git.
