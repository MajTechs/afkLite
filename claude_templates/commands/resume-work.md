---
description: Resume work from the last session — recover state, reconcile AgenticKit tasks, report, wait for go
allowed-tools: Bash(curl:*), Bash(git:*)
---

# /resume-work — session resume

Resume work in THIS repo from wherever the last session left off — whether tasks
completed, failed, or are still running. Follow every step in order.
**Never interfere with live runs** — no stop/retry/kill without the user's explicit
approval in THIS conversation.

Optional argument `$ARGUMENTS`: a ticket id (e.g. `E1-T2`) to start right after the
report — otherwise report and wait for go.

## Step 0 — Locate state
1. Read `.brain/PROGRESS.md` (and `.brain/STATE.md` if present) — the snapshot + next action.
2. `git log --oneline -8` and `git status` — confirm the branch and any uncommitted work.
3. Read the last 2 entries of `.brain/supervisor-notes.md` for lessons relevant to the next ticket.

## Step 1 — Daemon + task recovery
1. Probe the daemon: `curl -s http://127.0.0.1:7777/api/ping` (short timeout).
   - **Daemon down:** report it; do not start it yourself unless the user asks. If they
     ask, start `afk up` from the repo root (background), and never restart while a
     live run would be killed.
2. `curl -s http://127.0.0.1:7777/api/tasks` — statuses are plain strings
   (`running`/`completed`/`failed`/`cancelled`/`awaiting_approval`/`pending`).
3. Classify every task since the last session:
   - `running` → still live; do NOT touch. Confirm it's real via `curl -s http://127.0.0.1:7777/api/fleet`
     (a fleet card = a live subprocess). A `running` row with no fleet card and no recent
     event movement is **stale**.
   - `completed` → verify the merge actually landed: `git log --oneline --grep="<TICKET>"`.
   - `failed`/`cancelled` → pull the task's last ~15 events
     (`curl -s http://127.0.0.1:7777/api/tasks/<id>`) and summarize the cause. Do NOT auto-retry.
4. **Stale `running` rows** (no fleet card, no event movement): settle with
   `curl -X POST http://127.0.0.1:7777/api/tasks/<id>/stop` — safe (it only settles
   persisted state; a genuinely live task 409s or kills a real orphan). Report each.

## Step 2 — Board truth
1. `curl -s http://127.0.0.1:7777/api/backlog` — ticket statuses per BACKLOG.md.
2. Reconcile with any external surface you keep (an Obsidian vault, a tracker): if the
   board moved past it (merged tickets missing), sync them. Skip if you keep none.

## Step 3 — Report, then wait
One screen, in this order: (1) where we left off, (2) task outcomes since then — status,
merge commit or failure cause, (3) any board/surface drift you synced, (4) next up — the
highest-priority `todo` whose deps are all `done`, with deps noted, (5) anything odd
(daemon restarts, stale rows settled, pending gates via `curl -s http://127.0.0.1:7777/api/gates`,
uncommitted changes that matter).

**Then STOP and wait for the user's go.** Do not start any ticket autonomously. If the user
says "start <ID>" (or this command was invoked with a ticket id in `$ARGUMENTS`), start it
the way the dashboard does. Write the JSON to a temp file first (avoids shell-quoting bugs),
then POST:

```bash
cat > /tmp/af-start.json << 'EOF'
{
  "title": "<ID>: <title verbatim from BACKLOG>",
  "prompt": "Work ONLY ticket <ID> — <title>.\nFollow the acceptance criteria and the board conventions. Do not pick any other ticket.",
  "module": "<module field from BACKLOG, or delete this line>",
  "native": true
}
EOF
curl -X POST http://127.0.0.1:7777/api/tasks -H "Content-Type: application/json" --data-binary @/tmp/af-start.json
```

Before starting: deps all `done` on the board, and no live task titled `<ID>:` already
(the server rejects duplicates with 409, but check first). After starting: confirm it shows
in `/api/fleet` within ~30s and report the task id.

## Standing constraints
- Never stop/retry/kill a live task without explicit approval in this conversation.
- Commit only when the user asks.
- The merge gate still applies — git-agent merges pause for dashboard approval.
