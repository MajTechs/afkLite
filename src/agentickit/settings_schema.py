"""Dashboard settings schema (v0.12).

One declarative list drives the Settings panel: every editable option with its config path,
type, default, label, one-line hint, longer help and an example. `GET /api/settings` returns
the schema + current values; `PUT /api/settings` writes by path (comment-preserving).
CONFIG.md is the long-form reference; keep the two in step when adding an option.

kinds: bool | int | float | str | select | list (comma-separated strings) | json (free JSON,
validated against `shape`) | secret (written to .agentickit/secrets.env only, never returned).
"""
from __future__ import annotations

from .config_file import DEFAULTS
from . import edition as _ED   # v0.84.1 the share build: its own update source, no legacy pipeline

TABS = [
    ("features", "Features", "Every non-core feature is a plugin with a switch. Off means its pages, panels, routes and background "
                 "work are gone and its settings are hidden; nothing else changes. A switch takes effect at the next daemon start. "
                 "Tiers (core · pro · team) are what a stripped public build keeps."),
    ("merge", "Merge & gates", "How finished work lands: which branch it merges into, who may merge, "
              "what the done-gate checks before a run may call itself COMPLETE, and how many handoffs "
              "a slice gets before you are asked."),
    ("models", "Agents & models", "Who builds your tickets, with which models and how much thinking effort, and where "
               "requests go: Claude Code's own login, Bedrock / Vertex, or a gateway in front of your own models. "
               "Claude Code still runs the agents, so a non-Claude model must handle tool calls and streaming — "
               "'test endpoint' checks that before you route work to it."),
    ("providers", "Providers", "Run a role somewhere other than your Claude plan: a local model (Ollama, LM Studio — nothing "
                  "leaves this PC), OpenRouter, DeepSeek, or OpenAI / Gemini through LiteLLM. You choose per role; nothing "
                  "switches on its own except the 'on limit' roles you set, which take over while your plan is at its limit and "
                  "switch back at the reset (with a notification). Mixed roles run in the kit pipeline (one session per stage). "
                  "Other models are weaker at Claude Code's tool loop — expect more retries; the outcome record shows it per model."),
    ("sources", "Ticket sources", "Where tickets can come from besides this dashboard: Jira (Cloud or your own server) and Notion "
                "(one database). You pick items in + new task → Jira / Notion, see each one before it lands, and its text reaches "
                "agents fenced as untrusted data. The kit writes back only the status (in progress when a run starts, done when it "
                "merges) and one comment with the merge — never anything else. Tokens are kept in .agentickit/secrets.env."),
    ("automations", "Automations", "Work the kit can do while nothing else runs — each opt-in, at the time you set (local time, cron), "
                    "and only when no ticket is running. Each reads the code and writes a report to .brain/wiki/system/ with at most "
                    "five proposed tickets; none changes code. Each is an ordinary run, so it costs what a small ticket costs."),
    ("budget", "Budget & context", "Hard stops on runaway spend and on context-window exhaustion. "
               "All off by default; turn on once you have a few runs to compare against."),
    ("autocont", "Auto-continue", "Let the daemon start the next planned ticket on its own when the fleet is idle, "
                 "inside your working hours. Lanes decide the order."),
    ("checks", "Checks & security", "Commands that must be green before a kit merge, which paths count as "
               "security-sensitive, the weekly audit, and the stuck detector that re-queues a looping agent."),
    ("skills", "Brain & MCP", "How the agents reach the project brain — context packs, search tools, sharing between "
               "projects — and the MCP servers each stage gets."),
    ("notify", "Notifications", "How the kit tells you something needs you. Desktop pop-ups come from the daemon itself, "
               "so they work with every dashboard tab closed; browser alerts come from an open dashboard. "
               "When both are on and the dashboard is on this machine, the tab only plays a sound, so nothing arrives twice."),
    ("advanced", "Advanced", "Rarely changed: fast post-edit checks, metrics baselines, "
                 "webhooks, worktree mode, retention."),
    ("legacy", "Legacy: kit pipeline", "Only for Agents & models → Who builds: kit (the staged pipeline: architect → coder → "
               "reviews → QA) and the older lean flow (used when the core_v2 feature is off). standard and strong don't "
               "read these."),
]

_RC = DEFAULTS["budget"]["run_ceiling"]
_ST = DEFAULTS["stuck"]

_WHO_BUILDS = ("standard (default): one Sonnet session builds the ticket with the strong model as its advisor; the kit's checks decide and send failures back once; a security check runs when one is required. strong: the strong model builds alone from a short brief at high effort, then the same checks — it costs more, and on the December benchmark's large tickets it didn't score higher than standard.")
_WHO_BUILDS_HELP = ('December 2026 benchmark (a large private Go project, fresh projects): standard scored above plain Opus at about 60 % of its cost but took more than twice as long; strong scored below standard on the large project. Models: Builder models below.')

