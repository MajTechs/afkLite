# afkLite — configuration reference (v0.85.7)

Everything lives in `.agentickit/config.yaml` (plus `.agentickit/models.json`,
`.agentickit/secrets.env`, `.agentickit/schedules.yaml`). Unknown keys are ignored, so a config
written for an older daemon still loads. Most of this is **editable live from the dashboard
⚙ Settings panel** (changes apply on the next run — no daemon restart).

## Quick start
```
afk init      # scaffolds .agentickit/, .claude/ (agents+hooks+skills), .brain/wiki/, launchers
afk doctor    # checks backends
afk up        # starts the daemon + dashboard (default :7777)
```

## git — merge policy & gate
```yaml
git:
  integration_branch: FaceFilters   # the ONLY branch ticket work merges into (main checkout)
  protected_branches: [main]        # never checked out / merged / pulled into
  allow_push: true                  # false = agents' git push is rejected outright
  guard_main_checkout: true         # block checkout/switch/stash/reset in the main checkout
  merge_mode: agent                 # agent (git-agent + hook gate) | kit (§49 pre-merge checks + kit merge)
  auto_merge: false                 # dashboard toggle; auto-approve a gate when all checks pass
  allowed_dirty: []                 # tracked paths that may be dirty in the target (fnmatch/basename)
  manual_pass_seconds: 600          # merge-gate veto window (= Claude Code's hook timeout)
  design_docs_glob: ""              # docs/architecture/{ticket}-*.md shown on the merge card
  ledger_path: .brain/runs/{ticket}.md
```

## slices — epics / done-gate / handoff (§43–§45)
```yaml
slices:
  done_gate_blocks_cap: 3           # Stop-hook blocks per run before override -> HANDOFF
  subagent_gate: [coder]            # SubagentStop types the done-gate checks
  handoff_cap: 2                    # handoffs per slice before escalation (NEEDS YOU + stop)
  require_result_block: false       # true = a run without a RESULT block is a HANDOFF
  require_task_json: false          # true = COMPLETE needs a task JSON for every ticket
  task_json: .brain/wiki/epics/{epic}/{ticket}.task.json
  progress_log: .brain/runs/{ticket}.md
  followups: .brain/wiki/epics/{epic}/followups.md
  epic_page: .brain/wiki/epics/{epic}/epic.md
```

## checks — pre-merge pipeline + kit merge (§49, used when git.merge_mode: kit)
```yaml
checks:
  max_parallel: 2
  rerun_red: 1                      # retry a red check N times (a fail-then-pass = flaky, §56.8)
  log_dir: .agentickit/checks
  smoke: {cmd: null, timeout_minutes: 5, pass_regex: null}   # optional, runs inside the Stop hook
  pre_merge:
    - name: msvc-debug
      cmd: cmd /c "verify.bat {worktree}"   # {workdir}{worktree}{ticket}{epic}{branch}{log}{task_id}
      timeout_minutes: 20
      pass_regex: 100% tests passed
      summary_regex: (\d+%) tests passed
```

## stuck — no-progress detector (§46)
```yaml
stuck:
  mode: handoff                     # handoff (re-queue) | warn (notice only)
  same_action_result: 4
  same_action_error: 3
  monologue_turns: 3
  alternation: 6
  no_progress_minutes: 45
  streak_max: 8
  total_max: {Grep: 15, Glob: 15, Read: 40}   # 0 switches a pattern off
```

## security_globs + audit (§51)
```yaml
security_globs: ['**/*.cpp', 'src/**/*.h']    # [] = a security PASS is always required
audit:
  enabled: false                    # on = adds the implicit weekly-security-audit schedule
  schedule: "30 21 * * 0"           # local-time cron (Sunday 21:30)
  role: security-auditor
  surface_globs: []                 # default = security_globs
  full_globs: []                    # extra paths for a full sweep
  report_dir: .brain/security-audits
  ledger: .brain/security-audits/{date}.md
```

## report — metrics (§48)
```yaml
report:
  build_regex: "(cmake|ctest|ninja|pytest|npm|cargo|go test|...)"   # what counts as a build/test
  startup_tools: [Edit, Write, NotebookEdit]                       # end of the startup window
  baselines: {WEB-129: {cost_usd: 30, minutes: 90}}                 # dashboard comparison
```

## integrity — test-integrity guard (§56.5)
```yaml
integrity:
  enabled: false                    # on = the done-gate needs a `test-integrity:` ledger line
  test_globs: ['**/test_*', '**/*_test.*', '**/tests/**']
  golden_globs: ['**/*.golden', '**/__snapshots__/**']
  assertion_regexes: ['ASSERT_\w+', 'EXPECT_\w+', 'assert ']
  skip_regexes: ['DISABLED_', 'GTEST_SKIP', '@skip', 'xfail']
```

## budget — runs/5h + runaway ceiling (§56.4)
```yaml
budget:
  enabled: false
  max_agent_runs_per_5h: 60
  run_ceiling:
    enabled: false                  # warn at warn_mult× the tier median, kill at hard_mult×
    warn_mult: 1.5
    hard_mult: 3.5
    floor_usd: 5.0
    max_turns: 0                    # 0 = off; else passed as --max-turns
```

## context — handoff + auto-compact (v0.11 E)
```yaml
context:
  handoff_pct: 0                    # 0 = off; else kill at this % of the window -> HANDOFF "context NN%"
  window_tokens: 0                  # the model's window (also sets CLAUDE_CODE_MAX_CONTEXT_TOKENS for gateway models)
  auto_compact_window: 0            # sets CLAUDE_CODE_AUTO_COMPACT_WINDOW (gentle, in place)
```

## models — endpoint (gateway, v0.11 ③) + routing table
```yaml
models:
  provider: anthropic               # anthropic | litellm | bedrock | vertex | custom
  base_url: ""                      # e.g. http://localhost:4000 (LiteLLM). empty = Anthropic default
  auth_token_env: AGENTICKIT_GATEWAY_TOKEN   # name of the key in .agentickit/secrets.env
```
- The **token lives only in `.agentickit/secrets.env`** (gitignored by `init`), never in config.yaml.
- Per-role × per-tier model ids live in `.agentickit/models.json` (editable in the Settings → Models tab).
  `POST /api/models/fetch` lists the endpoint's `/v1/models`.
- A gateway routes to **Claude-family models only** (Claude Code does not run non-Claude models
  through a gateway). Non-Claude / Ollama is a future separate runner.

## claude_env — passthrough env (§56.1/§56.2)
```yaml
claude_env:
  CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL: 1h     # A/B the 1-hour subagent prompt cache
  CLAUDE_CODE_AUTO_COMPACT_WINDOW: 300000       # (or use context.auto_compact_window)
```

## auto_continue — start the next ticket when idle (§39)
```yaml
auto_continue:
  enabled: false
  hours: {start: "09:00", end: "21:00"}
  lanes: {main: [WEB-130.1, WEB-130.2], small: [WEB-200]}   # every lane ticket needs a module:
  brief_rules: .brain/auto-brief.md
  brief_dir: .brain/briefs
  poll_seconds: 60
```

## post_edit — PostToolUse fast checks (§56.9)
```yaml
post_edit:
  - glob: 'include/mw/**'
    cmd: 'clang --syntax-only -xc++ -Werror {file}'    # {file} = the edited path
```

## plan — your Claude plan's usage windows (v0.17)
```yaml
plan:
  auto_pause: true                  # pause the queue when a window crosses pause_pct; resume at reset
  pause_pct: 95
  alert_pct: 60                     # amber on the PLAN panel + a toast
```
Read from the Claude Code login (`~/.claude/.credentials.json`, macOS keychain) — the same 5 h / 7 d /
per-model windows the `/usage` command shows. Nothing is sent anywhere else.

## router — tier · effort · escalation (v0.21)
```yaml
router:
  mode: shadow                      # shadow = suggest + log only | auto = apply to tickets with no tier: line | off
  effort: true                      # pass the effort rows of .agentickit/models.json (manager --effort, Agent effort per role)
  escalation: true                  # 2nd handoff / failed check → +1 effort → +1 tier → full/xhigh
claude:
  strict_mcp: true                  # --strict-mcp-config: only the project's own .mcp.json servers load into runs
```
Effort rows live in `.agentickit/models.json` (`effort.<role>.<tier>`, `low|medium|high|xhigh`);
review roles resolve one tier up (`asymmetric_review: true`). Decisions are appended to
`.agentickit/router.jsonl`.

## cache / summaries / librarian (v0.18–v0.20)
```yaml
cache:
  subagent_ttl: 5m                  # sets CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL; 1h costs more per write, expires later
  warn_pct: 80                      # fleet card "ttl 3m" marker when an agent's cache is this close to expiry
summaries:
  enabled: true                     # one-line "what is it doing" per live run from the local Ollama model ($0)
  model: ""                         # empty = first installed Ollama model
  interval_s: 120
librarian:
  enabled: true                     # while idle ≥ 10 min: regenerates .brain/wiki/system/{decisions,recent-runs,digests}.md
  model: ""
  every_s: 600
```
Ollama is optional: without it summaries and digests are simply skipped.

## hooks and the watchdog (v0.17, v0.20)
- `afk hooks install|remove|show` — the user-level Claude Code hooks snippet that lets sessions you
  start by hand report to the daemon (observe-only; never blocks them).
- `afk watch add --port N` in a project, then `afk watch install` — restarts a daemon that
  stops answering (Task Scheduler / launchd / systemd --user).

