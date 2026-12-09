---
name: skill-creator
description: Create a new project skill correctly — short SKILL.md (name + description + <120-line body), reference.md for long material, scripts beside it, Skill in the agent's tools list. Use when adding a new skill to this project.
---
# skill-creator

Imported from anthropics/skills (Apache-2.0); keep the upstream LICENSE if you vendor the full
version. One headless note added below.

- A skill is `.claude/skills/<name>/SKILL.md` + optional `reference.md` + scripts.
- **Frontmatter:** `name` (kebab-case) and `description` (ONE line: what it does + WHEN to use it —
  this is all that sits in context until the skill loads, so make the trigger obvious).
- **Body ≤ ~120 lines.** Long material → `reference.md`, loaded on demand. The body loads on use
  and STAYS in context, so keep it tight.
- **Scripts** go beside the SKILL.md; call them by path. Prefer a status-file + poll over blind
  sleeps (see build-test).
- **Headless note:** skills must not require interactive sign-off or a session-start bootstrap —
  those stall headless `claude -p` runs. Everything must work non-interactively.
- Test it: a subagent needs `Skill` in its `tools:` list to load one on demand.
