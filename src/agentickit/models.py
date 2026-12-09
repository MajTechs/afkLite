"""Core data models."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


# --- Agent configuration (loaded from YAML) ---

class HandoffRule(BaseModel):
    """One branch of an on_complete decision."""
    when: str = "default"          # "default" or a simple expression over the output
    to: str | None = None           # next agent name; None = end of pipeline
    mode: Literal["auto", "manual"] = "manual"
    reason: str | None = None


class AgentConfig(BaseModel):
    name: str
    description: str = ""
    kind: Literal["specialist", "supervisor"] = "specialist"
    gated: bool = False                          # require human approval before this agent runs
    parallel_safe: bool = False                  # safe to fan out concurrently (read-only agents)
    pregate: str = ""                            # shell cmd run BEFORE the LLM; nonzero exit skips the LLM
    backend: Literal["claude", "ollama", "auto"] = "auto"
    model: str | None = None                   # e.g. "sonnet", "llama3.1:8b"
    tools: list[str] = Field(default_factory=list)
    system_prompt: str
    on_complete: list[HandoffRule] = Field(default_factory=list)
    timeout_seconds: int = 600


# --- Task & execution state ---

class TaskStatus(str, Enum):
    pending = "pending"
    running = "running"
    awaiting_approval = "awaiting_approval"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


class Task(BaseModel):
    id: str = Field(default_factory=_new_id)
    created_at: str = Field(default_factory=_now)
    title: str
    initial_agent: str
    initial_prompt: str
    status: TaskStatus = TaskStatus.pending
    module: str | None = None
    current_agent: str | None = None
    pending_handoff: dict[str, Any] | None = None   # {from, to, mode, summary}
    artifacts: dict[str, Any] = Field(default_factory=dict)  # shared scratchpad


# --- Event log ---

class EventType(str, Enum):
    task_created = "task.created"
    agent_started = "agent.started"
    agent_thought = "agent.thought"
    tool_called = "agent.tool_called"
    tool_result = "agent.tool_result"
    agent_completed = "agent.completed"
    agent_failed = "agent.failed"
    handoff_requested = "handoff.requested"
    handoff_approved = "handoff.approved"
    handoff_rejected = "handoff.rejected"
    supervisor_decision = "supervisor.decision"
    backlog_updated = "backlog.updated"
    escalation_raised = "escalation.raised"
    escalation_answered = "escalation.answered"
    budget_exceeded = "budget.exceeded"
    pregate_failed = "pregate.failed"
    report_written = "report.written"
    report_summarized = "report.summarized"
    task_completed = "task.completed"
    task_failed = "task.failed"
    task_cancelled = "task.cancelled"
    queue_paused = "queue.paused"
    queue_resumed = "queue.resumed"
    queue_stalled = "queue.stalled"            # v0.80.15: nothing runs although tickets are left — the cause and the next step
    queue_moving = "queue.moving"              # …and running again
    usage_recorded = "usage.recorded"
    plan_alert = "plan.alert"
    # v0.17 hooks adapter (Claude Code hooks → daemon)
    hook_session = "hook.session"          # SessionStart/End: session_id, transcript_path, model
    context_compact = "context.compact"    # PreCompact (phase=pre) / PostCompact (phase=post, costed later)
    agent_spawned = "agent.spawned"        # SubagentStart / SubagentStop with agent_id ↔ agent_type
    agent_tool_failed = "agent.tool_failed"
    run_notification = "run.notification"  # idle / permission prompts
    hook_permission = "hook.permission"    # PermissionRequest raised as a NEEDS YOU card
    guard_blocked = "guard.blocked"        # a PreToolUse guard rail denied a tool call
    agent_task = "agent.task"              # Claude Code TaskCreated / TaskCompleted
    librarian_pass = "librarian.pass"            # v0.20 (#11)
    router_decided = "router.decided"            # v0.21: tier · effort · source for a run (+ shadow suggestion)
    decision_superseded = "decision.superseded"   # v0.20 (#10)
    decision_reopened = "decision.reopened"
    brain_write = "brain.write"            # v0.27: the kit wrote a brain note (learnings), path relative to .brain/
    worker_report = "worker.report"          # v0.25: an agent's checkpoint / needs-input / stuck / done
    failsafe_switched = "failsafe.switched"  # v0.24: runs moved to the fallback endpoint or back (task_id="failsafe")
    killswitch = "killswitch.fired"          # v0.24: everything stopped by hand (task_id="killswitch")
    run_diagnosis = "run.diagnosis"       # v0.24: Sonnet diagnosis of a bad run (path, root, next)
    skills_updates = "skills.updates"     # v0.24: upstream skill updates found (task_id="skills")
    context_guard = "context.guard"      # v0.23: a subagent's prompt crossed router.context_guard (default 80k)
    run_summary = "run.summary"          # v0.18: a local-model one-liner for the fleet card
    stage_usage = "stage.usage"            # v0.81.0: one stage call — tokens, its own cost, turns, seconds, effort, advisor calls
    agent_turn = "agent.turn"              # v0.18: one assistant message's usage (model, in/cr/cw/out) for the trace          # v0.17: a plan window crossed alert/red/pause, or reset (task_id="plan")
    # Merge coordinator (UPGRADES §37), task_id="gate"
    merge_auto_approved = "merge.auto_approved"
    merge_fallback = "merge.fallback"
    merge_busy = "merge.busy"
    merge_busy_retried = "merge.busy_retried"
    merge_passed = "merge.passed"
    merge_abandoned = "merge.abandoned"
    merge_completed = "merge.completed"
    merge_verify = "merge.verify"
    merge_auto_paused = "merge.auto_paused"
    merge_auto_resumed = "merge.auto_resumed"
    merge_settings = "merge.settings"
    # Auto-continue (UPGRADES §39)
    auto_continue_started = "auto_continue.started"
    auto_continue_stopped = "auto_continue.stopped"
    auto_continue_waiting = "auto_continue.waiting"
    auto_continue_resumed = "auto_continue.resumed"
    auto_continue_settings = "auto_continue.settings"
    # Redesign (UPGRADES §43-§51). Roll these back together with the daemon code, or
    # delete the matching rows from events.db, if downgrading the daemon.
    run_result = "run.result"                 # §44 post-run outcome
    done_gate_decision = "done_gate.decision"  # §43
    run_stuck = "run.stuck"                    # §46
    checks_started = "checks.started"          # §49
    checks_finished = "checks.finished"        # §49
    merge_kit = "merge.kit"                    # §49 kit merge
    needs_human_raised = "needs_human.raised"  # §47
    needs_human_answered = "needs_human.answered"  # §47
    security_triggered = "security.triggered"  # §51
    audit_started = "audit.started"            # §51
    audit_finished = "audit.finished"          # §51


class Event(BaseModel):
    id: int | None = None           # assigned by EventLog on append
    ts: str = Field(default_factory=_now)
    task_id: str
    agent: str | None = None
    type: EventType
    data: dict[str, Any] = Field(default_factory=dict)


class AgentResult(BaseModel):
    """What a backend returns after running an agent."""
    output: str
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    raw: dict[str, Any] | None = None
    error: str | None = None