## NEEDS HUMAN convention (agents emit; dashboard renders)
```
NEEDS HUMAN: [DECISION] <question> | OPTIONS: <a> | <b> | <c>   # selectable chips + free text
NEEDS HUMAN: [INFO] <what happened>                            # warning notice (no answer box)
```

## The wiki (knowledge layer, §53)
`init` seeds `.brain/wiki/` (`index.md`, `rules/`, `system/`), `.brain/wiki/epics/_template/`
(epic page + `slice-task.json`), and `.brain/tools/wiki_codemap.py` (stdlib code map). The
**librarian** curates (`librarian-pass` skill); regenerate the code map after a green verify:
```
python .brain/tools/wiki_codemap.py <src_dir> --out .brain/wiki/system/codemap.md
```

## brain — Obsidian vault + shared brain (v0.26)
`.brain/` opens in Obsidian as a vault (`brain.obsidian`, on): `init` / `agents sync` / `afk brain setup`
write `.brain/.obsidian/` and `HOME.md`, never overwriting. `afk brain link <git-url>` mounts a shared
notes repo at `brain.shared.path` (a submodule). Agents' `LEARNING:` lines are filed by the kit
(`brain.learnings`). `brain.shared.auto_pull_min` pulls on a timer while nothing runs;
`brain.shared.auto_push` pushes new learnings on their own.
v0.27.1: `brain.learnings_gate: verify` (default) holds each `LEARNING:` line as a proposal
(`.agentickit/learnings.json`, mirrored to `.brain/wiki/learnings-proposed.md`) until `brain.verify_after`
different tickets propose the same lesson or you verify it on the brain monitor; `off` files at once.

## judge — quick Haiku decisions (v0.27.1)
Off by default (`judge.enabled`). One Haiku call through the Claude CLI, no tools, a JSON answer with a
confidence; the kit acts only at `judge.threshold` (0.85) or above, otherwise the old path runs.
- `judge.permissions`: a permission prompt for a read-only or test command inside the run's own worktree
  is allowed at once (rules first; Haiku for an unknown command). Everything else still waits for you.
- `judge.verdicts`: a stage reply with no `FINAL:` line is read by Haiku instead of calling in the manager.
- `judge.stuck`: after `judge.stuck_after_min` (8) quiet minutes Haiku reads the run's last events;
  "stuck" at `judge.stuck_threshold` (0.9) stops it like the stuck detector would (work salvaged).
Every decision is in `.agentickit/judge.jsonl` and `GET /api/judge`; the reactor's agents panel (O) lists
them, and "wrong?" marks one (`POST /api/judge/{id}/wrong`) so the accuracy line counts it.

## CLI
```
afk taskjson seal|check|summary|lint <path>     # §45/§56.16 — lint an epic dir before a pilot
afk stats                                       # progress / branch / tokens at a glance
afk migrate [--dry-run]                         # v0.26 — move a project set up under the kit's old name
afk brain setup|link <url>|sync|status          # v0.26 — Obsidian vault, shared brain
```

<!-- generated: every knob, from settings_schema.py — edit the schema, then run tools/gen_config_ref.py -->

## Every knob (generated)

Path = the key in `.agentickit/config.yaml` (dotted). All of these are editable live in the dashboard ⚙ Settings; most apply on the next run without a daemon restart.

### Merge & gates

_How finished work lands: which branch it merges into, who may merge, what the done-gate checks before a run may call itself COMPLETE, and how many handoffs a slice gets before you are asked._

| path | type | default | what it does |
|---|---|---|---|
| `git.merge_mode` | one of `agent` / `kit` | `kit` | **Merge mode** — kit (the default since v0.80.72): the kit runs each stage as its own session, runs the pre-merge checks and merges itself. agent: one manager session runs the ticket and its git-agent merges; a hook gate asks you. |
| `git.integration_branch` | str | — | **Integration branch** — The ONLY branch ticket work merges into. Empty = no git policy. |
| `git.protected_branches` | list | — | **Protected branches** — Branches agents may never merge or pull into. |
| `git.auto_merge` | bool | `False` | **Auto-merge when every check passes** — Approve a merge card automatically when review, security, smoke and conflicts are all green. |
| `git.manual_pass_seconds` | int | `600` | **Merge-gate veto window (seconds)** — How long a gate card waits for you before the hook times out. |
| `git.allowed_dirty` | list | — | **Paths allowed dirty on merge** — Tracked files that may have uncommitted changes in the target checkout (fnmatch or basename). |
| `git.allow_push` | bool | `True` | **Agents may git push** — Off = every `git push` from an agent is rejected outright. |
| `git.guard_main_checkout` | bool | `True` | **Guard the main checkout** — Block checkout/switch/stash/reset/clean in the main checkout while an integration branch is set. |
| `git.design_docs_glob` | str | — | **Design-doc glob** — Shown on the merge card when the ticket has a design document. |
| `slices.plan_epics` | bool | `True` | **Plan each epic once** — Before an epic's first slice runs, the planner (Opus·high) writes every missing slice task file — acceptance checks, files, pitfalls — so the slices run on cheaper models without re-deriving the design. |
| `pr.enabled` | bool | `False` | **Land through a GitHub PR (CI watcher)** — Needs merge mode 'kit' and the gh CLI. Push, open a PR, merge when CI is green; CI failures go back to the ticket. Per ticket: 'merge: pr' or 'merge: quick' overrides. |
| `pr.base` | str | — | **PR base branch** — Empty = the integration branch. |
| `pr.poll_seconds` | int | `45` | **PR poll interval (s)** — How often open PRs are checked. |
| `pr.merge_method` | one of `merge` / `squash` / `rebase` | `merge` | **PR merge method** — 'merge' keeps the local worktree branch deletable after landing. |
| `pr.fail_cap` | int | `3` | **Same PR failure cap** — The same CI failure this many times -> NEEDS YOU and the watcher stops. |
| `pr.require_review` | bool | `False` | **Wait for an approving review** — Off = merge on green CI alone (branch protection still applies on GitHub). |
| `slices.handoff_cap` | int | `2` | **Handoffs per slice before escalation** — A run ending in HANDOFF re-queues the slice; after this many the slice is blocked and you are asked. |
| `slices.same_check_failure_cap` | int | `2` | **Same red check: stop after** — The same pre-merge check fails this many times in a row → the ticket stops and asks you (NEEDS YOU) instead of another paid rework run. Other failures keep their own limit. |
| `slices.same_failure_cap` | int | `3` | **Same failure: stop after** — The same handoff reason this many times in a row → the ticket stops and asks you instead of looping. |
| `slices.done_gate_blocks_cap` | int | `3` | **Done-gate blocks per run** — How often the Stop hook may send the agent back to fix a failed check before forcing a HANDOFF. |
| `slices.subagent_gate` | list | `['coder']` | **Subagents the done-gate checks** — SubagentStop types that get the same gate as the manager. |
| `slices.require_result_block` | bool | `False` | **A run without a RESULT block is a handoff** — Strict mode: no `RESULT: COMPLETE\|HANDOFF\|BLOCKED` block → treated as HANDOFF. |
| `slices.require_task_json` | bool | `False` | **COMPLETE needs a sealed task JSON** — Every ticket must have `.brain/wiki/epics/<epic>/<ticket>.task.json` with all items passed. |
| `done_when.enabled` | bool | `True` | **Verify acceptance items before COMPLETE** — The done-gate re-runs each item's own check (path_exists / file_contains / the project's own test or build command) when the agent marks it passed. A failing check blocks with its output. |
| `done_when.allow` | list | — | **Extra commands item checks may run** — Command prefixes, comma-separated. |
| `done_when.budget_s` | int | `240` | **Gate time budget (seconds)** — Total time the item checks may take in one Stop. |

### Agents & models

_Who builds your tickets, with which models and how much thinking effort, and where requests go: Claude Code's own login, Bedrock / Vertex, or a gateway in front of your own models. Claude Code still runs the agents, so a non-Claude model must handle tool calls and streaming — 'test endpoint' checks that before you route work to it._

