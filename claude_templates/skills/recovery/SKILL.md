---
name: recovery
description: What to do when a run or the daemon stops unexpectedly — a usage-limit stop, an infra error, a dead daemon, or a closed CLI. Use to identify the stop cause and resume safely.
---
# Recovery — when everything stops (UPGRADES §57)

Every kit that auto-runs tasks needs a written "what to do when everything stops" page, and
it should live where both the supervisor and the agents look first. This is the generic
recipe; fill in the project's integration branch, toolchain and paths.

## 1. Identify the stop cause
- **Usage limit** — `claude exited 1`, an HTTP 429, or "you've hit your session limit · resets
  <time>". The kit marks the run PAUSED (not failed) and writes `.agentickit/limit_state.json`
  with a resume brief. **Wait out the reset** before retrying.
- **Infra** — connection reset / timeout / TLS. Retry once; if it persists, it is not your run.
- **Dead daemon / closed CLI** — the dashboard is unreachable; the run state is still on disk.

## 2. Resume order (least destructive first)
1. Read `.agentickit/limit_state.json` and the auto-continue state — do NOT start new work while
   a limit pause is unreset (auto-continue holds as `waiting_limit`).
2. Check the worktree for salvageable uncommitted work (`git status`) — **never blind
   `git stash pop`**.
3. Check repo state (`git log -5`, the integration branch) and the ticket's slice state
   (`.agentickit/slice_state/<ticket>.json`) and ledger.
4. Resume: `POST /api/auto-continue/resume`, or `POST /api/tasks/<id>/retry`, or re-run the
   ticket (its RESULT/handoff state and the resume brief carry the context forward).

## 3. Restart the daemon when idle
Start it **detached** (not as a child of a shell job). Confirm idle first: `/api/ping`
`live_runs == 0`, `/api/fleet` and `/api/gates` both exactly `[]` (compare the RAW text — an
empty JSON array can deserialize to a 1-element list and falsely read as "not idle").

## Never do
- Retry before a usage-limit reset. Blind `git stash pop`. Start a parallel run on a ticket
  that already has a live run. Edit BACKLOG.md by hand (the kit owns it).
