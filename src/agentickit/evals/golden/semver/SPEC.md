# Semantic versions

A dependency-free ES module for Semantic Versioning 2.0 versions and npm-style ranges.

## Files
- `src/semver.js` — ES module, no dependencies, exports `parse`, `compare`, `satisfies`, `maxSatisfying`.
- `tests/*.test.js` — your own tests, runnable with `node --test` (Node 20+), no dependencies.

## `parse(version)`
- Accepts `MAJOR.MINOR.PATCH`, an optional leading `v`, an optional prerelease (`-` then dot-separated identifiers of `[0-9A-Za-z-]`) and optional build metadata (`+…`, ignored).
- Numbers have no leading zeros (`01` is invalid; `0` is fine); a numeric prerelease identifier has no leading zeros either.
- Returns `{ major, minor, patch, prerelease }` — numbers, and an array whose numeric identifiers are numbers and the rest strings. `parse('1.2.3')` → `{ major: 1, minor: 2, patch: 3, prerelease: [] }`.
- Anything else (including non-strings) → throws a `TypeError`.

## `compare(a, b)` → `-1`, `0` or `1` (a and b are version strings)
SemVer 2.0 precedence: major, minor, patch numerically; a version with a prerelease is lower than the same version without one; prerelease identifiers compare left to right — numbers numerically, strings in ASCII order, a number is lower than a string — and when all shared identifiers are equal the shorter list is lower. Build metadata never matters.

## `satisfies(version, range)` → boolean
- A range is one or more sets separated by `||`; a version satisfies the range if it satisfies any set. A set is one or more comparators separated by spaces; all must hold.
- Comparators: `1.2.3` or `=1.2.3` (equal), `>1.2.3`, `>=1.2.3`, `<1.2.3`, `<=1.2.3`, `*` (any),
  `~1.2.3` (`>=1.2.3 <1.3.0`), `^1.2.3` (`>=1.2.3 <2.0.0`; with major 0: `^0.2.3` → `>=0.2.3 <0.3.0`, `^0.0.3` → `>=0.0.3 <0.0.4`).
- A version with a prerelease satisfies a set only if some comparator in that set is written with a prerelease on the same `major.minor.patch` (so `1.3.0-beta` does not satisfy `^1.2.0`, but `1.2.4-rc.1` satisfies `>=1.2.4-rc.0`).
- An invalid version or comparator → throws a `TypeError`.

## `maxSatisfying(versions, range)` → the highest version string in the array that satisfies the range, or `null`.

## Acceptance
- All four functions behave exactly as above.
- `node --test` passes with at least 12 meaningful tests.
- Work committed to git.