| path | type | default | what it does |
|---|---|---|---|
| `models.provider` | one of `anthropic` / `litellm` / `bedrock` / `vertex` / `custom` | `anthropic` | **Provider** — anthropic = Claude Code's own login/API; litellm/custom = an Anthropic-format gateway URL (LiteLLM in front of your own OpenAI-compatible models); bedrock/vertex = cloud SDK flags. |
| `models.base_url` | str | — | **Gateway base URL** — Empty = api.anthropic.com. For LiteLLM e.g. http://localhost:4000. |
| `models.auth_token_env` | str | `AGENTICKIT_GATEWAY_TOKEN` | **Token variable name** — Name of the key in .agentickit/secrets.env (gitignored) that holds the gateway/API token. |
| `gateway_token` | secret | — | **Gateway / API token** — Stored only in .agentickit/secrets.env. Leave blank to keep the current one. Not needed for provider=anthropic on a Max login. |
| `models.map.sonnet` | str | — | **`sonnet` runs on** — The model that builds tickets in standard mode, and every helper that asks for sonnet. Blank = Claude's Sonnet. |
| `models.map.opus` | str | — | **`opus` runs on** — Your strongest model: strong mode, the security check, and the advisor in standard mode (Claude models only). Blank = Claude's Opus. |
| `models.map.haiku` | str | — | **`haiku` runs on** — Your fastest model: summaries, digests, suggested answers and small helpers. Blank = Claude's Haiku. |
| `models.map.fable` | str | — | **`fable` runs on** — Used only when fable is picked as the strong model. Blank = Claude's Fable. |
| `models.custom` | json | — | **Your models — price, context window, max output** — One row per model the kit doesn't know: id, in/out (and cache_read) $ per million tokens, window, max_output. Prices 0 for a local model. 'list models' can fill this from LiteLLM. |
| `models.compat.disable_experimental_betas` | one of `auto` / `true` / `false` | `auto` | **Strip pre-release API fields (gateway)** — auto = on for litellm/custom. Sets CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1 — OpenAI-backed routes reject context-management and beta tool fields with a 400. |
| `models.compat.attribution_header` | one of `auto` / `on` / `off` | `auto` | **Claude Code attribution block (gateway)** — auto = off for litellm/custom (CLAUDE_CODE_ATTRIBUTION_HEADER=0), so a non-Anthropic upstream doesn't see it at the head of the prompt. |
| `models.compat.effort` | one of `auto` / `pass` / `drop` | `auto` | **Effort on a gateway** — auto = sent only when the gateway's model is a Claude model; other models reject the field and the stage stops at launch. pass = always send it, drop = never. |
| `models.compat.advisor` | one of `auto` / `pass` / `drop` | `auto` | **Advisor on a gateway** — standard mode gives the builder the strong model as Claude Code's advisor — a Claude feature. auto = only when the gateway's strong model is a Claude model (else the builder works alone and the ticket log says so); pass = always, drop = never. |
| `models.compat.quiet` | one of `auto` / `on` / `off` | `auto` | **Nothing to Anthropic on a gateway** — auto/on = a gateway project's Claude Code sends no telemetry, error reports or update checks (CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC and friends). off = Claude Code's own defaults. |
| `models.limit_backoff_min` | int | `0` | **Wait after a rate limit (minutes)** — 0 = automatic: 10 min on a gateway (its rate limit, not a Claude plan), 60 min otherwise, when the error names no reset time. The ticket starts again by itself after it. |
| `models.model_retry_tries` | int | `3` | **Retries when the endpoint rejects a model** — A gateway that turns down a model id it lists (unrecognized_model): the stage waits (the time above) and its session carries on, this many times. 0 = off. |
| `models.fallback` | json | — | **Fallback models** — Off unless set. {model id or alias: model id} — when the endpoint rejects a model, runs use its fallback at once (for the minutes below) instead of waiting. |
| `models.fallback_minutes` | int | `60` | **Use a fallback model for (minutes)** — How long runs stay on a fallback model before trying the original again. |
| `fallback.enabled` | bool | `False` | **Fail-safe: fall back to your own endpoint** — When Claude hits a usage limit, nears it, or keeps failing with API/network errors, new runs go to the endpoint below (all roles) and come back on their own. |
| `fallback.base_url` | str | — | **Fallback endpoint URL** — An Anthropic-format gateway, e.g. LiteLLM in front of your models. |
| `fallback_token` | secret | — | **Fallback endpoint token** — Stored only in .agentickit/secrets.env as AGENTICKIT_FALLBACK_TOKEN. |
| `fallback.map.sonnet` | str | — | **Fallback: `sonnet` runs on** — Your builder model during a fallback. |
| `fallback.map.opus` | str | — | **Fallback: `opus` runs on** — Your strongest model during a fallback. |
| `fallback.map.haiku` | str | — | **Fallback: `haiku` runs on** — Your fastest model during a fallback. |
| `fallback.near_limit_pct` | int | `90` | **Fallback at plan usage (%)** — Switch before the wall; the plan auto-pause is skipped while a fallback is configured. |
| `fallback.errors` | int | `2` | **Fallback after N API errors in a row** —  |
| `fallback.back_after_min` | int | `30` | **Try Claude again after (minutes)** — Only for an error-triggered fallback. |
| `claude_env` | json | — | **Extra environment for every run** — KEY: value pairs passed to each `claude -p` (and its subagents). |
| `pipeline.mode` | one of `standard` / `strong` / `kit` | `standard` | **Who builds** — standard (default): one Sonnet session builds the ticket with the strong model as its advisor; the kit's checks decide and send failures back once; a security check runs when one is required. strong: the strong model builds alone from a short brief at high effort, then the same checks — it costs more, and on the December benchmark's large tickets it didn't score higher than standard. kit (legacy): architect → coder → reviews → QA as separate sessions — its settings are on the Legacy tab. lean, auto and manager were retired in v0.84.0 and run as standard. |
| `core.strong_model` | str | `opus` | **Strong model** — standard: the builder's advisor and the security check. strong: the builder. opus (default) or fable (opt-in; bills to usage credits on some plans) or any model id. On a gateway, opus means the model set in the opus field below. |
| `core.builder_model` | str | `sonnet` | **standard: builder model** — The one session that builds the ticket in standard. sonnet (default) or any model id; on a gateway, sonnet means the model set in the sonnet field below. |
| `pipeline.standard_effort` | one of `tier` / `low` / `medium` / `high` / `xhigh` / `max` | `tier` | **standard: thinking effort** — tier (default): light tickets low, standard medium, full high. Or one effort for every ticket. |
| `pipeline.strong_effort` | one of `tier` / `low` / `medium` / `high` / `xhigh` / `max` | `high` | **strong: thinking effort** — high (default). xhigh / max think longer and cost more; tier = light low, standard medium, full high. |

### Providers

_Run a role somewhere other than your Claude plan: a local model (Ollama, LM Studio — nothing leaves this PC), OpenRouter, DeepSeek, or OpenAI / Gemini through LiteLLM. You choose per role; nothing switches on its own except the 'on limit' roles you set, which take over while your plan is at its limit and switch back at the reset (with a notification). Mixed roles run in the kit pipeline (one session per stage). Other models are weaker at Claude Code's tool loop — expect more retries; the outcome record shows it per model._

| path | type | default | what it does |
|---|---|---|---|
| `cli_agents.enabled` | bool | `False` | **CLI agents: on for this project** — Lets the roles below run on another vendor's coding-agent CLI (Cursor, Codex, Gemini, Copilot, Kimi, Qwen, opencode…) instead of Claude Code. Off: a role routed to one waits with a message. |
| `cli_agents.roles` | json | — | **CLI agents: roles** — Role → tool and model, e.g. {"coder": {"tool": "codex", "model": "gpt-5-codex"}, "qa": {"tool": "cursor"}}. Tools: cursor, codex, gemini, antigravity, qwen, copilot, kimi, opencode. Leave out a role to keep it on Claude Code / your providers. |
| `cli_agents.default` | json | — | **CLI agents: every role on** — The agent tool every stage role uses unless routed elsewhere, e.g. {"tool": "codex", "model": "gpt-5-codex"} — for a project without Claude. Needs merge mode kit. |
| `cli_agents.disabled` | list | — | **CLI agents: tools turned off** — Tools listed here are never used: hidden from pickers and the chat; a role routed to one goes to your next choice (the default tool, then Claude). |
| `cli_agents.on_limit` | json | — | **CLI agents: when a tool hits its plan limit** — Tool → where its roles go meanwhile: "claude", another tool, or leave it out to wait (the ticket is parked with the reason). E.g. {"codex": "claude"}. A limit is remembered for 5 hours, or until a test of the tool passes. |
| `cli_agents.trusted` | list | — | **CLI agents: allowed to work in this project** — Tools you allowed to work in this project's folders without asking (Cursor asks first in read-only runs: the test, the chat, review lenses). The kit then passes its --trust flag. |
| `cli_agents.chosen` | str | — | **CLI agents: first-run pick** — The tool picked on the "Which AI do you use?" card (claude, codex, cursor…). Empty shows the card again. |
| `cli_agents.guard` | one of `warn` / `require` | `warn` | **Kit guard on Codex / Cursor** —  |
| `cli_agents.side_model` | str | `auto` | **CLI agents: AFK and the judge on** — auto (Claude when Claude Code is signed in, else the tool above) · claude · cli:<tool>[:<model>], e.g. cli:codex:gpt-5-mini. |

### Project docs

_The documents agents read, and drafts of a backlog made from them. Add them here or on the dashboard's setup card; `afk bootstrap --docs PATH` does the same in a terminal._

| path | type | default | what it does |
|---|---|---|---|
| `setup.model` | str | — | **Draft model** — The model for a draft from your docs (`claude --model`). Empty: Claude Code's default. |
| `setup.max_minutes` | int | `25` | **Stop a draft after (minutes)** — A draft that runs longer is stopped; nothing was added. |

### Automations

_Work the kit can do while nothing else runs — each opt-in, at the time you set (local time, cron), and only when no ticket is running. Each reads the code and writes a report to .brain/wiki/system/ with at most five proposed tickets; none changes code. Each is an ordinary run, so it costs what a small ticket costs._

| path | type | default | what it does |
|---|---|---|---|
| `automations.architecture_scan.enabled` | bool | `False` | **Architecture scan** — Where the design is drifting: oversized or tangled modules, broken layering, duplicated logic, the fastest-changing files. |
| `automations.architecture_scan.cron` | str | `30 2 * * 0` | **Architecture scan: when** — cron, local time — default Sundays 02:30. |
| `automations.dependency_audit.enabled` | bool | `False` | **Dependency audit** — Outdated, vulnerable, unused or duplicated dependencies. Installs and upgrades nothing. |
| `automations.dependency_audit.cron` | str | `30 2 * * 3` | **Dependency audit: when** — cron, local time — default Wednesdays 02:30. |
| `automations.dead_code.enabled` | bool | `False` | **Dead-code sweep** — Unused exports, files, flags and routes — each checked with a search before it's listed. |
| `automations.dead_code.cron` | str | `30 2 1 * *` | **Dead-code sweep: when** — cron, local time — default the 1st of each month 02:30. |
| `automations.idle_only` | bool | `True` | **Only when no ticket is running** — A due automation waits for an idle fleet, then runs. |

