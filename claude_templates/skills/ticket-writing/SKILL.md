---
name: ticket-writing
description: Write a BACKLOG.md ticket an agent can build without guessing — a short imperative title, then context, rules with real examples, acceptance lines and how to check it. Use whenever you add or rewrite a ticket (BACKLOG.md, the kit's create_ticket tool, or a plan).
---
# ticket-writing

A ticket is the prompt every stage (architect, coder, QA, reviewer) reads. Vague or crammed tickets cause re-reads,
rework and loops. Write it so a new engineer could build it without asking.

**Format** (BACKLOG.md — the kit parses this exactly):

```
- <ID> | todo | <P0|P1|P2> | <title> | deps: <ids or ->
  <detail lines, 2-space indented — never start one with "- "; use "• " for bullets>
  module: <name>          (only when .agentickit/modules.yaml exists)
  kind: feature|bug|chore|docs|refactor   tier: light|standard|full   (optional)
  skills: go-test, seo-audit   or   skills: coder=go-test; reviewer=web-design-guidelines   (optional: skills to use)
```

**Title** — one line, **80 characters or less**, imperative, one outcome.
- Good: `Fix discount codes ignored at checkout` · `Add admin type-check to merge checks`
- Bad: the whole spec, IDs, examples or file lists in the title; `Improve video page`; `Various fixes`.

**Detail lines**, in this order (skip what doesn't apply):
1. **Context / why** — 1-2 lines: what's wrong today or what the user needs. For a bug: the real input and the wrong
   result (`code SAVE10 on a 20.00 cart still charges 20.00`).
2. **Rules** — the exact behaviour, one per line, with concrete values (thresholds, formats, IDs, endpoints).
3. **Acceptance** — 2-5 lines that can each be checked true/false: `• SAVE10 on a 20.00 cart charges 18.00`,
   `• a second code replaces the first`, `• go test ./... green`.
4. **Where** — files or modules if you know them (`backend/pkg/cart/discount.go`). Don't guess paths.
5. **Out of scope** — what not to touch, when it's tempting (`don't change the existing pages' look`).
6. **Check** — how to verify: a test command, or the manual steps and the expected screen.

**Size** — one ticket = one coder session. More than ~5 acceptance lines or two unrelated outcomes → split it and
link with `deps:`.

**Words** — no "improve", "polish", "clean up", "make it better" without a measurable target. Name the thing.
Write the numbers. Quote error messages exactly.
