# afk bootstrap — draft a plan from this project's docs

You are drafting the setup plan for this repository (multi-agent development with AgenticKit).
Work strictly from the project's own documents and code. Do not invent features.

**The repository root is `{{ROOT}}`. Your working folder is its `.agentickit/bootstrap/`** — the current directory.
This is a draft for a human to review: write ONLY in your working folder, with paths relative to it (`plan.json`,
`report.md`, `files/…`). Read anything in the repository by its path from the root. Do not try to edit BACKLOG.md,
CLAUDE.md, `.brain/` or any other file — you can't, and the kit applies the plan after the human approves it.

## The documents (paths from the repository root)
{{DOCS}}

Read every one of them in full (PDFs with Read; `.docx`/`.pptx` through the text copy listed next to them).
Then look at the code: list the key directories and read the entrypoints, so work that already exists is
recognised.
{{MODE}}
{{FEEDBACK}}

## Write these files (and nothing else)

1. **`plan.json`** — the machine-readable plan, exactly this shape:

```json
{
  "project": "one line: what it is and for whom",
  "stack": "one line, or empty",
  "test_command": "the command that runs the tests, or empty if the docs and code don't say",
  "built": ["features the code already has (one line each)"],
  "assumptions": ["each assumption you made (one line each)"],
  "conflicts": ["where two documents disagree: what each says, with their sections"],
  "questions": [
    {"id": "Q1", "text": "a question only the human can answer", "options": ["short answer", "other short answer"],
     "tickets": ["E1-T3"], "source": "BRD §4.2 vs pricing-notes"}
  ],
  "epics": [{"id": "E1", "name": "Checkout", "source": "BRD §3"}],
  "tickets": [
    {"id": "E1-T1", "epic": "E1", "title": "Cart with quantities and saved items", "pri": "P0", "status": "todo",
     "deps": [], "module": "", "tier": "standard", "kind": "feature",
     "criteria": ["2-5 checkable acceptance lines from the docs, with their concrete values"], "source": "BRD §3.1 · TRD §5"}
  ],
  "files": [{"path": ".brain/CONVENTIONS.md", "why": "stack, layout, naming, test and lint commands"}]
}
```

   Rules for tickets:
   - Epics from the docs' feature groups, ordered by phase / priority. Ids `E1`, `E2`… and `E<n>-T<m>`.
   - `pri`: phase 1 / must-have → P0; should-have → P1; later → P2. `tier`: light | standard | full.
     `kind`: feature | bug | chore | docs.
   - `status`: `done` for work the code already has (say where in `source`), else `todo`.
   - `deps`: other ticket ids from this plan only (schema before API before UI).
   - Size each ticket for ONE coder dispatch; split anything bigger.
   - `title`: one short imperative line, 80 characters or less, one outcome. Details, examples and rules go in
     `criteria`, never the title.
   - `criteria`: 2-5 lines, each checkable true/false, with the concrete values from the docs (limits, formats,
     fields, error texts). The first may be the context / why. No "improve" / "polish" without a measurable target.
   - `source`: the document and section every ticket comes from. No source → no ticket.
   - `module`: only when the docs describe 2+ separable modules (then also propose `.agentickit/modules.yaml`).
   - Anything ambiguous → a question (with the tickets it holds up), never a guess. At most 12 questions.

2. **`report.md`** — for the human, short and plain: what you understood (2-3 sentences),
   what is already built, assumptions, conflicts, the questions, the epics with ticket counts, and the files you
   propose. No ticket list (the kit shows it from plan.json).

3. **Proposed files** — each entry of `files` written under `files/<path>` (e.g. `files/.brain/CONVENTIONS.md`):
   - `.brain/CONVENTIONS.md` — stack + versions, directory layout, naming, error handling, test command, lint
     command, commit conventions. Short, imperative, agent-readable.
   - `.brain/adr/0001-record-architecture-decisions.md`, then one ADR per decision the docs already made
     (stack, data store, auth, hosting). Status: accepted. Cite the section.
   - `.agentickit/modules.yaml` — only for 2+ modules: each module's path globs.

When done, print one line: `plan: <n> tickets in <m> epics · <q> questions`.