### Budget & context

_Hard stops on runaway spend and on context-window exhaustion. All off by default; turn on once you have a few runs to compare against._

| path | type | default | what it does |
|---|---|---|---|
| `plan.auto_pause` | bool | `True` | **Pause the queue near the plan limit** — Reads the plan's own 5 h / 7 d windows from the Claude Code login; pauses before the wall, resumes at the reset. |
| `plan.pause_pct` | int | `95` | **Pause at % of the worst window** — 95 leaves room for the run in flight to finish its stage. |
| `plan.session_margin_pct` | int | `8` | **5-hour window: room a ticket needs to start** — A ticket that isn't small waits when the 5-hour window is within this many points of the pause % — started at 94 % it was cut off by the limit mid-run. Small and docs tickets still start. After 5 runs the kit uses what this project's tickets really use (the 75th percentile, between 3 and 25) instead of this number. 0 = off. |
| `plan.alert_pct` | int | `60` | **Alert at %** — One toast / desktop alert per window when it crosses this; red (and a second alert) at 85. |
| `plan.schedule` | one of `warn` / `on` / `off` | `warn` | **Quota scheduler** — Auto-continue spends the plan in an order that keeps you working: past (100 − reserve) % of a weekly window nothing new starts, and past the full-tier % a tier: full ticket waits for the reset while lighter ones go first. warn: it starts the ticket anyway and says once what it would have held. on: it holds. |
| `plan.reserve_pct` | int | `20` | **Weekly share kept for you (%)** — 0 = no reserve. |
| `plan.full_tier_pct` | int | `80` | **Full-tier tickets wait past (%)** — Any window this project's models use. 0 = off. |
| `router.mode` | one of `shadow` / `auto` / `off` | `auto` | **Tier router** — shadow = suggest a tier next to the hand-set one and log it; auto = apply the suggestion to tickets with no `tier:` line; off = tiers as written only. |
| `router.effort` | bool | `True` | **Effort per role** — Pass the effort rows of .agentickit/models.json: manager on --effort, each stage on the Agent call. Review roles run one tier up (asymmetric review). |
| `router.context_guard` | int | `0` | **Subagent context guard (tokens)** — 0 = automatic: 80k on Anthropic (under Haiku's 100k price step), 60 % of the model's window on a gateway (at most 300k). A subagent whose prompt passes this logs a context.guard event (once per run). For the Haiku researcher it also counts as a re-ask, which moves research to Sonnet·medium once re-asks pass 20 %. |
| `pipeline.resume_session` | one of `auto` / `always` / `off` | `auto` | **A ticket that runs again continues the coder's session** — After your answer, a usage limit or a stop. auto: when that is cheaper than a new session — the session's cache is still warm, or its context is small (below). Otherwise a new session starts from the commits. The architect's design is kept either way, unless the ticket changed. off: every run starts over. |
| `pipeline.resume_max_context` | int | `60000` | **Continue a cold session up to this much context (tokens)** — A session whose cache has expired is re-read at the full price. Above this size a new session is cheaper. |
| `pipeline.resume_warm_minutes` | int | `50` | **A session's cache counts as warm for (minutes)** — Claude Code keeps a top-level session's prompt cache for an hour on a subscription (5 minutes when its writes are 5-minute ones — then 4 minutes is used whatever is set here). |
| `pipeline.loop_breaker` | one of `warn` / `on` / `off` | `warn` | **Loop breaker** — Between rework rounds: the same failure back after a fix, or rework costing more than the ratio below × what building the ticket cost. warn: a LOOP line in the ledger and the run log. on: the rounds stop and the ticket goes to the manager / you. |
| `pipeline.rework_budget_ratio` | float | `1.5` | **Rework budget (× build cost)** — 0 = no cost limit on rework; the same-failure check still runs. |
| `router.ui_full_min_items` | int | `5` | **UI tickets with this many acceptance items run on full** — A ticket on a UI module (web, ui, frontend, app…), of kind ui/frontend, or about a page/screen/form, with at least this many acceptance items, runs on the full tier even when it says standard. 0 = off. |
| `router.escalation` | bool | `True` | **Escalation ladder** — A ticket that handed off twice, or whose last run failed a check, comes back stronger: +1 effort, then +1 tier, then full/xhigh. Never lowers anything. |
| `claude.stage_cache_ttl` | one of `5m` / `1h` | `5m` | **Prompt-cache TTL for one-shot stages** — Reviewers, QA, architect, test-writer and delta checks finish in minutes, and a 1 h cache write costs 1.6× a 5 m one. The coder and the manager (resumed sessions) always keep 1 h. |
| `diagnosis.enabled` | bool | `True` | **Diagnose bad runs** — A failed, handed-off or blocked run — or one above the project's p90 cost — gets one tool-less model call that reads the run's events and writes .brain/diagnosis/<ticket>-<task>.md: stumbles, repeated work, plan adherence, cost. Its 'next run' fixes go into the ticket's brief. |
| `diagnosis.model` | str | `sonnet` | **Diagnosis model** — Sonnet reads long event logs well; haiku is cheaper. |
| `budget.enabled` | bool | `False` | **Cap agent runs per 5 hours** — Refuse new runs once the rolling 5-hour count reaches the limit below (matches Max-plan windows). |
| `budget.max_agent_runs_per_5h` | int | `60` | **Max runs per 5 hours** — Counted across all tasks started by this daemon. |
| `budget.run_ceiling.enabled` | bool | `True` | **Runaway-cost ceiling** — Warn, then kill a run whose cost outruns the typical run of its tier. |
| `budget.run_ceiling.warn_mult` | float | `1.5` | **Warn at × tier median** — A notice on the fleet card. |
| `budget.run_ceiling.hard_mult` | float | `3.5` | **Kill at × tier median** — The run is stopped and handed off. |
| `budget.run_ceiling.floor_usd` | float | `5.0` | **Ceiling floor ($)** — The ceiling is never lower than this, even for cheap tiers. |
| `cache.subagent_ttl` | one of `5m` / `1h` | `1h` | **Subagent prompt-cache TTL** — Sets CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL for every run. The run view's CACHE panel shows which TTL each agent actually wrote with, so you can see whether your Claude Code honours it. |
| `cache.warn_pct` | int | `80` | **Warn at % of cache TTL idle** — Fleet cards and the reactor mark an agent whose last turn is this close to its TTL. |
| `budget.native_backstop` | bool | `True` | **Native budget backstop (--max-budget-usd)** — With the ceiling on, Claude Code also gets --max-budget-usd at 1.15 × the hard ceiling, so a run stops even if the daemon's kill never fires. |
| `budget.run_ceiling.max_turns` | int | `0` | **Max turns per run (0 = off)** — Passed to Claude Code as --max-turns; a hard stop independent of cost. |
| `context.handoff_pct` | int | `0` | **Manager runs: hand off at % of context window (0 = off)** — Full-tier manager runs only: past this, the run is stopped and re-queued with a resume brief. Pipeline stages aren't stopped — Claude Code compacts them at the window set in Agents & models → Context window. |
| `context.window_tokens` | int | `0` | **Context window (tokens, 0 = auto)** — One number for every model (older setting). Settings → Agents & models → Context window sets it per model, and wins. |
| `context.compact_at` | int | `100000` | **Compact sessions at (tokens, 0 = off)** — A Claude session (manager, stage, subagent) compacts into a summary at this size unless you set a limit for its model under Context window. Every turn re-reads the whole context, so long sessions cost more per turn the longer they run. Claude Code accepts 100k–1M. |
| `context.auto_compact_window` | int | `0` | **Auto-compact window (tokens, 0 = default)** — Sets CLAUDE_CODE_AUTO_COMPACT_WINDOW: Claude Code compacts in place at this size (gentler than a handoff). |
| `lean.short_output` | bool | `True` | **Shorter test and build output** — A long test / build / lint / type-check result reaches the agent as its failures plus the last 25 lines; the full output is saved to a file it can open. Saves the most tokens of anything here. No model call. |
| `lean.short_min_chars` | int | `4000` | **…only when longer than (characters)** —  |
| `lean.repeat_reads` | enum | `block` | **Re-reading a file it already has** — count: only measured (the token tile shows it). block: the agent is told it already read that range and the file hasn't changed — it isn't read again. |
| `readiness.use_model` | bool | `True` | **Ask a small model when unsure whether a ticket can run without you** — Before auto-continue starts a ticket, rules look for what only you can give (a person's action, a secret, a folder outside the project, a time or quota). Unclear text goes to Haiku once (about $0.001). Not ready → parked with a NEEDS YOU card; put it back in to do and it runs. |
| `readiness.names` | list | — | **Names of people a step may wait for** — Besides 'you', 'the owner' and the repo's git user name. |
| `lean.cap_output_chars` | int | `8000` | **Longest command output an agent gets (characters, 0 = no cap)** — Longer output of any command reaches the agent as its first and last lines; the full output is saved to a file it can search. Everything an agent reads stays in its context and is re-read on every later turn. `git diff / show / log` are not cut. |
| `lean.repeat_images` | enum | `block` | **Re-reading an unchanged image** — block: an agent that already looked at a screenshot in this run is told to use what it noted — every copy of an image stays in its context. A changed image can always be read again. |

### Auto-continue

_Let the daemon start the next planned ticket on its own when the fleet is idle, inside your working hours. Lanes decide the order._

| path | type | default | what it does |
|---|---|---|---|
| `auto_continue.enabled` | bool | `False` | **Auto-continue** — Start the next lane ticket when nothing is running (also the top-bar toggle). |
| `auto_continue.hours.start` | str | `09:00` | **Active hours — start** — Local time, HH:MM. |
| `auto_continue.hours.end` | str | `21:00` | **Active hours — end** — No new tickets are started after this. |
| `auto_continue.lanes.main` | list | — | **Main lane (ticket ids, in order)** — One ticket at a time from this list. Every ticket needs a `module:` line in BACKLOG.md. |
| `auto_continue.lanes.small` | list | — | **Small lane (ticket ids, in order)** — Runs in parallel with the main lane — keep it to small, independent tickets. |
| `auto_continue.queue_new` | bool | `False` | **Queue new tickets automatically** — Off: a new ticket gets its lane (the `lane:` line) but waits until you put it in one — fill the lanes below or on the dashboard. On: tickets join their lane as they're created (new task, imports, docs → plan). Lane rule: light, or docs / chore that isn't full, with nothing unfinished to wait on → small; the rest → main. Covers + new task, imports, docs → plan and tickets you write into BACKLOG.md by hand. |
| `auto_continue.auto_fill` | bool | `False` | **Keep the lanes filled** — When no ticket in a lane is left to do, auto-continue takes the next ones from the backlog itself: highest priority first, only tickets whose deps are done, three at a time. Off: it stops and tells you the lanes are empty. |
| `auto_continue.auto_fill_daily` | int | `10` | **Keep the lanes filled: tickets a day at most** — After this many tickets were added in a day, auto-continue stops and asks you to fill the lanes. |
| `auto_continue.queue_agent` | bool | `False` | **…including tickets agents add** — Tickets a planner or a run's follow-up writes into BACKLOG.md. Off: they wait for you to fill the lanes, so auto-continue never runs work nobody reviewed. |
| `auto_continue.after_restart` | one of `ask` / `resume` | `ask` | **A run cut off by a restart** — ask: auto-continue stops and asks you (the old way). resume: the ticket goes back to to do and auto-continue goes on. Use `afk down --drain` to restart without cutting runs off at all. |
| `auto_continue.max_consecutive_failures` | int | `3` | **Stop after N parked/failed runs in a row** — A BLOCKED, escalated or not-merged run parks its ticket (board: blocked) and the fleet moves on; this many in a row stops auto-continue. A merge resets the streak. |
| `auto_continue.poll_seconds` | int | `60` | **Poll interval (seconds)** — How often the daemon checks whether it may start the next ticket. |
| `auto_continue.brief_rules` | str | `.brain/auto-brief.md` | **Brief rules file** — Markdown prepended to every auto-started ticket's prompt (your standing instructions). |

### Checks & security

_Commands that must be green before a kit merge, which paths count as security-sensitive, the weekly audit, and the stuck detector that re-queues a looping agent._

| path | type | default | what it does |
|---|---|---|---|
| `qa.screenshots` | bool | `True` | **QA screenshots on UI tickets** — Each acceptance item at 390 px and 1280 px wide, shown on the merge gate and the ticket panel. |
| `qa.video` | one of `gate` / `ui` / `always` / `off` | `gate` | **QA video** — gate: when the merge will wait for you (auto-merge off) or QA fails. ui: every UI ticket. Needs Playwright in the project. |
| `intake.comment_on_merge` | bool | `True` | **Comment on the GitHub issue when its ticket lands** — One comment (ticket, merge commit, cost); the issue stays open for you to close. |
| `checks.pre_merge` | json | — | **Pre-merge checks (kit mode)** — Commands that must pass before the daemon merges. Placeholders: {workdir} {worktree} {ticket} {epic} {branch} {log} {task_id}. |
| `checks.smoke.cmd` | str | — | **Smoke command (done-gate)** — Optional quick check the Stop hook runs before a run may call itself COMPLETE. |
| `checks.smoke.timeout_minutes` | float | `5` | **Smoke timeout (minutes)** — Must fit inside the Stop hook's 10-minute budget. |
| `checks.smoke.pass_regex` | str | — | **Smoke pass pattern** — Empty = exit code 0 is a pass. |
| `checks.auto_stages` | bool | `True` | **Kit runs skipped review / security before a kit merge** — When the ledger lacks a review or security PASS (a manager self-check does not count), the kit dispatches the reviewer / security-auditor on the branch diff and records the verdict; FAIL hands the ticket back. |
| `checks.auto_stage_timeout_minutes` | float | `30` | **Auto-stage timeout (minutes)** — Per stage run; no verdict inside the timeout leaves the gate for you. |
| `checks.max_parallel` | int | `2` | **Parallel checks** — How many pre-merge commands run at once. |
| `checks.rerun_red` | int | `0` | **Retry red checks** — Automatic reruns of a failed check before the merge is refused (flaky detection). A check with a rerun_cmd reruns only what failed first; a check that failed because of the machine is not rerun. |
| `checks.before` | list | — | **Run before every check** — Commands the kit runs (not an agent) before each set of pre-merge checks — e.g. clear a stale compiler helper (`taskkill /F /IM mspdbsrv.exe`). A failure is logged and never stops the checks. |
| `checks.env_patterns` | list | — | **Log lines that mean the machine failed** — Regexes, added to the built-in ones (locked files, a toolchain mismatch, no disk space, DNS / TLS errors…). A red check whose log matches one parks the ticket for you (NEEDS YOU: host fix needed) instead of sending a coder back. |
| `checks.reuse` | bool | `True` | **Reuse a green run at the same commit** — When the kit's own checks already passed at this exact commit, in this worktree, with these check commands and a clean tree, they are not run again (the run log says reused, from which run). Off = always run them. `afk checks --fresh` forgets the green runs once. |
| `checks.reuse_hours` | float | `24` | **Reuse a green run for (hours)** — An older green run is run again (a toolchain may have changed). |
| `checks.build_root` | str | `.agentickit/build` | **Build folders** — Write {build_dir} in a check command (cmake -B {build_dir} …) and the kit gives each check one folder per worktree and ticket under this path. QA is told the same folders and commands, so the checks after it find the build done instead of compiling again. |
| `checks.build_keep_hours` | float | `48` | **Delete build folders after (hours)** — Build folders of done tickets, and folders unused this long, are deleted when checks next run. |
| `checks.warm_builds` | bool | `False` | **Keep build folders between tickets** — Each worktree keeps one {build_dir} folder per check from ticket to ticket, so a ticket compiles only what changed. Needs worktree.mode: reused (a build folder belongs to its worktree's path). QA then starts from the kept build too. A machine failure empties that check's folder; every few tickets (below) they all start over. |
| `checks.warm_fresh_every` | int | `10` | **Fresh build every (tickets)** — Warm build folders are emptied before every this-many-th ticket in a worktree. |
| `checks.warm_keep_hours` | float | `168` | **Delete unused warm folders after (hours)** — A worktree's warm build folders unused this long are deleted. |
| `checks.after_merge.every` | int | `5` | **After-merge checks: run after this many merges** — Checks marked `when: after_merge` don't run before each ticket's merge (full-tier tickets still run them); they run with every other check on the integration branch after this many merges, or when the queue is idle (below). Red: auto-continue holds, the kit finds the merge that broke it and asks you on a NEEDS YOU card with a drafted bug ticket — nothing is reverted. |
| `checks.after_merge.idle_minutes` | float | `15` | **… or when the queue has been idle (minutes)** — With at least one merge the after-merge checks haven't seen. |
| `checks.after_merge.find_culprit` | bool | `True` | **Find the merge that broke it** — On a red after-merge run, run the failing checks on the merges since the last green run (halving each time) to name the merge that broke it. Each step is a check run. |
| `checks.machine_lock` | bool | `True` | **One build at a time on this PC** — Pre-merge checks of every project on this PC take turns; a run waits up to the time below, then reports BUILD LOCK BUSY (a machine failure, not a code one). |
| `checks.lock_wait_minutes` | float | `30` | **Wait for the build lock (minutes)** —  |
| `checks.lock_commands` | list | — | **Agent commands that wait for the build lock** — Agents' own build commands (e.g. `build.bat*`, `cmake --build*`) are refused with "wait and retry" while another build holds this PC's build lock. |
| `policy.never_touch` | list | — | **Policy: agents never edit** — Globs, one per line (e.g. .env*, migrations/, infra/**). The guard refuses Edit / Write there; the agent is told to leave it to you. |
| `policy.human_merge` | list | — | **Policy: always wait for my merge** — Globs whose changes never auto-merge, even with auto-merge on (e.g. src/payments/**, auth/). |
| `policy.day_usd` | float | `0.0` | **Policy: daily spend cap ($)** — No new ticket starts once today's spend reaches this. 0 = off. A running ticket finishes. |
| `policy.ticket_usd` | float | `0.0` | **Policy: per-ticket cap ($)** — A ticket whose runs have cost this much isn't started again until you look at it. 0 = off. |
| `security_globs` | list | — | **Security-sensitive paths (globs)** — A security pass is required only when a ticket touched one of these (or its text has risk words: auth, payment, migration…). Empty = the kit's built-in list of sensitive names and files (auth, token, secret, payment, upload, migrations, .env, Dockerfile, CI workflows…). |
| `security_code_scan` | bool | `True` | **The changed code can ask for a security review** — With a path list in force: the kit reads the diff (no model) for a new shell command, code run from data, SQL built from strings, raw HTML, a safety check turned off, secret or token handling, a recursive delete, a new dependency — any of them makes the security review required for that ticket. |
| `audit.every_merges` | int | `10` | **Security pass over everything merged, every N merges** — One read-only security session reads all that the last N kit merges changed — what the per-ticket reviews did not see. Findings become NEEDS YOU cards; nothing is changed or reverted. 0 = off. Not used when every ticket gets a security review. |
| `security_default_globs` | bool | `True` | **Use the built-in sensitive paths when none are listed** — Off = with no paths listed, every ticket gets a security pass (the behaviour before v0.80.69). |
| `audit.enabled` | bool | `False` | **Weekly security audit** — Adds the implicit `weekly-security-audit` schedule (delta over the security paths; full sweep on demand). |
| `audit.schedule` | str | `30 21 * * 0` | **Audit schedule (cron, local time)** — 5-field cron. |
| `audit.full_globs` | list | — | **Extra paths for a full audit** — Added to the security paths when you run a FULL audit. |
| `stuck.mode` | one of `handoff` / `warn` | `handoff` | **When an agent is stuck** — handoff: stop the run and re-queue with a note; warn: only show a notice. |
| `stuck.same_action_result` | int | `4` | **Same tool call + same result** — Identical call returning identical output this many times. 0 = off. |
| `stuck.same_action_error` | int | `3` | **Same tool call + same error** — 0 = off. |
| `stuck.monologue_turns` | int | `3` | **Consecutive turns without a tool call** — Thinking without acting. 0 = off. |
| `stuck.alternation` | int | `6` | **A↔B alternation length** — Flip-flopping between two actions. 0 = off. |
| `stuck.no_progress_minutes` | float | `45` | **No progress (minutes)** — No edit, commit or green build for this long. 0 = off. |
| `stuck.silent_minutes` | float | `30` | **Silent (minutes)** — No output at all — no text, no tool call — for this long: the session is treated as hung. 0 = off. |
| `stuck.streak_max` | int | `8` | **Max streak of one tool** — e.g. 8 Greps in a row. 0 = off. |
| `stuck.total_max` | json | `{'Grep': 15, 'Glob': 15, 'Read': 40}` | **Per-tool totals per run** — Tool name → max calls in one run. |
| `security.quarantine.mode` | one of `warn` / `block` / `off` | `warn` | **Web results that address the agent** — Every WebFetch / WebSearch result is checked for text written to an AI agent (ignore your instructions, run this, send that, hidden characters). warn: the agent is told, right under the result, that it is untrusted data. block: the result is withheld. Either way it is logged as a security event. |
| `checks.evidence` | one of `warn` / `block` / `off` | `warn` | **Proof the tests ran** — The merge gate shows whether the agent ran the tests after its last code change and whether they passed, from the run's own log. warn: an amber row, the merge is not held. block: no merge without that proof. |
| `proof.contract` | one of `on` / `off` | `on` | **Contract: acceptance tests first, red before the change** — The coder commits the tests for the acceptance items first (`contract:`); the kit runs your test checks at that commit and expects them to fail — tests that already pass don't prove the ticket. No model call: one extra test run on a throwaway copy. |
| `proof.mutation` | one of `on` / `off` | `on` | **Mutation check: do the tests catch a bug in the new code?** — The kit flips operators in the lines the ticket added (== / !=, < / >=, && / \|\|, true / false …) and runs your test checks; a flip the tests don't catch goes back to the coder once, then shows as an amber `proof` row at the merge gate. No model call; one test run per change. |
| `proof.mutants` | int | `6` | **Mutation check: changes tried per ticket** — Spread over the files and lines the ticket added. |
| `proof.minutes` | float | `10` | **Mutation check: time budget (minutes)** — Changes not tried in time are reported, not counted. |
| `proof.checks` | list | — | **Checks that are 'the tests'** — Names of pre-merge checks the contract and mutation runs use. Empty: the checks that look like tests (test, pytest, jest, ctest …), else all of them. |
| `proof.narrow` | one of `on` / `off` | `on` | **Proof runs only the changed packages' tests** — Go: `go test ./...` in the contract and mutation runs becomes `go test` on the packages the ticket touched — the same proof in a fraction of the time. Off: the whole suite every run. |
| `proof.rule_after` | int | `3` | **Review finding → check: tickets before the kit asks** — The reviewer tags each finding with the rule it breaks. When one rule shows up on this many tickets, the kit asks you (once) to turn it into a lint rule or a pre-merge check. Nothing is added for you. |
| `checks.merged_tests` | one of `warn` / `block` / `off` | `warn` | **Tests on the merged result** — Before a merge, the tests run on what the merge will produce (the branch merged into the latest integration commit), in a throwaway copy, and the raw output is linked from the merge card. Skipped when the branch already has the latest integration commit. warn: an amber row when red, the merge is not held. block: no merge until the merged result is green. |
| `checks.test_guard` | one of `warn` / `block` / `off` | `warn` | **Weakened tests** — The branch diff is checked for tests made easier instead of code fixed: deleted test files, removed tests, fewer assertions, new skip / xfail / .only markers, loosened tolerances (golden / snapshot changes are shown as info). A `test-integrity: <why>` line in the run ledger marks them justified. warn: an amber row at the merge gate. block: the merge waits for you. |
| `checks.rules` | one of `warn` / `block` / `off` | `warn` | **Project rules as checks** — "Never …" / "Don't …" lines in CLAUDE.md, AGENTS.md, CONTRIBUTING.md, SECURITY.md that name code in backticks (and any `afk-check: forbid `TEXT` in GLOB` line) are checked on the lines a branch adds. warn: an amber rules row at the merge gate. block: the merge waits for you. |
| `checks.suppressions` | one of `warn` / `block` / `off` | `warn` | **Suppression guard** — New lint or type suppressions (noqa, ts-ignore, eslint-disable, nolint…) and comments that excuse a quick fix (for now, temporary, hack, TODO) in a branch's added lines: warn = an amber row at the merge gate, block = the merge waits for you, off. No model. |
| `worktree.submodules` | one of `auto` / `off` | `auto` | **Submodules in new worktrees** — auto: when the repo has a .gitmodules, run git submodule update --init --recursive in each worktree (a failure is a warning on the run). |
| `worktree.submodules_timeout_s` | int | `300` | **Submodule checkout time limit (s)** —  |
| `worktree.provision.mode` | one of `suggest` / `on` / `off` | `suggest` | **Worktree setup** — A new worktree has the code but not your local setup (.env files, node_modules, a virtualenv). suggest: the run log says once what is missing. on: copy / link / run what you list below before the agent starts. |
| `worktree.provision.copy` | list | — | **Worktree setup: copy** — Git-ignored files to copy from your checkout (globs). Never anything under .agentickit/. |
| `worktree.provision.link` | list | — | **Worktree setup: link** — Folders to link instead of copying (symlink; a junction on Windows). |
| `worktree.provision.run` | list | — | **Worktree setup: run** — Commands run once in a new worktree, and again when its lockfile changes (10 min each). |
| `security.firewall` | one of `warn` / `block` / `off` | `warn` | **Command firewall** — Every agent shell command is read with ~, $HOME and %USERPROFILE% expanded: a delete of your home folder, a drive root, the repository root or anything outside the worktree, a move out of the worktree, or a script that does so is flagged. warn: the agent is told and a security event is logged. block: the command is denied. |
| `security.guard_unreachable` | one of `block` / `allow` | `block` | **When the guard can't be asked** — block: a guarded tool call (edits, reads, shell, web) that this daemon didn't answer — busy past the hook's timeout, restarting or stopped — is refused, and the agent tries again. allow: it runs unchecked (Claude Code's default). Needs Claude Code 2.1.295 or later; an older one can't block and the dashboard says so. |
| `security.deps` | one of `warn` / `block` / `off` | `warn` | **New dependencies** — Packages an agent adds (manifests or install commands) are looked up on npm / PyPI: a name that doesn't exist (invented by the model), one first published under 30 days ago, or one a letter off a popular package. warn: the agent is told and the merge gate shows an amber row. block: the merge waits for you. |
| `security.launch_watch` | one of `warn` / `off` | `warn` | **AI CLI launch alarm** — Every 30 s the daemon looks for an AI coding CLI (claude, codex, gemini …) started with its safety off by an install script — a known supply-chain attack. It raises a security alert; nothing is killed. The kit's own runs are never flagged. |
| `security.quarantine.summarise` | bool | `False` | **Rewrite pulled-in issues before agents read them** — Issue and ticket text from GitHub, Linear or Jira is rewritten into plain requirements by a model with no tools (no files, shell or web) before any agent sees it. Uses one small Haiku call per issue; off = the text is fenced as quoted data instead. |
| `security.sandbox.mode` | one of `off` / `on` / `strict` | `off` | **Sandbox agent shells** — Claude Code's own sandbox for every run's Bash: writes stay in the worktree (and .brain), credential files can't be read, the network only reaches the hosts below. strict: a run won't start without it. macOS and Linux (bubblewrap + socat); on Windows it needs WSL2 — native Windows runs commands unsandboxed. |
| `security.sandbox.domains` | list | `['github.com', '*.githubusercontent.com', 'registry.npmjs.org', '*.npmjs.org', 'pypi.org', 'files.pythonhosted.org', 'crates.io', 'static.crates.io', 'proxy.golang.org', 'rubygems.org', 'repo.maven.apache.org', 'api.nuget.org', 'localhost', '127.0.0.1']` | **Hosts a sandboxed shell may reach** — Comma-separated; *.example.com covers subdomains. Package registries and GitHub by default. |

### Skills & MCP

_What the agents load and what they actually use. Every listed skill costs tokens on every turn: the verdicts show which ones earn it, and name-only / off cut the rest without deleting anything. Add skills (folder, git, zip) and MCP servers (JSON) — each is scanned and can be reviewed by Haiku before it installs; high risk stays out until you approve it. Vendored skills keep their licences and are pinned._

| path | type | default | what it does |
|---|---|---|---|
| `brain.pack` | one of `off` / `on` | `off` | **Brain: context pack for architect and coder** — A ranked block of rules, notes and a code map (≈2k tokens) before the stage starts. Run `afk brain eval` first: it says whether packs beat browsing on this project. |
| `brain.pack_tokens` | int | `2000` | **Brain: pack size (tokens)** — Smaller when the ranking isn't confident (≤ 1k). Hard ceiling 8k. |
| `brain.tools` | bool | `True` | **Brain: search tools for the agents** — brain_search, brain_related, brain_note, brain_pack — read-only, alongside Read and Grep, for manager, planner, architect, coder, test-writer and researcher. |
| `librarian.dream` | bool | `False` | **Brain: dream (consolidation on a branch)** — Every few days, while idle, the librarian proposes merging near-duplicate learnings and archiving dormant notes on a brain/dream-<date> branch — never on your branch. It shows up in the review queue with the diff command. |
| `librarian.dream_every_days` | int | `7` | **Brain: dream every (days)** — At most one dream branch waits for review at a time. |
| `brain.hub.share` | bool | `False` | **Brain: share with other projects on this PC** — This project joins the PC-wide hub: its notes and past tickets can be found by other projects that share, and it can find theirs (brain_elsewhere tool, one trust tier lower). Off: neither. |
| `brain.hub.ask_threshold` | float | `1.6` | **Brain: ask before reusing (match strength)** — A match from another project at least this strong pauses the ticket with a question: reuse it / adapt it / do it differently. 0 = never ask. 1.6 ≈ the top 3 % of matches between projects (about half of those are worth reusing). |
| `brain.hub.code` | bool | `False` | **Brain: let other projects read this project's code** — Only with sharing on. Off: other projects see .brain/ notes and ledgers only. |
| `skills.auto_install` | bool | `True` | **Install skills that fit this project** — On init and `afk agents sync`: the kit's own skills plus vendored ones matching the detected stack (web, react, react-native, flutter, dart, mcp, perf). Your edits are never overwritten. |
| `skills.update_check` | one of `off` / `daily` / `weekly` | `weekly` | **Check upstream for skill updates** — Read-only GitHub requests for the vendored skills (Superpowers, Anthropic, Vercel, Flutter). New versions show here with a diff; nothing changes until you apply one. |
| `skills.per_stage` | bool | `True` | **Each stage loads only the skills its role needs** — A stage session lists the rest by name only (it can still load one by name): the coder keeps build/test/debug skills and the stack's vendored ones, reviewers keep review skills, the architect keeps planning skills — plus any skill the ticket's text matches. Your own name-only / off settings always apply. |
| `skills.extra` | list | — | **Always install these skills** — Names from the catalog, comma-separated — e.g. a stack the detector missed. |
| `skills.exclude` | list | — | **Never install these skills** — Names from the catalog, comma-separated. |
| `skill_audit.schedule` | one of `off` / `daily` / `weekly` | `off` | **Audit skills and learnings** — A model reads every installed skill and every learning agents read, and reports which are deprecated, redundant, wrong for this project or the same lesson twice. You accept or reject each finding; nothing changes on its own. Off: only when you click "audit now". |
| `skill_audit.model` | str | `sonnet` | **Audit skills and learnings: model** — One read-only turn per audit (a few cents). Projects without Claude use their side tool. |

### Notifications

_How the kit tells you something needs you. Desktop pop-ups come from the daemon itself, so they work with every dashboard tab closed; browser alerts come from an open dashboard. When both are on and the dashboard is on this machine, the tab only plays a sound, so nothing arrives twice._

| path | type | default | what it does |
|---|---|---|---|
| `digest.time` | str | `08:30` | **Morning digest at** — Once a day (local time) the daemon writes .brain/wiki/system/digest-<date>.md: what merged, failed or was parked, what waits for you, branches that will conflict, security notes, the kit's own calls, the outcome numbers. No model. Empty = off. |
| `digest.notify` | bool | `False` | **Digest: desktop notification** — One notification with the headline when the digest is written. |
| `notify.desktop` | bool | `True` | **Desktop pop-ups** — The daemon raises an OS notification (Windows toast, macOS, Linux notify-send) for the events below, even with no dashboard open. Clicking a Windows toast opens the dashboard. |
| `notify.browser` | bool | `True` | **Browser alerts** — An open dashboard shows a browser notification and plays a cue for the events below. Allow notifications for the page once (the alerts button in the header). |
| `notify.events` | list | `['question', 'gate', 'stuck', 'failed', 'alert', 'budget', 'merged']` | **Tell me when** — Comma-separated: question (a run asks you something), gate (a merge waits for approval), stuck, failed, alert (fail-safe / kill switch), budget (plan window or run budget), merged. |
| `notify.dedupe_s` | int | `60` | **Same alert at most every (s)** — One pop-up per event and ticket within this window. 0 = every time. |
| `stall.enabled` | bool | `True` | **Say why nothing is running** — When no run is live although tickets are left, the dashboard shows one line with the reason and the next step, and one alert goes out (not one per event). |
| `stall.after_minutes` | int | `10` | **…after this many idle minutes** — How long nothing has to run before it counts as stopped. |
| `stall.remind_hours` | int | `3` | **…and remind every N hours** — 0 = one alert only. |

### Advanced

_Rarely changed: fast post-edit checks, metrics baselines, webhooks, worktree mode, retention._

| path | type | default | what it does |
|---|---|---|---|
| `brain.obsidian` | bool | `True` | **Make .brain/ an Obsidian vault** — init and agents sync write .brain/.obsidian (graph, backlinks, properties; run folders excluded) and HOME.md. Never overwrites. |
| `claude.strict_mcp` | bool | `True` | **Only the project's MCP servers in runs** — Starts every Claude run with --strict-mcp-config (+ the project's .mcp.json). Without it, every MCP server from your user settings and synced plugins loads into every run — measured at 69k cold cache-write tokens per run. |
| `claude.user_settings` | bool | `False` | **Load user-level Claude settings in runs** — Off: kit runs start with --setting-sources project,local — your synced plugins, user skills, user CLAUDE.md and user settings stay out (measured 10.7k fewer tokens at every session start). |
| `claude.static_prompt` | bool | `True` | **Shared system prompt across sessions** — Starts runs with --exclude-dynamic-system-prompt-sections: cwd, env and git status move into the first message, so every stage session shares one cached system prompt. |
| `claude.permission_mode` | one of `auto` / `default` / `acceptEdits` / `inherit` | `auto` | **Permission mode for kit sessions** — auto = `default` on a gateway project or when your settings pick `auto`: the kit's own permission hook decides, not Claude Code's auto-mode classifier (it runs on the routed model and denies when it errors). inherit = pass nothing. |
| `librarian.enabled` | bool | `True` | **Sleep-time librarian** — While nothing runs: regenerates .brain/wiki/system/decisions.md and recent-runs.md, and digests the run ledgers of OPEN tickets (≤ 30 kept) with the local Ollama model, or Haiku per the summaries fallback. |
| `librarian.every_s` | int | `600` | **Librarian pass interval (seconds)** — How often it looks for work while idle. |
| `summaries.enabled` | bool | `True` | **Local one-line run summaries** — A present-tense line per live run ("renaming legacy namespaces, tests next") from the Ollama model on this machine. $0; off = fleet cards show the raw tool detail. |
| `summaries.model` | str | — | **Summary model (blank = smallest chat model installed)** — An Ollama model name, e.g. llama3.2:3b. |
| `summaries.interval_s` | int | `120` | **Summary refresh (seconds)** — Also refreshed on every stage change. |
| `summaries.fallback` | one of `haiku` / `off` | `haiku` | **Without Ollama: write summaries and digests with** — haiku = one tool-less Claude Haiku call (low effort, no MCP, outside the project so no hooks fire) — about $0.001 a line. off = nothing without Ollama. |
| `summaries.haiku_interval_s` | int | `300` | **Haiku summary refresh (seconds)** — Per live run, only when the fallback is used. |
| `post_edit` | json | — | **Post-edit fast checks** — Glob → command run by the PostToolUse hook right after a matching file is edited ({file} = the path). |
| `report.baselines` | json | — | **Metric baselines** — Ticket → {cost_usd, minutes} to compare against on the metrics page. |
| `report.build_regex` | str | `(cmake|ctest|ninja|make|msbuild|clang|gcc|g\+\+|pytest|npm|pnpm|yarn|cargo|go test|dotnet|gradle|xcodebuild)` | **Build/test command pattern** — Which Bash commands count as builds/tests in reports and the stuck clock. |
| `webhook.on_task_completed` | str | — | **Webhook on task end** — http(s) URL (POSTed a JSON summary) or a local command ($AGENTICKIT_EVENT). Empty = off. |
| `webhook.on_alert` | str | — | **Webhook on alerts** — Stuck runs, fail-safe switches and the kill switch. Same format as above; empty = the task-end webhook. |
| `worktree.cleanup_after_merge` | bool | `True` | **Remove a ticket's worktree after it lands** — Never one with uncommitted or untracked files; the branch is deleted only when git agrees it's merged. |
| `worktree.mode` | one of `fresh` / `reused` | `fresh` | **Worktrees: fresh or reused** — fresh: a new worktree per ticket, removed after it lands. reused: a few kept worktrees (pool size below); each ticket gets a free one, reset first — what .gitignore lists (Unity's Library, node_modules, build caches) stays, so nothing is rebuilt from scratch, and a session's fixed start is read from Claude Code's prompt cache, which is kept per folder. |
| `worktree.pool_size` | int | `2` | **Worktrees: how many reused** — Also the most tickets that can run at once in reused mode. |
| `worktree.lend_parked` | bool | `True` | **Worktrees: a parked ticket lends its folder** — Reused mode. A ticket that waits on you (a merge card, a question, a block) with all its work committed on its branch lets another ticket use its folder when none is free. It takes any free folder when it continues (Unity re-imports what changed). Off: its folder stays its own until it lands. |
| `project_setup.done` | bool | `False` | **Project setup answered** — Off shows the first-run setup pop-up again (it also opens from Settings → Project docs). |
| `worktree.mode_chosen` | bool | `False` | **Worktrees: asked** — Set once you answered the worktree question; off shows it again. |
| `unity.cache_server` | str | — | **Unity Accelerator** — host:port of your Unity Accelerator (e.g. 127.0.0.1:10080; empty = off). Editors the kit opens and every agent batchmode run use it, so imports come from the cache. |
| `unity.editor` | str | — | **Unity editor** — Path to Unity's executable. Empty: the Unity Hub install folder for the project's version (ProjectSettings/ProjectVersion.txt). |
| `worktree.per_ticket` | bool | `True` | **One worktree per ticket** — Instead of one per module. Allows several tickets of the same module to run at once. |
| `retention.max_events` | int | `20000` | **Keep at most N events** — Pruned at daemon start. |
| `retention.max_tasks` | int | `500` | **Keep at most N tasks** — Pruned at daemon start. |
| `assistant.model` | one of `haiku` / `sonnet` | `haiku` | **Kit assistant: model** — The chat's kit assistant and `afk chat`. Haiku is cheap and enough for tickets, status and settings. |
| `assistant.daily_usd` | float | `1.0` | **Kit assistant: daily cap ($, 0 = none)** — Once today's assistant answers cost this much, it stops until tomorrow. Its changes are free; starting a ticket costs what a run costs. |
| `kit_update.check` | one of `daily` / `off` | `daily` | **Kit update: check for a new version** — Once a day the dashboard looks at the source for a newer kit; a badge shows it with the changelog. Nothing installs until you press update. |
| `kit_update.source` | str | `https://github.com/MajTechs/afkLite.git` | **Kit update: source** — The git repository new versions come from (your gh login is used for a private one). |
| `brain.learnings_gate` | one of `verify` / `off` | `verify` | **Check learnings before filing** — verify: an agent's LEARNING line waits as a proposal until another ticket proposes the same lesson or you verify it on the brain monitor. off: filed at once. |
| `brain.learnings` | bool | `True` | **File agents' LEARNING lines** — To .brain/shared/learnings/<project>.md when a shared brain is linked, else .brain/wiki/learnings.md. |

### Legacy: kit pipeline

_Only for Agents & models → Who builds: kit (the staged pipeline: architect → coder → reviews → QA) and the older lean flow (used when the core_v2 feature is off). standard and strong don't read these._

| path | type | default | what it does |
|---|---|---|---|
| `pipeline.review_heavy` | one of `auto` / `off` | `auto` | **Code review on the heavy model where a miss costs most** — auto: a large diff (lines / files below), a ticket whose security review is required, or a second rework round moves the code review from the routed model to the heavy one. off: always the routed model. |
| `pipeline.review_heavy_lines` | int | `1500` | **Large diff: changed lines** — At or above this the code review runs on the heavy model. |
| `pipeline.review_heavy_files` | int | `25` | **Large diff: changed files** — At or above this the code review runs on the heavy model. |
| `core.preset` | one of `lite` / `lean` / `full` | `lite` | **Core mode set by hand: preset** — Only when pipeline.mode is `core` in config.yaml (the benchmark does this); standard = lite, strong = lean. full also compiles the ticket into a spec and frozen tests first; the switches below apply to full. |
| `core.advisor` | one of `on` / `off` | `on` | **Core mode: strong model as the builder's advisor** — Claude Code's --advisor: the builder asks the strong model before choosing an approach, after the same failure twice and before finishing. Claude Code only; other tools build without it. |
| `core.spec` | one of `on` / `off` | `on` | **Core mode: compile the ticket first** — Standard and full tickets: the strong model writes numbered spec items and acceptance tests, the kit checks the tests fail before the change and freezes them. Light tickets skip this. |
| `core.spec_check` | one of `on` / `off` | `on` | **Core mode: spec check** — After the kit's checks pass, one strong-model call checks the change item by item. A miss goes back to the builder once; still open → an amber `spec` row at the merge gate. |
| `pipeline.lean_model` | str | `sonnet` | **Lean: coder model** — The model that builds every ticket in lean mode. |
| `pipeline.lean_escalate` | str | `opus` | **Lean: escalation model** — When the checks stay red (or the coder can't build it), one session on this model continues from the branch. none = no escalation. |
| `pipeline.lean_review` | bool | `True` | **Lean: one review session** — After the checks are green, one session reads the diff against the ticket (correctness gaps, not style) with a short security checklist — the whole security review when one is required. Findings go back to the coder's own session once, then a short check of the fix. |
| `pipeline.lean_review_model` | str | `sonnet` | **Lean: review model** — The model of lean's one review session. |
| `pipeline.lean_effort` | one of `` / `low` / `medium` / `high` | `medium` | **Lean: thinking effort** — The effort of lean's coder and review sessions. medium (the default since v0.80.76) — on the benchmark high spent about 3× the model time per turn for the same verdicts. Empty = the router's effort for the tier. |
| `pipeline.lean_waits` | int | `20` | **Lean: minutes the kit waits on a long job** — A coder that starts a long job ends its turn with `FINAL: WAITING <file> UNTIL <regex>`; the kit watches the file without tokens and resumes the session. This caps the waiting per ticket. |
| `pipeline.lean_fix_rounds` | int | `1` | **Lean: fix rounds per model** — Times the same session gets the red checks back before escalating. |
| `pipeline.manager_tiers` | list | — | **Tiers the manager always runs** — Comma-separated: light, standard, full. Empty (the default) = every tier through the kit pipeline; the manager steps in only when a stage can't be read, the coder is blocked or the rework rounds run out. On two projects the manager was 8–14 % of the spend. |
| `pipeline.gap_tests` | one of `coder` / `test-writer` / `off` | `coder` | **Tests QA says are missing** — coder: the coder's own session writes them (no second review of a test-only change). test-writer: a separate stage and a review of its tests. off: kept as notes in the ledger. |
| `pipeline.language_lens_sessions` | bool | `False` | **A review session per language** — Off: the language checks ride in the code review. On: one more review session per language the change touches. |
| `pipeline.max_rework` | int | `2` | **Rework rounds before the manager takes over** —  |
| `pipeline.review_mode` | one of `lenses` / `separate` | `lenses` | **How reviews run** — lenses = code, security and UX each get their own session, all on the reviewer definition (models: see Lens models), with the same brief + review pack first — written to the prompt cache once, read by the others. separate = each reviewer runs its own agent definition and model (v0.27). |
| `pipeline.lens_models` | one of `routed` / `reviewer` | `routed` | **Lens models** — routed = each review lens runs on its own routed model (UX and security per the routing table, language lenses on the model below); the code reviewer keeps its own. reviewer = every lens on the code reviewer's model (v0.28, costs more). |
| `pipeline.lang_lens_model` | str | `sonnet` | **Language lens model** — Model for the per-language review lenses (checklist work). |
| `pipeline.lean_kinds` | list | `['docs', 'chore']` | **Ticket kinds that run lean** — A ticket of these kinds (its `kind:` line) with no risk signal runs as one coder session; the kit's checks decide (and its security review when one is required). Risk signals: risky words, paths under the security globs, tier: full, an earlier handoff or failed check. |
| `pipeline.small_items` | int | `3` | **Small ticket: at most this many acceptance items** — A ticket with this many acceptance items or fewer (and short text, no risk signal) gets no architect and one review session that also covers security and the language checks. 0 = off. |
| `pipeline.small_review_model` | str | `sonnet` | **Small ticket: review model** — The one review session of a small ticket runs on this model. |
| `pipeline.language_lenses` | int | `2` | **Language review lenses** — One extra review lens per language the ticket's diff touches (most changed first), with that language's checklist; the coder's brief gets the repo's main languages' rules. Untouched languages are never loaded. 0 = off. |
| `pipeline.runtimes` | json | — | **Review lenses on other agent CLIs** — Role → runtime, e.g. {"security-auditor": "codex", "lang-*": "gemini"}. Only review lenses (reviewer, ux-reviewer, security-auditor, lang-*) can move; they are read-only. Runtimes: codex, gemini, opencode (installed and logged in); anything else needs runtimes.<name>.cmd. |
| `pipeline.warm_cache` | bool | `True` | **Warm the cache before parallel reviews** — Starts one review session, waits for its first turn (≤ 2 min), then starts the others — sessions started in the same second all miss the cache. |
| `pipeline.checks_first` | bool | `True` | **Kit checks before reviewers** — Runs the pre-merge checks (zero tokens) after every build and fix; red goes straight back to the coder without paying any reviewer. |