FIELDS: list[dict] = [
    # ---------------- merge & gates ----------------
    dict(path="git.merge_mode", tab="merge", kind="select", choices=["agent", "kit"], default="kit",
         label="Merge mode",
         hint="kit (the default since v0.80.72): the kit runs each stage as its own session, runs the pre-merge checks and merges itself. agent: one manager session runs the ticket and its git-agent merges; a hook gate asks you.",
         help="`agent` is the original flow — the manager's git-agent merges into the integration branch and the "
              "merge-gate hook opens a card on the dashboard (you approve, or auto-merge does when every check passes). "
              "`kit` moves the merge into the daemon: after a COMPLETE result it runs the Checks tab's pre-merge "
              "commands, then fast-forwards/merges the ticket branch itself and records who merged (source=kit). "
              "Use kit when you have real build/test commands to gate on.",
         example="kit"),
    dict(path="git.integration_branch", tab="merge", kind="str", default="",
         label="Integration branch",
         hint="The ONLY branch ticket work merges into. Empty = no git policy.",
         help="Agents work on `afk/<TICKET>` branches in worktrees; finished work merges here. The hook also "
              "blocks checkout/switch/stash/reset in the main checkout when this is set (see guard below).",
         example="afk-dev"),
    dict(path="git.protected_branches", tab="merge", kind="list", default=[],
         label="Protected branches",
         hint="Branches agents may never merge or pull into.",
         help="Typically your release branches. Any agent git command that targets one is rejected by the PreToolUse hook.",
         example="main, master, release/*"),
    dict(path="git.auto_merge", tab="merge", kind="bool", default=False,
         label="Auto-merge when every check passes",
         hint="Approve a merge card automatically when review, security, smoke and conflicts are all green.",
         help="Same as the top-bar toggle. With it off every merge waits for your click (or the veto window below in kit mode)."),
    dict(path="git.manual_pass_seconds", tab="merge", kind="int", default=600, min=30,
         label="Merge-gate veto window (seconds)",
         hint="How long a gate card waits for you before the hook times out.",
         help="Equals Claude Code's hook timeout. The merge-gate hook blocks the agent's `git merge` for this long "
              "while the card is open; if you do nothing the merge is refused and the agent is told to wait.",
         example="600"),
    dict(path="git.allowed_dirty", tab="merge", kind="list", default=[],
         label="Paths allowed dirty on merge",
         hint="Tracked files that may have uncommitted changes in the target checkout (fnmatch or basename).",
         help="The clean-tree check refuses a COMPLETE / merge when tracked files are modified. List generated files "
              "or local-only edits here. Kit-owned files (.claude/agents, hooks, settings.json) are always ignored.",
         example="package-lock.json, docs/generated/*"),
    dict(path="git.allow_push", tab="merge", kind="bool", default=True,
         label="Agents may git push",
         hint="Off = every `git push` from an agent is rejected outright.",
         help="Keep on if your flow pushes ticket branches to a remote; turn off for a purely local pipeline."),
    dict(path="git.guard_main_checkout", tab="merge", kind="bool", default=True,
         label="Guard the main checkout",
         hint="Block checkout/switch/stash/reset/clean in the main checkout while an integration branch is set.",
         help="Your main checkout may carry uncommitted work; agents only ever touch it through merges."),
    dict(path="git.design_docs_glob", tab="merge", kind="str", default="",
         label="Design-doc glob",
         hint="Shown on the merge card when the ticket has a design document.",
         example="docs/architecture/{ticket}-*.md"),
    dict(path="slices.plan_epics", tab="merge", kind="bool", default=True,
         label="Plan each epic once",
         hint="Before an epic's first slice runs, the planner (Opus·high) writes every missing slice task file — acceptance checks, files, pitfalls — so the slices run on cheaper models without re-deriving the design.",
         help="One planner run per epic (marker in .agentickit/epic_plans/). Slices that already have a task file are left alone."),
    dict(path="brain.obsidian", tab="advanced", kind="bool", default=True,
         label="Make .brain/ an Obsidian vault",
         hint="init and agents sync write .brain/.obsidian (graph, backlinks, properties; run folders excluded) and HOME.md. Never overwrites."),
    dict(path="qa.screenshots", tab="checks", kind="bool", default=True, label="QA screenshots on UI tickets",
         hint="Each acceptance item at 390 px and 1280 px wide, shown on the merge gate and the ticket panel."),
    dict(path="qa.video", tab="checks", kind="select", choices=["gate", "ui", "always", "off"], default="gate", label="QA video",
         hint="gate: when the merge will wait for you (auto-merge off) or QA fails. ui: every UI ticket. Needs Playwright in the project."),
    dict(path="brain.pack", tab="skills", kind="select", choices=["off", "on"], default="off", label="Brain: context pack for architect and coder",
         hint="A ranked block of rules, notes and a code map (≈2k tokens) before the stage starts. Run `afk brain eval` first: it says whether packs beat browsing on this project."),
    dict(path="brain.pack_tokens", tab="skills", kind="int", default=2000, min=500, max=8000, label="Brain: pack size (tokens)",
         hint="Smaller when the ranking isn't confident (≤ 1k). Hard ceiling 8k."),
    dict(path="brain.tools", tab="skills", kind="bool", default=True, label="Brain: search tools for the agents",
         hint="brain_search, brain_related, brain_note, brain_pack — read-only, alongside Read and Grep, for manager, planner, architect, coder, test-writer and researcher."),
    dict(path="digest.time", tab="notify", kind="str", default="08:30",
         label="Morning digest at",
         hint="Once a day (local time) the daemon writes .brain/wiki/system/digest-<date>.md: what merged, failed or was parked, what waits for you, branches that will conflict, security notes, the kit's own calls, the outcome numbers. No model. Empty = off.", example="08:30"),
    dict(path="digest.notify", tab="notify", kind="bool", default=False,
         label="Digest: desktop notification", hint="One notification with the headline when the digest is written."),
    dict(path="brain.hub.share", tab="skills", kind="bool", default=False, label="Brain: share with other projects on this PC",
         hint="This project joins the PC-wide hub: its notes and past tickets can be found by other projects that share, and it can find theirs (brain_elsewhere tool, one trust tier lower). Off: neither."),
    dict(path="brain.hub.ask_threshold", tab="skills", kind="float", default=1.6, min=0, label="Brain: ask before reusing (match strength)",
         hint="A match from another project at least this strong pauses the ticket with a question: reuse it / adapt it / do it differently. 0 = never ask. 1.6 ≈ the top 3 % of matches between projects (about half of those are worth reusing)."),
    dict(path="brain.hub.code", tab="skills", kind="bool", default=False, label="Brain: let other projects read this project's code",
         hint="Only with sharing on. Off: other projects see .brain/ notes and ledgers only."),
    dict(path="pr.enabled", tab="merge", kind="bool", default=False,
         label="Land through a GitHub PR (CI watcher)",
         hint="Needs merge mode 'kit' and the gh CLI. Push, open a PR, merge when CI is green; CI failures go back to the ticket. "
              "Per ticket: 'merge: pr' or 'merge: quick' overrides."),
    dict(path="pr.base", tab="merge", kind="str", default="", label="PR base branch",
         hint="Empty = the integration branch.", example="main"),
    dict(path="pr.poll_seconds", tab="merge", kind="int", default=45, min=15, label="PR poll interval (s)",
         hint="How often open PRs are checked."),
    dict(path="pr.merge_method", tab="merge", kind="select", choices=["merge", "squash", "rebase"], default="merge",
         label="PR merge method", hint="'merge' keeps the local worktree branch deletable after landing."),
    dict(path="pr.fail_cap", tab="merge", kind="int", default=3, min=1, label="Same PR failure cap",
         hint="The same CI failure this many times -> NEEDS YOU and the watcher stops."),
    dict(path="pr.require_review", tab="merge", kind="bool", default=False, label="Wait for an approving review",
         hint="Off = merge on green CI alone (branch protection still applies on GitHub)."),
    dict(path="slices.handoff_cap", tab="merge", kind="int", default=2, min=0,
         label="Handoffs per slice before escalation",
         hint="A run ending in HANDOFF re-queues the slice; after this many the slice is blocked and you are asked.",
         help="Each handoff carries the agent's NEXT note into the next run's brief. Raise it for long slices; "
              "reset a slice's counter from its board chip (⇄ n/cap)."),
    dict(path="slices.same_check_failure_cap", tab="merge", kind="int", default=2, min=1, max=10,
         label="Same red check: stop after",
         hint="The same pre-merge check fails this many times in a row → the ticket stops and asks you (NEEDS YOU) instead of "
              "another paid rework run. Other failures keep their own limit."),
    dict(path="slices.same_failure_cap", tab="merge", kind="int", default=3, min=1, max=10,
         label="Same failure: stop after",
         hint="The same handoff reason this many times in a row → the ticket stops and asks you instead of looping."),
    dict(path="slices.done_gate_blocks_cap", tab="merge", kind="int", default=3, min=1,
         label="Done-gate blocks per run",
         hint="How often the Stop hook may send the agent back to fix a failed check before forcing a HANDOFF.",
         help="The done-gate (ticket id, commit exists, branch head, clean tree, task JSON, review, security, smoke) "
              "blocks the agent's stop and explains what is missing. After the cap the run ends as a handoff instead of looping."),
    dict(path="slices.subagent_gate", tab="merge", kind="list", default=["coder"],
         label="Subagents the done-gate checks",
         hint="SubagentStop types that get the same gate as the manager.",
         example="coder, qa"),
    dict(path="slices.require_result_block", tab="merge", kind="bool", default=False,
         label="A run without a RESULT block is a handoff",
         hint="Strict mode: no `RESULT: COMPLETE|HANDOFF|BLOCKED` block → treated as HANDOFF.",
         help="Off = legacy rule: a run with no block counts as complete only if its commit already landed on the "
              "integration branch. Turn on once your templates reliably emit the block."),
    dict(path="slices.require_task_json", tab="merge", kind="bool", default=False,
         label="COMPLETE needs a sealed task JSON",
         hint="Every ticket must have `.brain/wiki/epics/<epic>/<ticket>.task.json` with all items passed.",
         help="Task JSONs are the acceptance checklist (sealed = checksum over the items; agents may only edit passes/evidence). "
              "Needs epics scaffolded from `epics/_template`."),

    # ---------------- agents & models ----------------
    dict(path="models.provider", tab="models", kind="select", default="anthropic",
         choices=["anthropic", "litellm", "bedrock", "vertex", "custom"],
         label="Provider",
         hint="anthropic = Claude Code's own login/API; litellm/custom = an Anthropic-format gateway URL (LiteLLM in front of your own OpenAI-compatible models); bedrock/vertex = cloud SDK flags.",
         help="Sets the env Claude Code receives: ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN for a gateway, "
              "CLAUDE_CODE_USE_BEDROCK / CLAUDE_CODE_USE_VERTEX for the clouds. With a gateway token, runs are billed by that "
              "endpoint, not your Claude subscription, so the plan-window gauges don't apply. Anthropic doesn't support "
              "non-Claude models behind Claude Code: they work through LiteLLM when they handle tool calls and streaming well — "
              "use 'test endpoint' before routing real work there."),
    dict(path="models.base_url", tab="models", kind="str", default="",
         label="Gateway base URL",
         hint="Empty = api.anthropic.com. For LiteLLM e.g. http://localhost:4000.",
         example="http://localhost:4000"),
    dict(path="models.auth_token_env", tab="models", kind="str", default="AGENTICKIT_GATEWAY_TOKEN",
         label="Token variable name",
         hint="Name of the key in .agentickit/secrets.env (gitignored) that holds the gateway/API token.",
         example="AGENTICKIT_GATEWAY_TOKEN"),
    dict(path="gateway_token", tab="models", kind="secret", default="",
         label="Gateway / API token",
         hint="Stored only in .agentickit/secrets.env. Leave blank to keep the current one. Not needed for provider=anthropic on a Max login.",
         help="With provider=anthropic and no token, agents use the Claude Code login already on this machine; "
              "the model list then comes from the built-in aliases instead of /v1/models."),
    dict(path="models.map.sonnet", tab="models", kind="str", default="", datalist="model-list",
         label="`sonnet` runs on", hint="The model that builds tickets in standard mode, and every helper that asks for sonnet. Blank = Claude's Sonnet.",
         help="Sets ANTHROPIC_DEFAULT_SONNET_MODEL, so the routing table and subagent frontmatter keep using aliases.", example="qwen3-coder-30b"),
    dict(path="models.map.opus", tab="models", kind="str", default="", datalist="model-list",
         label="`opus` runs on", hint="Your strongest model: strong mode, the security check, and the advisor in standard mode (Claude models only). Blank = Claude's Opus.", example="deepseek-v4"),
    dict(path="models.map.haiku", tab="models", kind="str", default="", datalist="model-list",
         label="`haiku` runs on", hint="Your fastest model: summaries, digests, suggested answers and small helpers. Blank = Claude's Haiku.", example="llama3.3-8b"),
    dict(path="models.map.fable", tab="models", kind="str", default="", datalist="model-list",
         label="`fable` runs on", hint="Used only when fable is picked as the strong model. Blank = Claude's Fable.", example=""),
    dict(path="models.custom", tab="models", kind="json", default=[], shape="custom-models",
         label="Your models — price, context window, max output",
         hint="One row per model the kit doesn't know: id, in/out (and cache_read) $ per million tokens, window, max_output. Prices 0 for a local model. 'list models' can fill this from LiteLLM.",
         help="Used for the live cost and context gauges and the run ceiling. The window of the model `sonnet` maps to becomes "
              "CLAUDE_CODE_MAX_CONTEXT_TOKENS (Claude Code assumes 200k for ids it doesn't know).",
         example='[{"id":"qwen3-coder-30b","in":0,"out":0,"window":131072,"max_output":8192}]'),
    dict(path="models.compat.disable_experimental_betas", tab="models", kind="select", default="auto", choices=["auto", "true", "false"],
         label="Strip pre-release API fields (gateway)",
         hint="auto = on for litellm/custom. Sets CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS=1 — OpenAI-backed routes reject context-management and beta tool fields with a 400.",
         help="Turn off only if your gateway forwards anthropic-beta headers and fields unchanged to a Claude upstream."),
    dict(path="models.compat.attribution_header", tab="models", kind="select", default="auto", choices=["auto", "on", "off"],
         label="Claude Code attribution block (gateway)",
         hint="auto = off for litellm/custom (CLAUDE_CODE_ATTRIBUTION_HEADER=0), so a non-Anthropic upstream doesn't see it at the head of the prompt.",
         help="Anthropic's own endpoint strips the block; other upstreams receive it as prompt text in front of the cache prefix."),
    dict(path="models.compat.effort", tab="models", kind="select", default="auto", choices=["auto", "pass", "drop"],
         label="Effort on a gateway",
         hint="auto = sent only when the gateway's model is a Claude model; other models reject the field and the stage stops at launch. "
              "pass = always send it, drop = never."),
    dict(path="models.compat.advisor", tab="models", kind="select", default="auto", choices=["auto", "pass", "drop"],
         label="Advisor on a gateway",
         hint="standard mode gives the builder the strong model as Claude Code's advisor — a Claude feature. auto = only "
              "when the gateway's strong model is a Claude model (else the builder works alone and the ticket log says "
              "so); pass = always, drop = never."),
    dict(path="models.compat.quiet", tab="models", kind="select", default="auto", choices=["auto", "on", "off"],
         label="Nothing to Anthropic on a gateway",
         hint="auto/on = a gateway project's Claude Code sends no telemetry, error reports or update checks (CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC and friends). off = Claude Code's own defaults."),
    dict(path="models.limit_backoff_min", tab="models", kind="int", default=0, min=0, max=600,
         label="Wait after a rate limit (minutes)",
         hint="0 = automatic: 10 min on a gateway (its rate limit, not a Claude plan), 60 min otherwise, when the error names no reset time. The ticket starts again by itself after it."),
    dict(path="models.model_retry_tries", tab="models", kind="int", default=3, min=0, max=10,
         label="Retries when the endpoint rejects a model",
         hint="A gateway that turns down a model id it lists (unrecognized_model): the stage waits (the time above) and its session carries on, this many times. 0 = off."),
    dict(path="models.fallback", tab="models", kind="json", default={}, shape="object-of-strings",
         label="Fallback models",
         hint="Off unless set. {model id or alias: model id} — when the endpoint rejects a model, runs use its fallback at once (for the minutes below) instead of waiting.",
         example='{"main-coder": "qwen3-coder-30b"}'),
    dict(path="models.fallback_minutes", tab="models", kind="int", default=60, min=1, max=1440,
         label="Use a fallback model for (minutes)", hint="How long runs stay on a fallback model before trying the original again."),
    dict(path="fallback.enabled", tab="models", kind="bool", default=False,
         label="Fail-safe: fall back to your own endpoint",
         hint="When Claude hits a usage limit, nears it, or keeps failing with API/network errors, new runs go to the endpoint below (all roles) and come back on their own.",
         help="Triggers: a usage-limit stop (instead of pausing), a plan window at the threshold below, or N consecutive API/network errors. "
              "Switch back: when the plan window resets or drops 10 points under the threshold, or N minutes after the errors. "
              "A run already in flight is never moved. Every switch is an event, a toast and an alert webhook."),
    dict(path="fallback.base_url", tab="models", kind="str", default="",
         label="Fallback endpoint URL", hint="An Anthropic-format gateway, e.g. LiteLLM in front of your models.", example="http://localhost:4000"),
    dict(path="fallback_token", tab="models", kind="secret", default="",
         label="Fallback endpoint token", hint="Stored only in .agentickit/secrets.env as AGENTICKIT_FALLBACK_TOKEN."),
    dict(path="fallback.map.sonnet", tab="models", kind="str", default="", datalist="model-list",
         label="Fallback: `sonnet` runs on", hint="Your builder model during a fallback.", example="local-coder"),
    dict(path="fallback.map.opus", tab="models", kind="str", default="", datalist="model-list",
         label="Fallback: `opus` runs on", hint="Your strongest model during a fallback.", example="local-coder"),
    dict(path="fallback.map.haiku", tab="models", kind="str", default="", datalist="model-list",
         label="Fallback: `haiku` runs on", hint="Your fastest model during a fallback.", example="local-small"),
    dict(path="fallback.near_limit_pct", tab="models", kind="int", default=90, min=50, max=100,
         label="Fallback at plan usage (%)", hint="Switch before the wall; the plan auto-pause is skipped while a fallback is configured.", example="90"),
    dict(path="fallback.errors", tab="models", kind="int", default=2, min=1, max=10,
         label="Fallback after N API errors in a row", example="2"),
    dict(path="fallback.back_after_min", tab="models", kind="int", default=30, min=5, max=720,
         label="Try Claude again after (minutes)", hint="Only for an error-triggered fallback.", example="30"),
    dict(path="claude_env", tab="models", kind="json", default={}, shape="object-of-strings",
         label="Extra environment for every run",
         hint="KEY: value pairs passed to each `claude -p` (and its subagents).",
         help="Useful ones: CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL=1h (longer prompt cache for subagents), "
              "CLAUDE_CODE_AUTO_COMPACT_WINDOW=300000 (or use the Context field).",
         example='{"CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL": "1h"}'),

    # ---------------- budget & context ----------------
    dict(path="plan.auto_pause", tab="budget", kind="bool", default=True,
         label="Pause the queue near the plan limit",
         hint="Reads the plan's own 5 h / 7 d windows from the Claude Code login; pauses before the wall, resumes at the reset.",
         help="The daemon polls the same usage data `claude /usage` shows (plan logins only — nothing with an API key). "
              "At the threshold below the queue pauses so no run dies mid-stage; auto-continue holds; the queue resumes "
              "by itself when the window that tripped it resets. Nothing is sent anywhere except to api.anthropic.com."),
    dict(path="plan.pause_pct", tab="budget", kind="int", default=95, min=50, max=100,
         label="Pause at % of the worst window", hint="95 leaves room for the run in flight to finish its stage.", example="95"),
    dict(path="plan.session_margin_pct", tab="budget", kind="int", default=8, min=0, max=40,
         label="5-hour window: room a ticket needs to start",
         hint="A ticket that isn't small waits when the 5-hour window is within this many points of the pause % — started "
              "at 94 % it was cut off by the limit mid-run. Small and docs tickets still start. After 5 runs the kit uses "
              "what this project's tickets really use (the 75th percentile, between 3 and 25) instead of this number. "
              "0 = off."),
    dict(path="pipeline.review_heavy", tab="legacy", kind="select", default="auto", choices=["auto", "off"],
         label="Code review on the heavy model where a miss costs most",
         hint="auto: a large diff (lines / files below), a ticket whose security review is required, or a second rework "
              "round moves the code review from the routed model to the heavy one. off: always the routed model."),
    dict(path="pipeline.review_heavy_lines", tab="legacy", kind="int", default=1500, min=1,
         label="Large diff: changed lines", hint="At or above this the code review runs on the heavy model."),
    dict(path="pipeline.review_heavy_files", tab="legacy", kind="int", default=25, min=1,
         label="Large diff: changed files", hint="At or above this the code review runs on the heavy model."),
    dict(path="plan.alert_pct", tab="budget", kind="int", default=60, min=10, max=100,
         label="Alert at %", hint="One toast / desktop alert per window when it crosses this; red (and a second alert) at 85.", example="60"),
    dict(path="plan.schedule", tab="budget", kind="select", default="warn", choices=["warn", "on", "off"],
         label="Quota scheduler",
         hint="Auto-continue spends the plan in an order that keeps you working: past (100 − reserve) % of a weekly window nothing new starts, and past the full-tier % a tier: full ticket waits for the reset while lighter ones go first. warn: it starts the ticket anyway and says once what it would have held. on: it holds."),
    dict(path="plan.reserve_pct", tab="budget", kind="int", default=20, min=0, max=90,
         label="Weekly share kept for you (%)", hint="0 = no reserve.", example="20"),
    dict(path="plan.full_tier_pct", tab="budget", kind="int", default=80, min=0, max=100,
         label="Full-tier tickets wait past (%)", hint="Any window this project's models use. 0 = off.", example="80"),
    dict(path="router.mode", tab="budget", kind="select", default="auto", choices=["shadow", "auto", "off"],
         label="Tier router",
         hint="shadow = suggest a tier next to the hand-set one and log it; auto = apply the suggestion to tickets with no `tier:` line; off = tiers as written only.",
         help="Rule-based from the ticket text and its history (risky words, acceptance lines, deps, handoffs, failed checks, sibling slices). A manual `tier:` line always wins. A 👎 ticket is never suggested below its current tier. Decisions go to .agentickit/router.jsonl for the eval harness."),
    dict(path="router.effort", tab="budget", kind="bool", default=True,
         label="Effort per role",
         hint="Pass the effort rows of .agentickit/models.json: manager on --effort, each stage on the Agent call. Review roles run one tier up (asymmetric review).",
         help="Verified on Claude Code 2.1.302: the flag sets the session default, the Agent tool's effort parameter overrides per subagent, and an inherited CLAUDE_CODE_EFFORT_LEVEL is stripped from the run (it would beat both)."),
    dict(path="router.context_guard", tab="budget", kind="int", default=0, min=0, max=900000,
         label="Subagent context guard (tokens)",
         hint="0 = automatic: 80k on Anthropic (under Haiku's 100k price step), 60 % of the model's window on a gateway (at most 300k). A subagent whose prompt passes this logs a context.guard event (once per run). For the Haiku researcher it also counts as a re-ask, which moves research to Sonnet·medium once re-asks pass 20 %.",
         help="80k sits under Haiku 5.5's 100k-prompt price tier (×5 above it).", example="80000"),
    dict(path="pipeline.mode", tab="models", kind="select", default="standard", choices=["standard", "strong", "kit"],
         label="Who builds",
         hint=_WHO_BUILDS + " kit (legacy): architect → coder → reviews → QA as separate sessions — its settings are on "
              "the Legacy tab. lean, auto and manager were retired in v0.84.0 and run as standard.",
         share_hint=_WHO_BUILDS,   # v0.85.2 the share build has no kit mode and no Legacy tab
         help=_WHO_BUILDS_HELP + " The staged pipelines scored below plain Sonnet.", share_help=_WHO_BUILDS_HELP),
    dict(path="pipeline.standard_effort", tab="models", kind="select", default="tier",
         choices=["tier", "low", "medium", "high", "xhigh", "max"],
         label="standard: thinking effort",
         hint="tier (default): light tickets low, standard medium, full high. Or one effort for every ticket."),
    dict(path="pipeline.strong_effort", tab="models", kind="select", default="high",
         choices=["tier", "low", "medium", "high", "xhigh", "max"],
         label="strong: thinking effort",
         hint="high (default). xhigh / max think longer and cost more; tier = light low, standard medium, full high."),
    dict(path="pipeline.lean_model", tab="legacy", kind="str", default="sonnet",
         label="Lean: coder model", hint="The model that builds every ticket in lean mode.", example="sonnet"),
    dict(path="pipeline.lean_escalate", tab="legacy", kind="str", default="opus",
         label="Lean: escalation model", hint="When the checks stay red (or the coder can't build it), one session on this model continues from the branch. none = no escalation.", example="opus"),
    dict(path="pipeline.lean_review", tab="legacy", kind="bool", default=True,
         label="Lean: one review session",
         hint="After the checks are green, one session reads the diff against the ticket (correctness gaps, not style) with a short security checklist — the whole security review when one is required. Findings go back to the coder's own session once, then a short check of the fix."),
    dict(path="pipeline.lean_review_model", tab="legacy", kind="str", default="sonnet",
         label="Lean: review model", hint="The model of lean's one review session.", example="sonnet"),
    dict(path="pipeline.lean_effort", tab="legacy", kind="select", default="medium", choices=["", "low", "medium", "high"],
         label="Lean: thinking effort",
         hint="The effort of lean's coder and review sessions. medium (the default since v0.80.76) — on the benchmark "
              "high spent about 3× the model time per turn for the same verdicts. Empty = the router's effort for the tier."),
    dict(path="pipeline.lean_waits", tab="legacy", kind="int", default=20, min=1, max=240,
         label="Lean: minutes the kit waits on a long job",
         hint="A coder that starts a long job ends its turn with `FINAL: WAITING <file> UNTIL <regex>`; the kit watches "
              "the file without tokens and resumes the session. This caps the waiting per ticket."),
    dict(path="pipeline.lean_fix_rounds", tab="legacy", kind="int", default=1, min=0, max=3,
         label="Lean: fix rounds per model", hint="Times the same session gets the red checks back before escalating.", example="1"),
    dict(path="pipeline.manager_tiers", tab="legacy", kind="list", default=[],
         label="Tiers the manager always runs", hint="Comma-separated: light, standard, full. Empty (the default) = every tier through the kit pipeline; the manager steps in only when a stage can't be read, the coder is blocked or the rework rounds run out. On two projects the manager was 8–14 % of the spend.", example="full"),
    dict(path="pipeline.resume_session", tab="budget", kind="select", default="auto", choices=["auto", "always", "off"],
         label="A ticket that runs again continues the coder's session",
         hint="After your answer, a usage limit or a stop. auto: when that is cheaper than a new session — the session's "
              "cache is still warm, or its context is small (below). Otherwise a new session starts from the commits. "
              "The architect's design is kept either way, unless the ticket changed. off: every run starts over."),
    dict(path="pipeline.resume_max_context", tab="budget", kind="int", default=60000, min=0,
         label="Continue a cold session up to this much context (tokens)",
         hint="A session whose cache has expired is re-read at the full price. Above this size a new session is cheaper."),
    dict(path="pipeline.resume_warm_minutes", tab="budget", kind="int", default=50, min=1, max=60,
         label="A session's cache counts as warm for (minutes)",
         hint="Claude Code keeps a top-level session's prompt cache for an hour on a subscription (5 minutes when its "
              "writes are 5-minute ones — then 4 minutes is used whatever is set here)."),
    dict(path="pipeline.gap_tests", tab="legacy", kind="select", default="coder", choices=["coder", "test-writer", "off"],
         label="Tests QA says are missing",
         hint="coder: the coder's own session writes them (no second review of a test-only change). test-writer: a separate stage and a review of its tests. off: kept as notes in the ledger."),
    dict(path="pipeline.language_lens_sessions", tab="legacy", kind="bool", default=False,
         label="A review session per language",
         hint="Off: the language checks ride in the code review. On: one more review session per language the change touches."),
    dict(path="pipeline.loop_breaker", tab="budget", kind="select", default="warn", choices=["warn", "on", "off"],
         label="Loop breaker",
         hint="Between rework rounds: the same failure back after a fix, or rework costing more than the ratio below × what building the ticket cost. warn: a LOOP line in the ledger and the run log. on: the rounds stop and the ticket goes to the manager / you."),
    dict(path="pipeline.rework_budget_ratio", tab="budget", kind="float", default=1.5, min=0, max=10,
         label="Rework budget (× build cost)", hint="0 = no cost limit on rework; the same-failure check still runs.", example="1.5"),
    dict(path="pipeline.max_rework", tab="legacy", kind="int", default=2, min=0, max=5,
         label="Rework rounds before the manager takes over", example="2"),
    dict(path="pipeline.review_mode", tab="legacy", kind="select", default="lenses", choices=["lenses", "separate"],
         label="How reviews run",
         hint="lenses = code, security and UX each get their own session, all on the reviewer definition (models: see Lens models), with the same brief + review pack first — written to the prompt cache once, read by the others. separate = each reviewer runs its own agent definition and model (v0.27).",
         help="Each focus still gives its own verdict and ledger line. Lenses need .claude/agents/reviewer.md; without it the kit runs separate."),
    dict(path="pipeline.lens_models", tab="legacy", kind="select", default="routed", choices=["routed", "reviewer"],
         label="Lens models",
         hint="routed = each review lens runs on its own routed model (UX and security per the routing table, language lenses on the model below); the code reviewer keeps its own. reviewer = every lens on the code reviewer's model (v0.28, costs more)."),
    dict(path="pipeline.lang_lens_model", tab="legacy", kind="str", default="sonnet",
         label="Language lens model", hint="Model for the per-language review lenses (checklist work)."),
    dict(path="pipeline.lean_kinds", tab="legacy", kind="list", default=["docs", "chore"],
         label="Ticket kinds that run lean",
         hint="A ticket of these kinds (its `kind:` line) with no risk signal runs as one coder session; the kit's checks decide "
              "(and its security review when one is required). Risk signals: risky words, paths under the security globs, "
              "tier: full, an earlier handoff or failed check."),
    dict(path="pipeline.small_items", tab="legacy", kind="int", default=3, min=0, max=10,
         label="Small ticket: at most this many acceptance items",
         hint="A ticket with this many acceptance items or fewer (and short text, no risk signal) gets no architect and one "
              "review session that also covers security and the language checks. 0 = off."),
    dict(path="pipeline.small_review_model", tab="legacy", kind="str", default="sonnet",
         label="Small ticket: review model", hint="The one review session of a small ticket runs on this model."),
    dict(path="pipeline.language_lenses", tab="legacy", kind="int", default=2, min=0, max=4,
         label="Language review lenses",
         hint="One extra review lens per language the ticket's diff touches (most changed first), with that language's checklist; the coder's brief gets the repo's main languages' rules. Untouched languages are never loaded. 0 = off.",
         help="Checklists ship for Python, TypeScript, JavaScript, Go, Rust, Java, Kotlin, C#, Dart/Flutter, C/C++, Ruby, Swift and PHP; put your own at .agentickit/lenses/<language>.md."),
    dict(path="cli_agents.enabled", tab="providers", kind="bool", default=False, panel="ca-panel",
         label="CLI agents: on for this project",
         hint="Lets the roles below run on another vendor's coding-agent CLI (Cursor, Codex, Gemini, Copilot, Kimi, Qwen, opencode…) instead of Claude Code. Off: a role routed to one waits with a message.",
         help="Those stages are partly guarded: the kit's guard and dependency checks hook into Claude Code only, so they can't block the CLI's calls before they run; the kit does read its shell commands as they stream and stops the stage on a firewall hit (the ticket waits for you). Review lenses run in the tool's read-only mode. The merge gate and pre-merge checks still decide what lands. Cost is billed by that tool's plan; the kit estimates tokens from text size (Codex reports real tokens). Roles on a CLI agent need the kit pipeline (merge mode kit)."),
    dict(path="cli_agents.roles", tab="providers", kind="json", default={}, shape="cli-roles", panel="ca-panel",
         label="CLI agents: roles",
         hint='Role → tool and model, e.g. {"coder": {"tool": "codex", "model": "gpt-5-codex"}, "qa": {"tool": "cursor"}}. Tools: cursor, codex, gemini, antigravity, qwen, copilot, kimi, opencode. Leave out a role to keep it on Claude Code / your providers.',
         help="The tool must be installed and signed in on this PC (`agent login` for Cursor, `codex login` for Codex). The role's instructions from .claude/agents/<role>.md are sent in front of the stage brief, since these tools don't read .claude/."),
    dict(path="cli_agents.default", tab="providers", kind="json", default={}, shape="object", panel="ca-panel",
         label="CLI agents: every role on",
         hint='The agent tool every stage role uses unless routed elsewhere, e.g. {"tool": "codex", "model": "gpt-5-codex"} — for a project without Claude. Needs merge mode kit.'),
    dict(path="cli_agents.disabled", tab="providers", kind="list", default=[], panel="ca-panel",
         label="CLI agents: tools turned off",
         hint="Tools listed here are never used: hidden from pickers and the chat; a role routed to one goes to your next choice (the default tool, then Claude)."),
    dict(path="cli_agents.on_limit", tab="providers", kind="json", default={}, shape="object-of-strings", panel="ca-panel",
         label="CLI agents: when a tool hits its plan limit",
         hint='Tool → where its roles go meanwhile: "claude", another tool, or leave it out to wait (the ticket is parked with the reason). E.g. {"codex": "claude"}. A limit is remembered for 5 hours, or until a test of the tool passes.'),
    dict(path="cli_agents.trusted", tab="providers", kind="list", default=[], panel="ca-panel",
         label="CLI agents: allowed to work in this project",
         hint="Tools you allowed to work in this project's folders without asking (Cursor asks first in read-only runs: the test, the chat, review lenses). The kit then passes its --trust flag."),
    dict(path="cli_agents.chosen", tab="providers", kind="str", default="", panel="ca-panel",
         label="CLI agents: first-run pick",
         hint="The tool picked on the \"Which AI do you use?\" card (claude, codex, cursor…). Empty shows the card again."),
    dict(path="cli_agents.guard", tab="providers", kind="select", choices=["warn", "require"], default="warn", panel="ca-panel",
         label="Kit guard on Codex / Cursor",
         help="warn: a stage on a tool whose kit guard isn't verified still runs, marked partly guarded (the kit watches its stream). require: a stage that can change files waits until the self-test passed."),
    dict(path="cli_agents.side_model", tab="providers", kind="str", default="auto", panel="ca-panel",
         label="CLI agents: AFK and the judge on",
         hint="auto (Claude when Claude Code is signed in, else the tool above) · claude · cli:<tool>[:<model>], e.g. cli:codex:gpt-5-mini."),
    dict(path="pipeline.runtimes", tab="legacy", kind="json", default={}, shape="object-of-strings",
         label="Review lenses on other agent CLIs",
         hint='Role → runtime, e.g. {"security-auditor": "codex", "lang-*": "gemini"}. Only review lenses (reviewer, ux-reviewer, security-auditor, lang-*) can move; they are read-only. Runtimes: codex, gemini, opencode (installed and logged in); anything else needs runtimes.<name>.cmd.',
         help="A second vendor's opinion on the same review pack. The kit can't see those CLIs' token use, so their cost isn't in the spend gauges. Off (empty) by default."),
    dict(path="pipeline.warm_cache", tab="legacy", kind="bool", default=True,
         label="Warm the cache before parallel reviews",
         hint="Starts one review session, waits for its first turn (≤ 2 min), then starts the others — sessions started in the same second all miss the cache."),
    dict(path="pipeline.checks_first", tab="legacy", kind="bool", default=True,
         label="Kit checks before reviewers",
         hint="Runs the pre-merge checks (zero tokens) after every build and fix; red goes straight back to the coder without paying any reviewer."),
    dict(path="router.ui_full_min_items", tab="budget", kind="int", default=5, min=0, max=20,
         label="UI tickets with this many acceptance items run on full",
         hint="A ticket on a UI module (web, ui, frontend, app…), of kind ui/frontend, or about a page/screen/form, with at least this many acceptance items, runs on the full tier even when it says standard. 0 = off.",
         help="On the benchmark the full tier caught a keyboard-focus bug that standard missed, before and after the v0.28 cost changes."),
    dict(path="router.escalation", tab="budget", kind="bool", default=True,
         label="Escalation ladder",
         hint="A ticket that handed off twice, or whose last run failed a check, comes back stronger: +1 effort, then +1 tier, then full/xhigh. Never lowers anything.",
         help="Hard signals only (slice state and check results), so it applies in every router mode."),
    dict(path="claude.strict_mcp", tab="advanced", kind="bool", default=True,
         label="Only the project's MCP servers in runs",
         hint="Starts every Claude run with --strict-mcp-config (+ the project's .mcp.json). Without it, every MCP server from your user settings and synced plugins loads into every run — measured at 69k cold cache-write tokens per run.",
         help="Turn off only if a run needs an MCP server configured at user level rather than in the project's .mcp.json."),
    dict(path="claude.user_settings", tab="advanced", kind="bool", default=False,
         label="Load user-level Claude settings in runs",
         hint="Off: kit runs start with --setting-sources project,local — your synced plugins, user skills, user CLAUDE.md and user settings stay out (measured 10.7k fewer tokens at every session start).",
         help="Turn on if runs need something from ~/.claude/settings.json (env, apiKeyHelper, permissions) or your user skills."),
    dict(path="claude.static_prompt", tab="advanced", kind="bool", default=True,
         label="Shared system prompt across sessions",
         hint="Starts runs with --exclude-dynamic-system-prompt-sections: cwd, env and git status move into the first message, so every stage session shares one cached system prompt."),
    dict(path="claude.permission_mode", tab="advanced", kind="select", default="auto",
         choices=["auto", "default", "acceptEdits", "inherit"],
         label="Permission mode for kit sessions",
         hint="auto = `default` on a gateway project or when your settings pick `auto`: the kit's own permission hook decides, not Claude Code's auto-mode classifier (it runs on the routed model and denies when it errors). inherit = pass nothing."),
    dict(path="claude.stage_cache_ttl", tab="budget", kind="select", default="5m", choices=["5m", "1h"],
         label="Prompt-cache TTL for one-shot stages",
         hint="Reviewers, QA, architect, test-writer and delta checks finish in minutes, and a 1 h cache write costs 1.6× a 5 m one. The coder and the manager (resumed sessions) always keep 1 h.",
         help="Sets CLAUDE_CODE_PROMPT_CACHE_TTL per session; an explicit value in claude_env wins."),
    dict(path="librarian.enabled", tab="advanced", kind="bool", default=True,
         label="Sleep-time librarian",
         hint="While nothing runs: regenerates .brain/wiki/system/decisions.md and recent-runs.md, and digests the run ledgers of OPEN tickets (≤ 30 kept) with the local Ollama model, or Haiku per the summaries fallback.",
         help="Never runs while a run is live and waits 10 min after the last one. Deterministic pages cost nothing; digests are ≤ 10 per pass, 25 s each."),
    dict(path="librarian.every_s", tab="advanced", kind="int", default=600, min=120, max=86400,
         label="Librarian pass interval (seconds)", hint="How often it looks for work while idle.", example="600"),
    dict(path="summaries.enabled", tab="advanced", kind="bool", default=True,
         label="Local one-line run summaries",
         hint="A present-tense line per live run (\"renaming legacy namespaces, tests next\") from the Ollama model on this machine. $0; off = fleet cards show the raw tool detail.",
         help="Refreshed when the run's stage changes or every interval below; one request in flight at a time, 20 s timeout. "
              "Needs Ollama with a small chat model (llama3.2 / qwen2.5:3b / gemma / phi). Without it nothing happens."),
    dict(path="summaries.model", tab="advanced", kind="str", default="",
         label="Summary model (blank = smallest chat model installed)", hint="An Ollama model name, e.g. llama3.2:3b.", example="qwen2.5:3b"),
    dict(path="summaries.interval_s", tab="advanced", kind="int", default=120, min=30, max=1800,
         label="Summary refresh (seconds)", hint="Also refreshed on every stage change.", example="120"),
    dict(path="summaries.fallback", tab="advanced", kind="select", default="haiku", choices=["haiku", "off"],
         label="Without Ollama: write summaries and digests with",
         hint="haiku = one tool-less Claude Haiku call (low effort, no MCP, outside the project so no hooks fire) — about $0.001 a line. off = nothing without Ollama.",
         help="Haiku lines refresh only on the interval below, never per stage change. Librarian digests use the same fallback."),
    dict(path="summaries.haiku_interval_s", tab="advanced", kind="int", default=300, min=60, max=3600,
         label="Haiku summary refresh (seconds)", hint="Per live run, only when the fallback is used.", example="300"),
    dict(path="done_when.enabled", tab="merge", kind="bool", default=True,
         label="Verify acceptance items before COMPLETE",
         hint="The done-gate re-runs each item's own check (path_exists / file_contains / the project's own test or build command) when the agent marks it passed. A failing check blocks with its output.",
         help="Commands run only when they start with the project's detected build/test/lint command, a pre-merge check, the smoke command or an entry below. Anything else is left to the reviewer."),
    dict(path="done_when.allow", tab="merge", kind="list", default=[],
         label="Extra commands item checks may run", hint="Command prefixes, comma-separated.", example="make e2e, ./scripts/verify.sh"),
    dict(path="done_when.budget_s", tab="merge", kind="int", default=240, min=10, max=540,
         label="Gate time budget (seconds)", hint="Total time the item checks may take in one Stop.", example="240"),
    dict(path="diagnosis.enabled", tab="budget", kind="bool", default=True,
         label="Diagnose bad runs",
         hint="A failed, handed-off or blocked run — or one above the project's p90 cost — gets one tool-less model call that reads the run's events and writes .brain/diagnosis/<ticket>-<task>.md: stumbles, repeated work, plan adherence, cost. Its 'next run' fixes go into the ticket's brief.",
         help="Costs ~$0.05–0.20 per diagnosed run on Sonnet (roughly 10–15% of runs get one). The method is adapted from obra/superpowers (MIT)."),
    dict(path="diagnosis.model", tab="budget", kind="str", default="sonnet", datalist="model-list",
         label="Diagnosis model", hint="Sonnet reads long event logs well; haiku is cheaper.", example="sonnet"),
    dict(path="budget.enabled", tab="budget", kind="bool", default=False,
         label="Cap agent runs per 5 hours",
         hint="Refuse new runs once the rolling 5-hour count reaches the limit below (matches Max-plan windows)."),
    dict(path="budget.max_agent_runs_per_5h", tab="budget", kind="int", default=60, min=1,
         label="Max runs per 5 hours", hint="Counted across all tasks started by this daemon."),
    dict(path="budget.run_ceiling.enabled", tab="budget", kind="bool", default=_RC["enabled"],
         label="Runaway-cost ceiling",
         hint="Warn, then kill a run whose cost outruns the typical run of its tier.",
         help="The ceiling is the tier's median run cost × the multipliers below, never below the floor. "
              "A killed run ends as HANDOFF 'ceiling' with its ledger intact, so the next run continues."),
    dict(path="budget.run_ceiling.warn_mult", tab="budget", kind="float", default=_RC["warn_mult"], min=1,
         label="Warn at × tier median", hint="A notice on the fleet card.", example="1.5"),
    dict(path="budget.run_ceiling.hard_mult", tab="budget", kind="float", default=_RC["hard_mult"], min=1,
         label="Kill at × tier median", hint="The run is stopped and handed off.", example="3.5"),
    dict(path="budget.run_ceiling.floor_usd", tab="budget", kind="float", default=_RC["floor_usd"], min=0,
         label="Ceiling floor ($)", hint="The ceiling is never lower than this, even for cheap tiers.", example="5"),
    dict(path="cache.subagent_ttl", tab="budget", kind="select", choices=["5m", "1h"], default="1h",
         label="Subagent prompt-cache TTL",
         hint="Sets CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL for every run. The run view's CACHE panel shows which TTL each agent actually wrote with, so you can see whether your Claude Code honours it.",
         help="Claude Code gives interactive main sessions a 1 h cache and subagents 5 m. A subagent that thinks for 6 minutes "
              "between turns re-writes its whole prefix at 1.25× input price. 1 h writes cost 2× a 5 m write but survive long tool calls."),
    dict(path="cache.warn_pct", tab="budget", kind="int", default=80, min=50, max=100,
         label="Warn at % of cache TTL idle", hint="Fleet cards and the reactor mark an agent whose last turn is this close to its TTL.", example="80"),
    dict(path="budget.native_backstop", tab="budget", kind="bool", default=True,
         label="Native budget backstop (--max-budget-usd)",
         hint="With the ceiling on, Claude Code also gets --max-budget-usd at 1.15 × the hard ceiling, so a run stops even if the daemon's kill never fires."),
    dict(path="budget.run_ceiling.max_turns", tab="budget", kind="int", default=_RC["max_turns"], min=0,
         label="Max turns per run (0 = off)",
         hint="Passed to Claude Code as --max-turns; a hard stop independent of cost.", example="200"),
    dict(path="context.handoff_pct", tab="budget", kind="int", default=0, min=0, max=99,
         label="Manager runs: hand off at % of context window (0 = off)",
         hint="Full-tier manager runs only: past this, the run is stopped and re-queued with a resume brief. Pipeline stages "
              "aren't stopped — Claude Code compacts them at the window set in Agents & models → Context window.",
         help="Prevents the quality cliff near the end of the window. 65 is a good start for 200k-window models. "
              "Needs the window size (auto-detected from usage; set below if the model reports none)."),
    dict(path="context.window_tokens", tab="budget", kind="int", default=0, min=0,
         label="Context window (tokens, 0 = auto)",
         hint="One number for every model (older setting). Settings → Agents & models → Context window sets it per model, and wins.",
         example="200000"),
    dict(path="context.compact_at", tab="budget", kind="int", default=100000, min=0, max=1000000,
         label="Compact sessions at (tokens, 0 = off)",
         hint="A Claude session (manager, stage, subagent) compacts into a summary at this size unless you set a limit for its model under Context window. Every turn re-reads the whole context, so long sessions cost more per turn the longer they run. Claude Code accepts 100k–1M.",
         example="150000"),
    dict(path="context.auto_compact_window", tab="budget", kind="int", default=0, min=0,
         label="Auto-compact window (tokens, 0 = default)",
         hint="Sets CLAUDE_CODE_AUTO_COMPACT_WINDOW: Claude Code compacts in place at this size (gentler than a handoff).",
         example="150000"),

    # ---------------- auto-continue ----------------
    dict(path="auto_continue.enabled", tab="autocont", kind="bool", default=False,
         label="Auto-continue",
         hint="Start the next lane ticket when nothing is running (also the top-bar toggle)."),
    dict(path="auto_continue.hours.start", tab="autocont", kind="str", default="09:00",
         label="Active hours — start", hint="Local time, HH:MM.", example="06:00"),
    dict(path="auto_continue.hours.end", tab="autocont", kind="str", default="21:00",
         label="Active hours — end", hint="No new tickets are started after this.", example="22:00"),
    dict(path="auto_continue.lanes.main", tab="autocont", kind="list", default=[],
         label="Main lane (ticket ids, in order)",
         hint="One ticket at a time from this list. Every ticket needs a `module:` line in BACKLOG.md.",
         example="E1-T2, E1-T3, E5-T1"),
    dict(path="auto_continue.lanes.small", tab="autocont", kind="list", default=[],
         label="Small lane (ticket ids, in order)",
         hint="Runs in parallel with the main lane — keep it to small, independent tickets.",
         example="E6-T1, E6-T2"),
    dict(path="auto_continue.queue_new", tab="autocont", kind="bool", default=False,
         label="Queue new tickets automatically",
         hint="Off: a new ticket gets its lane (the `lane:` line) but waits until you put it in one — fill the lanes "
              "below or on the dashboard. On: tickets join their lane as they're created (new task, imports, docs → plan). "
              "Lane rule: light, or docs / chore that isn't full, with nothing unfinished to wait on → small; the rest → main. "
              "Covers + new task, imports, docs → plan and tickets you write into BACKLOG.md by hand."),
    dict(path="auto_continue.auto_fill", tab="autocont", kind="bool", default=False,
         label="Keep the lanes filled",
         hint="When no ticket in a lane is left to do, auto-continue takes the next ones from the backlog itself: highest "
              "priority first, only tickets whose deps are done, three at a time. Off: it stops and tells you the lanes are empty.",
         help="It runs tickets you did not pick and spends your plan — the daily limit below caps it."),
    dict(path="auto_continue.auto_fill_daily", tab="autocont", kind="int", default=10, min=1, max=200,
         label="Keep the lanes filled: tickets a day at most",
         hint="After this many tickets were added in a day, auto-continue stops and asks you to fill the lanes."),
    dict(path="auto_continue.queue_agent", tab="autocont", kind="bool", default=False,
         label="…including tickets agents add",
         hint="Tickets a planner or a run's follow-up writes into BACKLOG.md. Off: they wait for you to fill the lanes, so "
              "auto-continue never runs work nobody reviewed."),
    dict(path="auto_continue.after_restart", tab="autocont", kind="select", choices=["ask", "resume"], default="ask",
         label="A run cut off by a restart",
         hint="ask: auto-continue stops and asks you (the old way). resume: the ticket goes back to to do and auto-continue "
              "goes on. Use `afk down --drain` to restart without cutting runs off at all."),
    dict(path="auto_continue.max_consecutive_failures", tab="autocont", kind="int", default=3, min=1,
         label="Stop after N parked/failed runs in a row",
         hint="A BLOCKED, escalated or not-merged run parks its ticket (board: blocked) and the fleet moves on; this many in a row stops auto-continue. A merge resets the streak.",
         help="Field fix 2026-10-17: previously a single unmerged run stopped auto-continue outright. Infra failures (usage limit, backend down, a run with no RESULT block) still stop immediately."),
    dict(path="auto_continue.poll_seconds", tab="autocont", kind="int", default=60, min=10,
         label="Poll interval (seconds)", hint="How often the daemon checks whether it may start the next ticket."),
    dict(path="auto_continue.brief_rules", tab="autocont", kind="str", default=".brain/auto-brief.md",
         label="Brief rules file",
         hint="Markdown prepended to every auto-started ticket's prompt (your standing instructions)."),

    # ---------------- checks & security ----------------
    dict(path="checks.pre_merge", tab="checks", kind="json", default=[], shape="checks",
         label="Pre-merge checks (kit mode)",
         hint="Commands that must pass before the daemon merges. Placeholders: {workdir} {worktree} {ticket} {epic} {branch} {log} {task_id}.",
         help="Each item: name, cmd, timeout_minutes, pass_regex (output must match), summary_regex (shown on the card), cwd; "
              "optional probe (a tiny command that proves the toolchain works — when it fails too, the red check is the "
              "machine's, not the code's), rerun_cmd (rerun only what failed, e.g. `ctest --rerun-failed`, `pytest --lf`) "
              "and error_regex (which log lines to show; a generic one by default). "
              "Red checks can be re-run from the task's report; a fail-then-pass is recorded as flaky.",
         example='[{"name":"tests","cmd":"npm test --prefix {worktree}","timeout_minutes":15,"pass_regex":"passed"}]'),
    dict(path="checks.smoke.cmd", tab="checks", kind="str", default="",
         label="Smoke command (done-gate)",
         hint="Optional quick check the Stop hook runs before a run may call itself COMPLETE.",
         example="npm run typecheck"),
    dict(path="checks.smoke.timeout_minutes", tab="checks", kind="float", default=5, min=0.5,
         label="Smoke timeout (minutes)", hint="Must fit inside the Stop hook's 10-minute budget."),
    dict(path="checks.smoke.pass_regex", tab="checks", kind="str", default="",
         label="Smoke pass pattern", hint="Empty = exit code 0 is a pass.", example="0 errors"),
    dict(path="checks.auto_stages", tab="checks", kind="bool", default=True,
         label="Kit runs skipped review / security before a kit merge",
         hint="When the ledger lacks a review or security PASS (a manager self-check does not count), the kit dispatches the reviewer / security-auditor on the branch diff and records the verdict; FAIL hands the ticket back.",
         help="Field fix 2026-10-17: closes the hole where a run reached the merge gate without an independent review. Only in merge mode kit."),
    dict(path="checks.auto_stage_timeout_minutes", tab="checks", kind="float", default=30, min=1,
         label="Auto-stage timeout (minutes)", hint="Per stage run; no verdict inside the timeout leaves the gate for you."),
    dict(path="checks.max_parallel", tab="checks", kind="int", default=2, min=1,
         label="Parallel checks", hint="How many pre-merge commands run at once."),
    dict(path="checks.rerun_red", tab="checks", kind="int", default=0, min=0,
         label="Retry red checks", hint="Automatic reruns of a failed check before the merge is refused (flaky detection). "
                                        "A check with a rerun_cmd reruns only what failed first; a check that failed because of the machine is not rerun."),
    dict(path="checks.before", tab="checks", kind="list", default=[],
         label="Run before every check",
         hint="Commands the kit runs (not an agent) before each set of pre-merge checks — e.g. clear a stale compiler helper "
              "(`taskkill /F /IM mspdbsrv.exe`). A failure is logged and never stops the checks."),
    dict(path="checks.env_patterns", tab="checks", kind="list", default=[],
         label="Log lines that mean the machine failed",
         hint="Regexes, added to the built-in ones (locked files, a toolchain mismatch, no disk space, DNS / TLS errors…). A red "
              "check whose log matches one parks the ticket for you (NEEDS YOU: host fix needed) instead of sending a coder back."),
    dict(path="checks.reuse", tab="checks", kind="bool", default=True,
         label="Reuse a green run at the same commit",
         hint="When the kit's own checks already passed at this exact commit, in this worktree, with these check commands and "
              "a clean tree, they are not run again (the run log says reused, from which run). Off = always run them. "
              "`afk checks --fresh` forgets the green runs once."),
    dict(path="checks.reuse_hours", tab="checks", kind="float", default=24, min=0.1,
         label="Reuse a green run for (hours)", hint="An older green run is run again (a toolchain may have changed)."),
    dict(path="checks.build_root", tab="checks", kind="str", default=".agentickit/build",
         label="Build folders",
         hint="Write {build_dir} in a check command (cmake -B {build_dir} …) and the kit gives each check one folder per "
              "worktree and ticket under this path. QA is told the same folders and commands, so the checks after it "
              "find the build done instead of compiling again."),
    dict(path="checks.build_keep_hours", tab="checks", kind="float", default=48, min=1,
         label="Delete build folders after (hours)",
         hint="Build folders of done tickets, and folders unused this long, are deleted when checks next run."),
    dict(path="checks.warm_builds", tab="checks", kind="bool", default=False,
         label="Keep build folders between tickets",
         hint="Each worktree keeps one {build_dir} folder per check from ticket to ticket, so a ticket compiles only what "
              "changed. Needs worktree.mode: reused (a build folder belongs to its worktree's path). QA then starts from "
              "the kept build too. A machine failure empties that check's folder; every few tickets (below) they all start over."),
    dict(path="checks.warm_fresh_every", tab="checks", kind="int", default=10, min=1,
         label="Fresh build every (tickets)", hint="Warm build folders are emptied before every this-many-th ticket in a worktree."),
    dict(path="checks.warm_keep_hours", tab="checks", kind="float", default=168, min=1,
         label="Delete unused warm folders after (hours)", hint="A worktree's warm build folders unused this long are deleted."),
    dict(path="checks.machine_lock", tab="checks", kind="bool", default=True,
         label="One build at a time on this PC",
         hint="Pre-merge checks of every project on this PC take turns; a run waits up to the time below, then reports "
              "BUILD LOCK BUSY (a machine failure, not a code one)."),
    dict(path="checks.lock_wait_minutes", tab="checks", kind="float", default=30, min=1,
         label="Wait for the build lock (minutes)"),
    dict(path="checks.lock_commands", tab="checks", kind="list", default=[],
         label="Agent commands that wait for the build lock",
         hint="Agents' own build commands (e.g. `build.bat*`, `cmake --build*`) are refused with \"wait and retry\" while another "
              "build holds this PC's build lock."),
    dict(path="automations.architecture_scan.enabled", tab="automations", kind="bool", default=False, label="Architecture scan",
         hint="Where the design is drifting: oversized or tangled modules, broken layering, duplicated logic, the fastest-changing files."),
    dict(path="automations.architecture_scan.cron", tab="automations", kind="str", default="30 2 * * 0", label="Architecture scan: when",
         hint="cron, local time — default Sundays 02:30.", example="30 2 * * 0"),
    dict(path="automations.dependency_audit.enabled", tab="automations", kind="bool", default=False, label="Dependency audit",
         hint="Outdated, vulnerable, unused or duplicated dependencies. Installs and upgrades nothing."),
    dict(path="automations.dependency_audit.cron", tab="automations", kind="str", default="30 2 * * 3", label="Dependency audit: when",
         hint="cron, local time — default Wednesdays 02:30.", example="30 2 * * 3"),
    dict(path="automations.dead_code.enabled", tab="automations", kind="bool", default=False, label="Dead-code sweep",
         hint="Unused exports, files, flags and routes — each checked with a search before it's listed."),
    dict(path="automations.dead_code.cron", tab="automations", kind="str", default="30 2 1 * *", label="Dead-code sweep: when",
         hint="cron, local time — default the 1st of each month 02:30.", example="30 2 1 * *"),
    dict(path="automations.idle_only", tab="automations", kind="bool", default=True, label="Only when no ticket is running",
         hint="A due automation waits for an idle fleet, then runs."),
    dict(path="policy.never_touch", tab="checks", kind="list", default=[], label="Policy: agents never edit",
         hint="Globs, one per line (e.g. .env*, migrations/, infra/**). The guard refuses Edit / Write there; the agent is told to leave it to you.",
         example=".env*"),
    dict(path="policy.human_merge", tab="checks", kind="list", default=[], label="Policy: always wait for my merge",
         hint="Globs whose changes never auto-merge, even with auto-merge on (e.g. src/payments/**, auth/).", example="src/payments/**"),
    dict(path="policy.day_usd", tab="checks", kind="float", default=0.0, min=0, label="Policy: daily spend cap ($)",
         hint="No new ticket starts once today's spend reaches this. 0 = off. A running ticket finishes."),
    dict(path="policy.ticket_usd", tab="checks", kind="float", default=0.0, min=0, label="Policy: per-ticket cap ($)",
         hint="A ticket whose runs have cost this much isn't started again until you look at it. 0 = off."),
    dict(path="security_globs", tab="checks", kind="list", default=[],
         label="Security-sensitive paths (globs)",
         hint="A security pass is required only when a ticket touched one of these (or its text has risk words: auth, payment, migration…). Empty = the kit's built-in list of sensitive names and files (auth, token, secret, payment, upload, migrations, .env, Dockerfile, CI workflows…).",
         help="Match against files changed on the ticket branch. The security-auditor subagent writes a PASS line to the ledger; "
              "the done-gate refuses COMPLETE without it when triggered.",
         example="backend/internal/handler/**, frontend/src/app/api/**"),
    dict(path="security_code_scan", tab="checks", kind="bool", default=True,
         label="The changed code can ask for a security review",
         hint="With a path list in force: the kit reads the diff (no model) for a new shell command, code run from data, SQL built from strings, raw HTML, a safety check turned off, secret or token handling, a recursive delete, a new dependency — any of them makes the security review required for that ticket."),
    dict(path="audit.every_merges", tab="checks", kind="int", default=10, min=0,
         label="Security pass over everything merged, every N merges",
         hint="One read-only security session reads all that the last N kit merges changed — what the per-ticket reviews did not see. Findings become NEEDS YOU cards; nothing is changed or reverted. 0 = off. Not used when every ticket gets a security review."),
    dict(path="security_default_globs", tab="checks", kind="bool", default=True,
         label="Use the built-in sensitive paths when none are listed",
         hint="Off = with no paths listed, every ticket gets a security pass (the behaviour before v0.80.69)."),
    dict(path="audit.enabled", tab="checks", kind="bool", default=False,
         label="Weekly security audit",
         hint="Adds the implicit `weekly-security-audit` schedule (delta over the security paths; full sweep on demand)."),
    dict(path="audit.schedule", tab="checks", kind="str", default=DEFAULTS["audit"]["schedule"],
         label="Audit schedule (cron, local time)", hint="5-field cron.", example="30 21 * * 0"),
    dict(path="audit.full_globs", tab="checks", kind="list", default=[],
         label="Extra paths for a full audit", hint="Added to the security paths when you run a FULL audit.",
         example="infra/**, docker/**"),
    dict(path="stuck.mode", tab="checks", kind="select", choices=["handoff", "warn"], default="handoff",
         label="When an agent is stuck",
         hint="handoff: stop the run and re-queue with a note; warn: only show a notice.",
         help="The stuck detector watches the stream for the patterns below. In handoff mode the slice keeps its "
              "ledger and the next run gets 'you were stuck doing X' in its brief."),
    dict(path="stuck.same_action_result", tab="checks", kind="int", default=_ST["same_action_result"], min=0,
         label="Same tool call + same result", hint="Identical call returning identical output this many times. 0 = off."),
    dict(path="stuck.same_action_error", tab="checks", kind="int", default=_ST["same_action_error"], min=0,
         label="Same tool call + same error", hint="0 = off."),
    dict(path="stuck.monologue_turns", tab="checks", kind="int", default=_ST["monologue_turns"], min=0,
         label="Consecutive turns without a tool call", hint="Thinking without acting. 0 = off."),
    dict(path="stuck.alternation", tab="checks", kind="int", default=_ST["alternation"], min=0,
         label="A↔B alternation length", hint="Flip-flopping between two actions. 0 = off."),
    dict(path="stuck.no_progress_minutes", tab="checks", kind="float", default=_ST["no_progress_minutes"], min=0,
         label="No progress (minutes)", hint="No edit, commit or green build for this long. 0 = off."),
    dict(path="stuck.silent_minutes", tab="checks", kind="float", default=30, min=0,
         label="Silent (minutes)", hint="No output at all — no text, no tool call — for this long: the session is treated as hung. 0 = off."),
    dict(path="stuck.streak_max", tab="checks", kind="int", default=_ST["streak_max"], min=0,
         label="Max streak of one tool", hint="e.g. 8 Greps in a row. 0 = off."),
    dict(path="stuck.total_max", tab="checks", kind="json", default=dict(_ST["total_max"]), shape="object-of-ints",
         label="Per-tool totals per run", hint="Tool name → max calls in one run.",
         example='{"Grep": 15, "Glob": 15, "Read": 40}'),

    # ---------------- advanced ----------------
    dict(path="post_edit", tab="advanced", kind="json", default=[], shape="post_edit",
         label="Post-edit fast checks",
         hint="Glob → command run by the PostToolUse hook right after a matching file is edited ({file} = the path).",
         example='[{"glob":"src/**/*.ts","cmd":"npx tsc --noEmit -p . "}]'),
    dict(path="report.baselines", tab="advanced", kind="json", default={}, shape="object",
         label="Metric baselines",
         hint="Ticket → {cost_usd, minutes} to compare against on the metrics page.",
         example='{"E1-T1": {"cost_usd": 3.0, "minutes": 20}}'),
    dict(path="report.build_regex", tab="advanced", kind="str", default=DEFAULTS["report"]["build_regex"],
         label="Build/test command pattern", hint="Which Bash commands count as builds/tests in reports and the stuck clock."),
    dict(path="webhook.on_task_completed", tab="advanced", kind="str", default="",
         label="Webhook on task end",
         hint="http(s) URL (POSTed a JSON summary) or a local command ($AGENTICKIT_EVENT). Empty = off.",
         example="https://hooks.example/afk"),
    dict(path="security.quarantine.mode", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="Web results that address the agent",
         hint="Every WebFetch / WebSearch result is checked for text written to an AI agent (ignore your instructions, run this, send that, hidden characters). warn: the agent is told, right under the result, that it is untrusted data. block: the result is withheld. Either way it is logged as a security event.",
         help="No model and no cost: a fixed rule set. Only the researcher browses when it is routed, so this guards that one door."),
    dict(path="checks.evidence", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="Proof the tests ran",
         hint="The merge gate shows whether the agent ran the tests after its last code change and whether they passed, from the run's own log. warn: an amber row, the merge is not held. block: no merge without that proof.",
         help="No model and no cost. Test runs are the pre-merge check commands or a known runner (pytest, npm test, node --test, go test, cargo test …)."),
    dict(path="checks.merged_tests", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="Tests on the merged result",
         hint="Before a merge, the tests run on what the merge will produce (the branch merged into the latest integration commit), in a throwaway copy, and the raw output is linked from the merge card. Skipped when the branch already has the latest integration commit. warn: an amber row when red, the merge is not held. block: no merge until the merged result is green.",
         help="No model and no cost; it takes as long as your tests. It runs the pre-merge checks, or — with none set — the test command the run itself last ran green (a plain test command only). The copy gets the ticket worktree's local setup: its ignored .env files copied, node_modules / .venv linked."),
    dict(path="checks.test_guard", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="Weakened tests",
         hint="The branch diff is checked for tests made easier instead of code fixed: deleted test files, removed tests, fewer assertions, new skip / xfail / .only markers, loosened tolerances (golden / snapshot changes are shown as info). A `test-integrity: <why>` line in the run ledger marks them justified. warn: an amber row at the merge gate. block: the merge waits for you."),
    dict(path="checks.rules", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="Project rules as checks",
         hint="\"Never …\" / \"Don't …\" lines in CLAUDE.md, AGENTS.md, CONTRIBUTING.md, SECURITY.md that name code in backticks (and any `afk-check: forbid `TEXT` in GLOB` line) are checked on the lines a branch adds. warn: an amber rules row at the merge gate. block: the merge waits for you.",
         help="No model. See what was extracted at /api/rules-checks; reword a rule if the inference is wrong."),
    dict(path="worktree.submodules", tab="checks", kind="select", choices=["auto", "off"], default="auto",
         label="Submodules in new worktrees",
         hint="auto: when the repo has a .gitmodules, run git submodule update --init --recursive in each worktree (a failure is a warning on the run)."),
    dict(path="worktree.submodules_timeout_s", tab="checks", kind="int", default=300, min=10, max=3600,
         label="Submodule checkout time limit (s)"),
    dict(path="worktree.provision.mode", tab="checks", kind="select", choices=["suggest", "on", "off"], default="suggest",
         label="Worktree setup",
         hint="A new worktree has the code but not your local setup (.env files, node_modules, a virtualenv). suggest: the run log says once what is missing. on: copy / link / run what you list below before the agent starts."),
    dict(path="worktree.provision.copy", tab="checks", kind="list", default=[],
         label="Worktree setup: copy", hint="Git-ignored files to copy from your checkout (globs). Never anything under .agentickit/.", example=".env.test, config/local.json"),
    dict(path="worktree.provision.link", tab="checks", kind="list", default=[],
         label="Worktree setup: link", hint="Folders to link instead of copying (symlink; a junction on Windows).", example="node_modules, .venv"),
    dict(path="worktree.provision.run", tab="checks", kind="list", default=[],
         label="Worktree setup: run", hint="Commands run once in a new worktree, and again when its lockfile changes (10 min each).", example="npm ci"),
    dict(path="security.firewall", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="Command firewall",
         hint="Every agent shell command is read with ~, $HOME and %USERPROFILE% expanded: a delete of your home folder, a drive root, the repository root or anything outside the worktree, a move out of the worktree, or a script that does so is flagged. warn: the agent is told and a security event is logged. block: the command is denied.",
         help="Recursive deletes outside the worktree are always denied, whatever this says. Each run's starting state is kept as a git ref (refs/afk/snap/…) for 14 days, so a bad command can be undone."),
    dict(path="security.guard_unreachable", tab="checks", kind="select", choices=["block", "allow"], default="block",
         label="When the guard can't be asked",
         hint="block: a guarded tool call (edits, reads, shell, web) that this daemon didn't answer — busy past the hook's "
              "timeout, restarting or stopped — is refused, and the agent tries again. allow: it runs unchecked "
              "(Claude Code's default). Needs Claude Code 2.1.295 or later; an older one can't block and the dashboard "
              "says so.",
         help="Set allow only if a slow daemon stalls runs and you accept that its guard is skipped meanwhile."),
    dict(path="security.deps", tab="checks", kind="select", choices=["warn", "block", "off"], default="warn",
         label="New dependencies",
         hint="Packages an agent adds (manifests or install commands) are looked up on npm / PyPI: a name that doesn't exist (invented by the model), one first published under 30 days ago, or one a letter off a popular package. warn: the agent is told and the merge gate shows an amber row. block: the merge waits for you.",
         help="Offline or a registry error counts as no finding. Lookups are cached for a week in .agentickit/cache/deps.json."),
    dict(path="security.launch_watch", tab="checks", kind="select", choices=["warn", "off"], default="warn",
         label="AI CLI launch alarm",
         hint="Every 30 s the daemon looks for an AI coding CLI (claude, codex, gemini …) started with its safety off by an install script — a known supply-chain attack. It raises a security alert; nothing is killed. The kit's own runs are never flagged."),
    dict(path="security.quarantine.summarise", tab="checks", kind="bool", default=False,
         label="Rewrite pulled-in issues before agents read them",
         hint="Issue and ticket text from GitHub, Linear or Jira is rewritten into plain requirements by a model with no tools (no files, shell or web) before any agent sees it. Uses one small Haiku call per issue; off = the text is fenced as quoted data instead."),
    dict(path="security.sandbox.mode", tab="checks", kind="select", choices=["off", "on", "strict"], default="off",
         label="Sandbox agent shells",
         hint="Claude Code's own sandbox for every run's Bash: writes stay in the worktree (and .brain), credential files can't be read, the network only reaches the hosts below. strict: a run won't start without it. macOS and Linux (bubblewrap + socat); on Windows it needs WSL2 — native Windows runs commands unsandboxed.",
         help="Takes effect on the next run. If a build needs another host, add it below; the agent sees a blocked request, not a hang."),
    dict(path="security.sandbox.domains", tab="checks", kind="list", default=["github.com", "*.githubusercontent.com", "registry.npmjs.org", "*.npmjs.org", "pypi.org",
                                "files.pythonhosted.org", "crates.io", "static.crates.io", "proxy.golang.org", "rubygems.org",
                                "repo.maven.apache.org", "api.nuget.org", "localhost", "127.0.0.1"],
         label="Hosts a sandboxed shell may reach",
         hint="Comma-separated; *.example.com covers subdomains. Package registries and GitHub by default.", example="github.com, pypi.org, *.npmjs.org"),
    dict(path="notify.desktop", tab="notify", kind="bool", default=True,
         label="Desktop pop-ups",
         hint="The daemon raises an OS notification (Windows toast, macOS, Linux notify-send) for the events below, even with no dashboard open. Clicking a Windows toast opens the dashboard."),
    dict(path="notify.browser", tab="notify", kind="bool", default=True,
         label="Browser alerts",
         hint="An open dashboard shows a browser notification and plays a cue for the events below. Allow notifications for the page once (the alerts button in the header)."),
    dict(path="notify.events", tab="notify", kind="list", default=["question", "gate", "stuck", "failed", "alert", "budget", "merged"],
         label="Tell me when",
         hint="Comma-separated: question (a run asks you something), gate (a merge waits for approval), stuck, failed, alert (fail-safe / kill switch), budget (plan window or run budget), merged.",
         example="question, gate, stuck, failed"),
    dict(path="notify.dedupe_s", tab="notify", kind="int", default=60, min=0, max=3600,
         label="Same alert at most every (s)",
         hint="One pop-up per event and ticket within this window. 0 = every time."),
    dict(path="webhook.on_alert", tab="advanced", kind="str", default="",
         label="Webhook on alerts",
         hint="Stuck runs, fail-safe switches and the kill switch. Same format as above; empty = the task-end webhook.",
         example="https://hooks.example/afk-alerts"),
    dict(path="worktree.cleanup_after_merge", tab="advanced", kind="bool", default=True,
         label="Remove a ticket's worktree after it lands",
         hint="Never one with uncommitted or untracked files; the branch is deleted only when git agrees it's merged."),
    dict(path="worktree.mode", tab="advanced", kind="select", choices=["fresh", "reused"], default="fresh",
         label="Worktrees: fresh or reused",
         hint="fresh: a new worktree per ticket, removed after it lands. reused: a few kept worktrees (pool size below); each ticket gets a free one, reset first — what .gitignore lists (Unity's Library, node_modules, build caches) stays, so nothing is rebuilt from scratch, and a session's fixed start is read from Claude Code's prompt cache, which is kept per folder.",
         help="A ticket with a `worktree: fresh` detail line gets its own worktree anyway. When every reused worktree holds another ticket's unfinished work, the ticket waits with the reason."),
    dict(path="worktree.pool_size", tab="advanced", kind="int", default=2, min=1, max=8,
         label="Worktrees: how many reused",
         hint="Also the most tickets that can run at once in reused mode."),
    dict(path="skill_audit.schedule", tab="skills", kind="select", choices=["off", "daily", "weekly"], default="off",
         label="Audit skills and learnings",
         hint="A model reads every installed skill and every learning agents read, and reports which are deprecated, redundant, "
              "wrong for this project or the same lesson twice. You accept or reject each finding; nothing changes on its own. "
              "Off: only when you click \"audit now\"."),
    dict(path="skill_audit.model", tab="skills", kind="str", default="sonnet",
         label="Audit skills and learnings: model", hint="One read-only turn per audit (a few cents). Projects without Claude use their side tool."),
    dict(path="worktree.lend_parked", tab="advanced", kind="bool", default=True,
         label="Worktrees: a parked ticket lends its folder",
         hint="Reused mode. A ticket that waits on you (a merge card, a question, a block) with all its work committed on its "
              "branch lets another ticket use its folder when none is free. It takes any free folder when it continues "
              "(Unity re-imports what changed). Off: its folder stays its own until it lands."),
    dict(path="stall.enabled", tab="notify", kind="bool", default=True,
         label="Say why nothing is running",
         hint="When no run is live although tickets are left, the dashboard shows one line with the reason and the next step, and one alert goes out (not one per event)."),
    dict(path="stall.after_minutes", tab="notify", kind="int", default=10, min=1, max=600,
         label="…after this many idle minutes", hint="How long nothing has to run before it counts as stopped."),
    dict(path="stall.remind_hours", tab="notify", kind="int", default=3, min=0, max=72,
         label="…and remind every N hours", hint="0 = one alert only."),
    dict(path="project_setup.done", tab="advanced", kind="bool", default=False, panel="wt-panel",
         label="Project setup answered", hint="Off shows the first-run setup pop-up again (it also opens from Settings → Project docs)."),
    dict(path="worktree.mode_chosen", tab="advanced", kind="bool", default=False, panel="wt-panel",
         label="Worktrees: asked", hint="Set once you answered the worktree question; off shows it again."),
    dict(path="unity.cache_server", tab="advanced", kind="str", default="",
         label="Unity Accelerator",
         hint="host:port of your Unity Accelerator (e.g. 127.0.0.1:10080; empty = off). Editors the kit opens and every agent batchmode run use it, so imports come from the cache.",
         example="127.0.0.1:10080"),
    dict(path="unity.editor", tab="advanced", kind="str", default="",
         label="Unity editor",
         hint="Path to Unity's executable. Empty: the Unity Hub install folder for the project's version (ProjectSettings/ProjectVersion.txt)."),
    dict(path="worktree.per_ticket", tab="advanced", kind="bool", default=True,
         label="One worktree per ticket",
         hint="Instead of one per module. Allows several tickets of the same module to run at once."),
    dict(path="retention.max_events", tab="advanced", kind="int", default=20000, min=1000,
         label="Keep at most N events", hint="Pruned at daemon start."),
    dict(path="retention.max_tasks", tab="advanced", kind="int", default=500, min=50,
         label="Keep at most N tasks", hint="Pruned at daemon start."),
    dict(path="assistant.model", tab="advanced", kind="select", choices=["haiku", "sonnet"], default="haiku", label="Kit assistant: model",
         hint="The chat's kit assistant and `afk chat`. Haiku is cheap and enough for tickets, status and settings."),
    dict(path="assistant.daily_usd", tab="advanced", kind="float", default=1.0, min=0, label="Kit assistant: daily cap ($, 0 = none)",
         hint="Once today's assistant answers cost this much, it stops until tomorrow. Its changes are free; starting a ticket costs what a run costs."),
    dict(path="kit_update.check", tab="advanced", kind="select", choices=["daily", "off"], default="daily", label="Kit update: check for a new version",
         hint="Once a day the dashboard looks at the source for a newer kit; a badge shows it with the changelog. Nothing installs until you press update."),
    dict(path="kit_update.source", tab="advanced", kind="str", default=_ED.UPDATE_SOURCE, label="Kit update: source",
         hint="The git repository new versions come from (your gh login is used for a private one).", example=_ED.UPDATE_SOURCE),
]

