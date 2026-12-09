---
name: slice-planning
description: Break an epic into ~60-minute, independently testable slices with a feature switch and a sealed task JSON per slice (the kit schema). Use when an architect turns a big ticket into buildable units.
---
# slice-planning

- **Epic page** first: the feature, its public surface, the feature switch that hides it until done.
- **Slices** are ~60 min of work, each independently buildable + testable, numbered `<EPIC>.<n>`,
  each with a `module:` line and a `tier:` line. The LAST slice carries `final: true`.
- **Task JSON per slice** (`{{TASK_JSON_DIR}}/<TICKET>.task.json`, kit schema 1):
  `{schema, ticket, epic, title, branch, feature_switch, smoke, items:[{id, text, check, passes:false,
  evidence:""}]}`. Each item's `check` names a REAL test or command. Agents may later change only
  `items[*].passes` and `items[*].evidence`; the kit seals the rest.
- Keep slices non-overlapping in the files they touch so two can run in parallel as a trivial
  keep-both. Run `afk taskjson seal <path>` is the kit's job at first start — don't pre-seal.
- Hand the plan to the human/supervisor to approve before work starts.
