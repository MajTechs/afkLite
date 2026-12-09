# Third-party skill provenance (UPGRADES §55)

Skills adapted from external sources, with licences. Keep this current when you add more.

| skill | source | licence | note |
|---|---|---|---|
| bug-investigation | obra/superpowers `systematic-debugging` | MIT | adapted, credited |
| tdd-regression-first | obra/superpowers | MIT | adapted |
| receiving-code-review | obra/superpowers | MIT | adapted |
| skill-creator | anthropics/skills | Apache-2.0 | imported; keep LICENSE, one headless note |
| bug-investigation/{root-cause-tracing, defense-in-depth, condition-based-waiting}.md | obra/superpowers `systematic-debugging` @b739a8a | MIT | copied as references |
| tdd-regression-first/writing-good-tests.md | obra/superpowers `test-driven-development` @b739a8a | MIT | copied as a reference |

## Vendored skills (v0.24) — `claude_templates/skills_vendor/`, installed by detected stack

Pinned commits are in `skills_vendor/catalog.json` (`sources`); each source's licence file sits in its
folder. `afk skills check` compares with upstream and shows a diff; nothing changes until applied.

| source | skills | licence | changes |
|---|---|---|---|
| obra/superpowers @b739a8a | verification-before-completion, writing-plans, dispatching-parallel-agents, requesting-code-review | MIT | writing-plans: "Execution Handoff" rewritten for headless runs |
| anthropics/skills @dbd4588 | webapp-testing, frontend-design, mcp-builder | Apache-2.0 (per skill) | frontend-design: "confirm with the client" → state the assumption (headless) |
| vercel-labs/agent-skills @063bee9 | react-best-practices, composition-patterns, web-design-guidelines, react-native-skills | MIT (stated in README; licence text added) | none |
| flutter/agent-plugins @6e59065 | 25 flutter-* / dart-* skills | BSD-3-Clause | none |

Not vendored: anthropics document skills (docx/pdf/pptx/xlsx — source-available, not open source);
Vercel deploy/optimize skills (vendor-specific actions); Superpowers brainstorming, worktree/branch-finishing,
subagent-driven-development, executing-plans, using-superpowers (interactive or clash with the kit).

NOT adopted (recorded so nobody re-litigates it):
- Superpowers as a *plugin*: its session-start bootstrap + interactive sign-off stall headless
  runs, and its worktree/branch/finish skills clash with a kit that owns branches and merges.
  Three skills were adapted instead.
- Trail of Bits testing-handbook skills: excellent but CC-BY-SA-4.0 — wrote our own fuzz-target.

Dev-only tools (never shipped in the product) go in a separate `tools/DEV-TOOLS.md`, apart from
the product's own `THIRD_PARTY.md`.