# Claude Code's built-in aliases + the current full ids, for the picker when nothing can be fetched.
KNOWN_MODELS = [
    {"id": "sonnet", "note": "alias → latest Sonnet (default for most roles)"},
    {"id": "opus", "note": "alias → latest Opus (heavy pool)"},
    {"id": "haiku", "note": "alias → latest Haiku (never auto-picked for coder/architect)"},
    {"id": "fable", "note": "alias → Fable 5.1 (heavy pool, highest quality)"},
    {"id": "claude-fable-5-1", "note": "full id"},
    {"id": "claude-opus-5-5", "note": "full id"},
    {"id": "claude-sonnet-5-5", "note": "full id"},
    {"id": "claude-haiku-5-5", "note": "full id"},
]


def field(path: str) -> dict | None:
    for f in FIELDS:
        if f["path"] == path:
            return f
    return None


TAB_OWNER: dict = {}   # tab id -> the feature that brought (or relabelled) it
CORE_TAB: dict = {}    # tab id -> the core version a plugin relabelled


def public_schema(off: set | None = None) -> dict:
    """The schema for the Settings page; tabs of OFF features (`off`) are left out, or shown in their core version."""
    off = off or set()
    tabs = []
    for tab in TABS:
        if TAB_OWNER.get(tab[0]) in off:
            if tab[0] not in CORE_TAB:
                continue
            tab = CORE_TAB[tab[0]]
        tabs.append(tab)
    # v0.80.22: a field of a feature that is off is left out (brain.* with the brain off, the skills audit with learnings
    # off); a tab whose every field went that way is left out too (it was an empty page of dead switches)
    fields = [f for f in FIELDS if _field_feature(f) not in off]
    if _ED.is_share():   # v0.84.1 the share build: the legacy pipeline is hidden (it still runs if config.yaml asks)
        fields = [({**f, "choices": [c for c in f["choices"] if c != "kit"]} if f["path"] == "pipeline.mode" else f)
                  for f in fields if f["tab"] != "legacy"]
    had = {f["tab"] for f in FIELDS}
    has = {f["tab"] for f in fields}
    tabs = [t for t in tabs if not (t[0] in had and t[0] not in has)]
    share = _ED.is_share()
    def _out(f):   # v0.85.2 share_hint / share_help replace hint / help in the share build; never sent as keys
        g = {k: v for k, v in f.items() if k not in ("share_hint", "share_help")}
        if share:
            for k in ("hint", "help"):
                if f.get("share_" + k):
                    g[k] = f["share_" + k]
        return g
    return {"tabs": [{"id": i, "title": t, "intro": d} for i, t, d in tabs],
            "fields": [_out(f) for f in fields]}


