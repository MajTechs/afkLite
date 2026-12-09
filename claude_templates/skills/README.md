# AgenticKit skill templates (UPGRADES §55)

Language-agnostic Claude Code **project skills**. Copy the ones you want into your repo's
`.claude/skills/<name>/` and fill the `{{PLACEHOLDERS}}`. Only a skill's `name` + `description`
sit in context until it is used; the body loads on use and stays, so each `SKILL.md` is kept
short (long material goes in a `reference.md`).

## Adopt
1. `cp -r claude_templates/skills/<name> <project>/.claude/skills/<name>`
2. Fill every `{{PLACEHOLDER}}` (grep for `{{`).
3. For an agent to load a skill on demand, its `tools:` list MUST include `Skill`. Without it
   a subagent can only `Read` the SKILL.md by path.
4. Preload the ONE skill an agent always needs via its frontmatter `skills:` (coder → build-test,
   architect → slice-planning). Everything else is loaded on demand through the `Skill` tool.

## Who preloads what (suggested)
| agent | preload | loads on demand |
|---|---|---|
| coder | build-test | tdd-regression-first, bug-investigation |
| architect | slice-planning | adr-writing |
| reviewer | — | receiving-code-review |
| security-auditor | — | third-party-intake |
| librarian | — | librarian-pass |
| planner / you | — | ticket-writing |

## Placeholders
| placeholder | meaning |
|---|---|
| `{{BUILD_CMD}}` / `{{TEST_CMD}}` | the project's build / test commands |
| `{{GATE_CMD}}` | an optional secondary gate (lint, portability build) |
| `{{PACKAGE_CMD}}` | how a deliverable is packaged, if any |
| `{{TEST_GLOBS}}` | globs that identify test files (for the TDD / review skills) |
| `{{PERF_TARGET}}` | the project's performance budget, if any |

Third-party skills and their licences are recorded in `THIRD_PARTY_SKILLS.md`.
