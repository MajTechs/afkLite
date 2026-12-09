"""Cadence — scheduled tasks from .agentickit/schedules.yaml + the implicit weekly security
audit (UPGRADES §51).

schedules.yaml entries:
  - name: nightly-sweep
    cron: "0 3 * * *"
    agent: supervisor            # optional role hint (v0.21.1: every schedule runs natively)
    prompt: "..."
    enabled: true
  # or a native schedule:
  - name: weekly-security-audit
    cron: "30 21 * * 0"
    native: true
    local: true                  # evaluate cron in the machine's local zone
    kind: security-audit

When `audit.enabled` is set in config.yaml, a `weekly-security-audit` schedule is synthesized
implicitly (native, local, kind security-audit) even without a schedules.yaml entry.

The daemon polls every 30s. Every schedule fires through the injected `start_native` callable
(v0.21.1: the LangGraph runner is gone; a schedule without `native: true` runs natively with its
`agent` named as the role in the prompt).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml
from croniter import croniter
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard


class Scheduler:
    def __init__(self, orchestrator, workdir: Path):
        self.orch = orchestrator
        self.workdir = workdir
        self.schedules_path = workdir / ".agentickit" / "schedules.yaml"
        self.state_path = workdir / ".agentickit" / "schedules.state.json"
        self._task: asyncio.Task | None = None
        self._state: dict[str, str] = {}   # name -> last_fired iso
        self.start_native = None            # set by the daemon: callable(title, prompt, **kw) -> task
        self.log = None                     # set by the daemon (EventLog)
        self.is_busy = None                 # v0.47: set by the daemon — () -> bool, any live run

    def start(self) -> None:
        self._load_state()
        self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task:
            self._task.cancel()

    def _load_state(self) -> None:
        if self.state_path.exists():
            try:
                self._state = json.loads(self.state_path.read_text())
            except Exception:
                self._state = {}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self._state, indent=2))

    # --- schedule list (file + implicit audit) ---
    def load_schedules(self, include_disabled: bool = False) -> list[dict]:
        out: list[dict] = []
        if self.schedules_path.exists():
            try:
                raw = yaml.safe_load(self.schedules_path.read_text()) or []
                for s in raw:
                    if isinstance(s, dict) and (include_disabled or s.get("enabled", True)):
                        out.append(dict(s))
            except Exception as e:
                print(f"[scheduler] bad schedules.yaml: {e}")
        # implicit weekly security audit (§51)
        try:
            from .config_file import security_settings
            a = security_settings(self.workdir)["audit"]
        except Exception:
            a = {"enabled": False}
        if not any(s.get("name") == "weekly-security-audit" for s in out):
            if a.get("enabled") or include_disabled:
                out.append({"name": "weekly-security-audit", "cron": a.get("schedule", "30 21 * * 0"),
                            "native": True, "local": True, "kind": "security-audit",
                            "enabled": bool(a.get("enabled"))})
        try:   # v0.47 idle automations (automations.py), opt-in in settings
            from .automations import schedules as _auto_sched
            have = {s.get("name") for s in out}
            out += [a for a in _auto_sched(self.workdir, include_disabled) if a["name"] not in have]
        except Exception as e:
            print(f"[scheduler] automations skipped: {e}")
        if not include_disabled:
            out = [s for s in out if s.get("enabled", True)]
        return out

    def get_schedule(self, name: str) -> dict | None:
        for s in self.load_schedules(include_disabled=True):
            if s.get("name") == name:
                return s
        return None

    def _cron_now(self, sched: dict) -> datetime:
        """Current time in the schedule's zone (local when local:true, else UTC)."""
        if sched.get("local"):
            return datetime.now()   # naive local
        return datetime.now(timezone.utc)

    async def _loop(self) -> None:
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[scheduler] tick error: {e}")
            await asyncio.sleep(30)

    async def _tick(self) -> None:
        if self.orch.config.get("queue", {}).get("paused"):
            return
        for sched in self.load_schedules():
            name = sched.get("name")
            cron = sched.get("cron")
            if not (name and cron):
                continue
            now = self._cron_now(sched)
            last_iso = self._state.get(name)
            if last_iso is None:
                self._state[name] = now.isoformat()
                self._save_state()
                continue
            try:
                base = datetime.fromisoformat(last_iso)
                nxt = croniter(cron, base).get_next(datetime)
            except Exception as e:
                print(f"[scheduler] bad cron for {name}: {e}")
                continue
            if nxt <= now:
                if sched.get("idle_only") and self.is_busy is not None and self.is_busy():
                    continue   # v0.47: an idle automation waits until no ticket is running (state untouched: it stays due)
                self._state[name] = now.isoformat()
                self._save_state()
                await self.fire(sched)

    # --- build + fire ---
    def _build(self, sched: dict, full: bool = False) -> dict:
        """Return {title, prompt, native, module, model, kind, artifacts} for a schedule."""
        name = sched.get("name", "scheduled")
        kind = sched.get("kind", "")
        if kind == "security-audit" or name == "weekly-security-audit":
            return self._build_audit(sched, full)
        if kind.startswith("automation:"):
            from .automations import build as _ab
            return _ab(self.workdir, kind.split(":", 1)[1], sched.get("model") or "")
        return {"title": f"[scheduled] {name}", "prompt": sched.get("prompt") or f"Scheduled run: {name}",
                "native": bool(sched.get("native")), "module": sched.get("module"),
                "model": sched.get("model"), "kind": kind, "artifacts": {}}

    def _build_audit(self, sched: dict, full: bool) -> dict:
        from . import security
        from .config_file import git_policy, security_settings
        sec = security_settings(self.workdir)
        audit = sec["audit"]
        globs = sec["security_globs"]
        from .branches import integration_branch as _ib
        integration = git_policy(self.workdir)["integration_branch"] or _ib(self.workdir)
        state = self._audit_state(audit)
        last_commit = state.get("last_commit") or security.default_last_commit(self.workdir, integration)
        import subprocess
        head = ""
        try:
            r = _bounded(["git", "-C", str(self.workdir), "rev-parse", integration],
                               capture_output=True, text=True, timeout=10)
            head = r.stdout.strip() if r.returncode == 0 else ""
        except Exception:
            pass
        date = datetime.now().strftime("%Y-%m-%d")
        sweep = bool(sched.get("sweep"))          # v0.80.73 the pass after every N kit merges: everything they changed
        tag = f"-pass-{head[:7]}" if sweep and head else ""
        prompt = security.audit_prompt(self.workdir, audit, globs, integration, full, last_commit, sweep=sweep, tag=tag)
        date += tag
        files_total = len(security.changed_paths(self.workdir, last_commit or integration, head or "HEAD")) \
            if not full else 0
        return {"title": (f"security pass over the last merges {date}" if sweep else f"weekly-security-audit {date}"), "prompt": prompt,
                "native": True, "module": None, "model": None,   # v0.22: was the ROLE name passed as --model
                "kind": "security-audit",
                "artifacts": {"kind": "security-audit",
                              "audit": {"date": date, "head": head, "last_commit": last_commit,
                                        "files_total": files_total, "full": full, "sweep": sweep,
                                        "report": audit["report_dir"] + f"/{date}.md",
                                        "ledger": audit["ledger"].replace("{date}", date),
                                        "role": audit.get("role", "security-auditor")}}}

    def _audit_state(self, audit: dict) -> dict:
        p = self.workdir / audit["state"]
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {"last_commit": "", "time": "", "task_id": "", "full": False, "audits": []}

    async def fire(self, sched: dict, full: bool = False):
        spec = self._build(sched, full)
        name = sched.get("name", "scheduled")
        try:
            if not self.start_native:
                print(f"[scheduler] cannot fire {name}: no native starter")
                return None
            prompt = spec["prompt"]
            agent = sched.get("agent")
            if not spec["native"] and agent and agent not in ("manager", "supervisor"):
                # v0.21.1: a legacy (LangGraph-era) schedule runs natively, with its agent named as the role.
                prompt = f"Act as the `{agent}` role for this task (see .agentickit/agents/{agent}.yaml if present).\n\n" + prompt
            task = self.start_native(title=spec["title"], prompt=prompt,
                                     module=spec.get("module"), model=spec.get("model"),
                                     artifacts=spec.get("artifacts") or {})
            print(f"[scheduler] fired {'native' if spec['native'] else 'legacy-as-native'} {name}")
            return task
        except Exception as e:
            print(f"[scheduler] failed to fire {name}: {e}")
            return None

    async def run_now(self, name: str, full: bool = False):
        sched = self.get_schedule(name)
        if not sched:
            raise KeyError(f"unknown schedule {name}")
        return await self.fire(sched, full=full)