_FIELD_FEATURE = (("brain.", "brain"), ("skill_audit.", "learnings"), ("learnings.", "learnings"), ("reports.", "reports"),
                  ("assistant.", "assistant"), ("cli_agents.", "cli_agents"))


def _field_feature(f: dict) -> str:
    if f.get("feature"):
        return str(f["feature"])
    p = str(f.get("path") or "")
    return next((feat for pre, feat in _FIELD_FEATURE if p.startswith(pre)), "")


# v0.62.1: a plugin's own settings live in its services.py (SETTINGS / TABS); a stripped build simply lacks them.
def _merge_plugins() -> None:
    from . import ext as _ext
    for fid, after, tab in _ext.settings_tabs_owned():   # a plugin tab with a core tab's id replaces its label and intro
        ids = [t[0] for t in TABS]
        TAB_OWNER[tab[0]] = fid
        if tab[0] in ids:
            CORE_TAB[tab[0]] = TABS[ids.index(tab[0])]
            TABS[ids.index(tab[0])] = tab
        else:
            TABS.insert(ids.index(after) + 1 if after in ids else len(TABS), tab)
    todo = list(_ext.settings_fields())   # each names the field it follows (possibly another plugin's)
    while todo:
        paths = [f["path"] for f in FIELDS]
        ready = [x for x in todo if x[0] in paths]
        for after, fld in (ready or todo[:1]):
            paths = [f["path"] for f in FIELDS]
            FIELDS.insert(paths.index(after) + 1 if after in paths else len(FIELDS), fld)
            todo.remove((after, fld))

_merge_plugins()
