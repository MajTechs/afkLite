# What afkLite does

Everything in this build, grouped, with its default. "Warn" means the merge card shows an amber row and you decide;
"block" stops the merge. Most switches are under Settings; `afk policy` prints every rule in force for a project.

Compared with a plain Opus or Sonnet session: the model is the same, everything listed here is what's around it.

## Planning and tickets

- **Board and backlog** — `BACKLOG.md` with epics, dependencies, priorities and tiers (light / standard / full),
  edited from the dashboard or a terminal (`afk chat`, `afk bug`, `afk plan`).
- **Docs → plan** — your BRD, PRD, specs (md, pdf, docx) become a draft backlog you review before it's added; the
  documents' open questions go to NEEDS YOU. `afk bootstrap --docs PATH` does the same in a terminal.
- **Ticket import** — GitHub issues, Jira (Cloud or your own server) and Notion: you see each item before it lands,
  and its text is fenced as untrusted.
- **Ready check** — before a ticket starts on its own: does it need you first (a person's action, a secret, a folder
  outside the project, a time or quota)? Then it waits instead of failing.
- **Agent guide** — `afk guide` gives the agent that writes your tickets the format and the rules.

## Running work

- **One git worktree per ticket** — your checkout is never touched; tickets run side by side without colliding.
- **Two ways to build** — *standard* (your main model builds, the strong model advises on Claude, the kit's checks
  decide) and *strong* (your strongest model alone); thinking effort per mode or per ticket tier.
- **Auto-continue** *(off by default)* — the next ticket starts when the fleet is idle, inside your working hours,
  in lane and dependency order.
- **Plan-window guard** *(on)* — new tickets wait before your plan's limit (pause at 95 %, a 5-hour-window margin, a
  weekly share kept for you); a fail-safe can send new runs to your own endpoint when the limit hits *(off)*.
- **Stuck detector** *(on)* — the same call with the same result or error, turns without a tool call, A↔B loops or no
  progress hand the ticket back instead of burning tokens.
- **PC-wide coordinator** — several projects on one PC share a cap on runs at once and a priority order (PROJECTS
  page). One build at a time on the PC *(on)*.
- **Kill switch** — `afk kill` pauses the queue, turns auto-continue off and stops live runs. `afk watch` keeps the
  daemons alive.

## Proof before a merge

- **Your checks** — test and lint commands before every merge; heavy ones can run after several merges or when the
  queue is idle, and the merge that broke them is found.
- **Tests first** *(on)* — acceptance tests are written first and must fail before the change.
- **Mutation check** *(on)* — operators in the new code are flipped to see whether the tests catch it.
- **Proof the tests ran** *(warn)* — tests must have run after the last code change and been green.
- **Weakened tests** *(warn)* — deleted tests, skips and loosened assertions in the branch diff.
- **Suppression guard** *(warn)* — new `noqa`, `ts-ignore`, `eslint-disable`, `nolint` and "temporary" comments.
- **Tests on the merged result** *(warn)* and **project rules as checks** *(warn)*.
- **Done-gate** — an agent that calls itself finished while gaps remain is sent back to work (up to 3 times a run).
- **Merge card** — every check in one place; merge, or "send back" with a note that returns the ticket to its branch.
  A review finding that repeats becomes a check after 3 tickets (you're asked first).

## Security

- **Guard on every tool call** — refuses destructive commands outside the worktree, git damage, reading credential
  files, secrets in clear text on a command line or in a file, sending data to paste / tunnel / request-bin sites,
  changes to the kit's own control files, and downloading code and running it in the same command.
- **Command firewall** *(warn)* — what a delete would really remove, after expanding `~`, `$HOME`, `%USERPROFILE%`.
- **Secrets** — kept in `.agentickit/secrets.env`, read by the kit only; a secret pasted into a ticket is removed
  before it reaches any agent.
- **Outside text is data** *(warn)* — web results, imported issues and documents are fenced as untrusted; a web
  result that addresses the agent is flagged.
- **New dependencies** *(warn)* — every new npm / PyPI package is looked up before the merge.
- **Security check** — added when a change touches security-sensitive paths; security, secret, access, delete and
  spend questions are never grouped or answered for you.
- **Shell sandbox** *(off)* — Claude Code's own OS sandbox for agent shells on macOS / Linux.
- **`afk redteam`** attacks the kit's own defences; **`afk policy`** lists every rule in force.

## Your attention

- **NEEDS YOU inbox** — merges to approve, decisions as short choices answered in place ("later" folds one away),
  notices folded; one count everywhere.
- **Grouped questions** — the same question on several tickets is one card with "answer all N"; cards that unblock
  the most work come first.
- **Attention metric** — your touches per merged ticket over the last 7 days, with the trend.
- **Focus view** — live runs, the board, what needs you, what landed today, what's next.
- **Talk to a run** — a message from the dashboard reaches the agent at its next tool call.
- **Notifications** — desktop pop-ups *(on)* and browser alerts *(on)*; digests and reports while you're away.
- **Kit assistant** — ask the kit in plain words (dashboard chat or `afk chat`); every change waits for your OK.

## Memory and learning

- **Project brain** — `.brain/`, notes the agents read and write, with a graph and search on the BRAIN page.
- **Learnings** — routine lessons filed on their own, critical ones wait for you, a weekly check, area-scoped briefs.
- **Skills and MCP** — which skills earn their tokens, name-only / off for the rest; new skills and servers are staged,
  scanned and reviewed first; learnings can become skills.

## Models and cost

- **Your gateway** — any OpenAI-style endpoint; a model per part (builder, strong, fast) and an endpoint test.
- **Per-role providers** — local models (Ollama, LM Studio), OpenRouter, DeepSeek, or other agent CLIs (Codex,
  Cursor, opencode, Qwen Code, Kimi Code).
- **Cost per ticket** — per run and per merged ticket (`afk outcomes`).
- **Runaway-cost ceiling** *(on)* — warns at 1.5× and stops a run at 3.5× the usual cost of its tier.
- **Run cap** *(off)* — at most N agent runs per 5 hours.
- **Lean context** *(on)* — long test and build output cut to its failures; command output capped.

## Keeping track

- **Commit trailers** — every commit an agent makes names its run and ticket.
- **Events and logs** — per ticket (`afk events`), a morning digest (`afk digest`), retros on escalations
  (`afk retro`), a golden test suite for the kit itself (`afk eval`).
- **Idle-time automations** *(off)* — architecture scan, dependency audit, dead-code sweep, each writing a report.
- **One-click update** — waits for idle, backs up, restarts and rolls back if needed.
- **MCP server** — another AI client on this PC can drive the kit (`afk mcp`).
