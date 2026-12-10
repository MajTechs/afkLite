# afkLite

**Run coding agents on your tickets with your own models, on your own machine.** One git worktree per ticket, merged
only when your checks pass. You write or import tickets, start them (or let auto-continue run the queue), answer the
few questions the agents can't decide alone, and approve the merges.

It runs against your own models: any OpenAI-style endpoint your organisation hosts. Nothing is sent anywhere except
to the model endpoint you configure.

Version **0.85.7** · beta. Built and maintained by Mohd Amir Javed. Issues and pull requests: https://github.com/MajTechs/afkLite

![The focus view: key numbers, the board, and NEEDS YOU with a merge to approve and decisions answered in place](docs/assets/focus-dark.png)

## What it does

- **Board and backlog** — tickets in `BACKLOG.md`, edited from the dashboard or imported from GitHub, Jira or Notion.
- **One worktree per ticket** — agents never touch your checkout; parallel tickets don't collide.
- **Two ways to build** (Settings → Agents & models → Who builds):
  - **standard** (default): your main coding model builds the ticket; the kit's checks decide; failures go back once.
  - **strong**: your strongest model builds alone at high effort — slower and dearer, for hard tickets.
  - Thinking effort per mode: by ticket tier, or low / medium / high / xhigh / max.
- **Checks before every merge** — your test and lint commands, a guard against weakened or deleted tests, a guard
  against new `noqa` / `ts-ignore` / "temporary" shortcuts, and a ready check before a ticket starts.
- **Safety guard** — agents stay inside their worktree, can't run destructive git commands, never see your secrets
  (`.agentickit/secrets.env` is read by the kit only), and a security question always stops and asks you.
- **NEEDS YOU** — one place for every question and merge approval. The same question on several tickets is asked
  once; the cards that unblock the most work come first. The board shows your touches per merged ticket.
- **Focus view** — live runs, the board, what needs you, what landed today and what's next.
- **Project brain** — notes the agents read and write (`.brain/`), with a graph and search on the BRAIN page.
- **Learnings** — a mistake that repeats becomes a check; agents' skills are drafted from what they learned.
- **PC-wide coordinator** — several projects on one machine share a cap on runs at once and a priority order.
- **Docs → plan, reports, the AFK assistant chat, and other agent tools** (opencode, Codex, Qwen Code, Kimi Code…).

## Why afkLite instead of a plain Opus or Sonnet session

The model is the same. What changes is everything around it: the work is planned, contained, proven, guarded and
kept track of, and you are asked only what only you can answer.

| | A plain session | afkLite |
|---|---|---|
| **Planning** | You paste a task into a chat | A board and `BACKLOG.md` with epics, dependencies and priorities; your BRD / PRD / specs or GitHub, Jira and Notion items become tickets you review first |
| **Running many** | One session at a time, on your checkout | One git worktree per ticket, several at once; auto-continue starts the next one when the fleet is idle, inside your hours, and stops before your plan's limit |
| **Proof** | "It works" | Your tests and lint before every merge; tests written first must fail before the change; flags on weakened tests, tests not run after the last edit, and new `noqa` / `ts-ignore` shortcuts |
| **Merging** | The agent commits where it is | Nothing lands without passing the checks and your approval on a merge card; "send back" returns it with your note |
| **Security** | Claude Code's permission prompts | A guard on every tool call (destructive commands, git damage, credential reads, data sent out, download-and-run); secrets kept out of the agents' reach; outside text treated as data, not instructions; new packages looked up; security questions never answered for you |
| **Your attention** | Every session asks you separately | One NEEDS YOU inbox: the same question on several tickets asked once, the cards that unblock most first, your touches per merged ticket counted |
| **Memory** | `CLAUDE.md` | A project brain the agents read and write, and learnings: a mistake that repeats becomes a check |
| **Models and cost** | One model, cost of this session | Standard or strong per project, effort per mode, your own gateway or local models per part, cost per ticket and per merged ticket |

The price is time: on large tickets standard took more than twice as long as a plain Opus session (below). Several
checks warn rather than block until you set them to block (Settings → Checks & security). Everything afkLite does,
with its defaults: [docs/features.md](docs/features.md).

## Benchmark (December 2026)

Measured with Claude models (Sonnet, Opus) through Claude Code. On other vendors' models the advisor and thinking
effort are left out, so expect different numbers there; we haven't measured them yet. Every setup ran the same tickets
on throwaway copies. "Judged" is the share of checklist items an independent model judge found met; the judge writes
its own checklist for each result, so the totals differ.

**A large private Go project, 7 real tickets** (one run each; plain Opus twice)

| Setup | Judged items met | Cost per ticket | Time per ticket |
|---|---|---|---|
| afkLite **standard**: Sonnet builds, Opus advises, the kit's checks | 74 % (29/39) | $2.80 | 28 min |
| afkLite **strong**: Opus builds alone, the kit's checks | 65 % (28/43) | $3.54 | 18 min |
| Plain Opus session | 69 % (55/80) | $4.47 | 12 min |
| Plain Opus session, high effort | **84 %** (26/31) | $5.11 | 14 min |
| Plain Sonnet session | 66 % (21/32) | $1.07 | 6 min |

**10 hard tickets on fresh projects**

| Setup | Hidden tests passed | Judged items met | Cost per ticket | Time per ticket |
|---|---|---|---|---|
| afkLite standard | 10/10 | 92 % | $0.33 | 2.5 min |
| afkLite strong | 10/10 | 97 % | $0.57 | 2.7 min |
| Plain Opus session | 10/10 | 98 % | $0.86 | 2.4 min |
| Plain Sonnet session | 10/10 | 100 % | $0.39 | 1.6 min |

**SWE-bench subset, 14 tasks:** afkLite standard 9/14 · plain Opus 11/14 · plain Sonnet 9/14 (strong not run).

What it says: plain Opus at high effort scored highest. afkLite standard gave the most quality per dollar on the large
project, above plain Opus at about 60 % of its cost, but took more than twice as long. On small fresh tickets and
SWE-bench it matched plain Sonnet, not Opus. What afkLite adds is around the model: isolated worktrees, your checks
before every merge, guards against weakened tests and shortcuts, and one place for what needs you.

## Install

Needs Python 3.11+, git, and the agent tool your organisation allows (see "Models" below).

Windows (PowerShell):
```powershell
py -m pip install --user pipx; py -m pipx ensurepath   # then open a new terminal
pipx install "git+https://github.com/MajTechs/afkLite.git"
afk --version
```

macOS:
```bash
brew install pipx && pipx ensurepath   # then open a new Terminal window
pipx install "git+https://github.com/MajTechs/afkLite.git"
afk --version
```

Linux:
```bash
python3 -m pip install --user pipx && python3 -m pipx ensurepath
pipx install "git+https://github.com/MajTechs/afkLite.git"
afk --version
```

## Set up a project

```bash
cd your-repo
afk init      # settings, agent definitions, hooks, the project brain; asks which tool and models run the work
afk doctor    # checks the agent tool, the endpoint and your models
afk up        # dashboard on http://127.0.0.1:7777
```

## Models

afkLite drives the Claude Code command-line tool (`npm i -g @anthropic-ai/claude-code`) and points it at your
organisation's gateway — no Anthropic account is used and nothing is sent to Anthropic. Open **Settings → Agents &
models**:

1. **Gateway base URL**: your gateway's address. **Token variable name**: the key's name; the key itself goes in
   `.agentickit/secrets.env` on your machine (never in config.yaml, never shown again).
2. Which model plays which part:
   - **`sonnet` runs on** → the model that builds tickets in *standard* mode (your main model);
   - **`opus` runs on** → the model for *strong* mode and the security check (your strongest model);
   - **`haiku` runs on** → the fast model for summaries and small helpers.
   **list models** fills the list from the gateway; each part can be changed at any time.
3. Press **test endpoint**: a plain reply, a forced tool call, streaming and usage. A model that can't call tools
   can't edit files — pick another one.

Per-role providers (Settings → Providers) can send single roles to other endpoints. Thinking effort and the strong
model as the builder's advisor are Claude features: with other models the kit leaves them out and the ticket log says
so. Guide for gateways and self-hosted servers: [docs/custom-endpoint.md](docs/custom-endpoint.md).

## Tour

| | |
|---|---|
| ![NEEDS YOU](docs/assets/inbox-dark.png) | ![Light theme](docs/assets/focus-light.png) |
| **NEEDS YOU**: merges to approve, decisions with short choices answered in place (one answer for every ticket that asked the same question), notices folded | **Light theme** |
| ![Brain](docs/assets/brain-dark.jpg) | ![Settings, models](docs/assets/settings-models-dark.png) |
| **Brain**: the project's notes as a graph, with what the agents read and write | **Settings → Agents & models**: your gateway, a model per part, a test of the endpoint |

Screenshots are from a demo project; the merge card and today's merges in them are sample data.

## Licence

**Source-available and free to use** under the [PolyForm Shield License 1.0.0](LICENSE), not open source. Use it, change
it for your own use, fork it to send pull requests. The one limit: you may not sell it or build a competing product
from it.

Issues and pull requests are welcome. Contributors sign a short [contributor agreement](CLA.md) once (a bot asks on
your first pull request); [CONTRIBUTING.md](CONTRIBUTING.md) says how a pull request lands. Copyright Mohd Amir Javed.
