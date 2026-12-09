"""Done-gate: Stop / SubagentStop hook decision (UPGRADES §43).

POST /api/done-gate calls DoneGate.decide(body). The hook fires at the end of a headless
`claude -p` turn; a {"decision":"block","reason":...} answer makes the model continue with
the reason. The gate sends the manager back while its context is still alive when a COMPLETE
claim is not actually proven (no RESULT block, dirty tree, unchecked acceptance items, no
review PASS, missing security pass, red smoke).
"""
from __future__ import annotations

import re

import time
from pathlib import Path

from . import resultblock, security
from . import taskjson as _tj
from .config_file import merge_settings, security_settings, slices_settings
from .models import Event, EventType
from .slices import SliceState


class DoneGate:
    def __init__(self, workdir: Path, log, fleet, checks_runner=None, mark_progress=None):
        self.workdir = Path(workdir)
        self.log = log
        self.fleet = fleet
        self.checks_runner = checks_runner
        self.mark_progress = mark_progress   # callable(task_id) -> mark stuck-clock progress

    # --- public ---

    def decide(self, body: dict) -> dict:
        try:
            return self._decide(body)
        except Exception as e:  # never fail the hook — fail open
            return {"decision": "allow", "error": f"done-gate internal error: {e}",
                    "blocks": 0, "cap": 0, "checks": [], "overridden": False,
                    "event": body.get("hook_event_name", ""), "agent_type": body.get("agent_type", ""),
                    "seconds": 0.0}

    def _decide(self, body: dict) -> dict:
        t0 = time.time()
        task_id = body.get("task_id") or ""
        event = body.get("hook_event_name") or "Stop"
        run = self.fleet.runs.get(task_id) if task_id else None
        if not run:
            return self._resp("allow", event=event, note="no live run", seconds=time.time() - t0,
                              agent_type=body.get("agent_type", ""))
        cfg = slices_settings(self.workdir)
        # v0.25: fleet runs start with done_gate=None — `.get("done_gate", {})` returned None and the
        # gate crashed into its fail-open path on every first Stop, so COMPLETE was never checked.
        if not isinstance(run.get("done_gate"), dict):
            run["done_gate"] = {"blocks": 0, "last_reason": "", "cap": 0,
                                "overridden": False, "reasons": [], "sub": {}}
        cap = int(run["done_gate"].get("cap") or cfg["done_gate_blocks_cap"] or 3)
        dg = run["done_gate"]
        dg["cap"] = cap
        worktree = Path(run.get("cwd") or self.workdir)
        ticket = body.get("ticket") or run.get("current_ticket") or ""
        msg = body.get("last_assistant_message") or ""

        if event == "SubagentStop":
            decision, reason, checks = self._subagent(body, worktree, ticket, cfg)
            agent_type = body.get("agent_type") or ""
            return self._finish(task_id, run, dg, cap, event, agent_type, body.get("agent_id", ""),
                                decision, reason, checks, t0)

        # v0.25: a kit-pipeline stage session ending is not the run ending — the kit judges COMPLETE itself
        if (run.get("pipeline") or {}).get("stage"):
            return self._resp("allow", event=event, note=f"pipeline stage {run['pipeline']['stage']}",
                              seconds=time.time() - t0, agent_type=run["pipeline"]["stage"])
        # Stop (the manager)
        decision, reason, checks = self._stop(worktree, ticket, msg, run, task_id, cfg)
        return self._finish(task_id, run, dg, cap, event, "manager", "", decision, reason, checks, t0)

    def evaluate_complete(self, task_id: str, result_text: str) -> tuple[str, str, list]:
        """v0.25: the Stop-hook COMPLETE checks, run by the kit pipeline on its own RESULT (no block counting)."""
        run = self.fleet.runs.get(task_id) or {}
        cfg = slices_settings(self.workdir)
        if not isinstance(run.get("done_gate"), dict):    # None until the first Stop hook
            run["done_gate"] = {"blocks": 0, "last_reason": "", "cap": cfg["done_gate_blocks_cap"] or 3,
                                "overridden": False, "reasons": [], "sub": {}}
        worktree = Path(run.get("cwd") or self.workdir)
        ticket = run.get("current_ticket") or ""
        return self._stop(worktree, ticket, result_text, run, task_id, cfg)

    # --- Stop ---

    def _stop(self, worktree, ticket, msg, run, task_id, cfg):
        result = resultblock.parse(msg)
        if result is None:
            return ("block", "End your message with the RESULT block "
                    "(RESULT: COMPLETE|HANDOFF|BLOCKED, TICKET, BRANCH, COMMIT, SUMMARY).", [])
        if result["outcome"] in ("HANDOFF", "BLOCKED"):
            return ("allow", f"{result['outcome']} — the post-run gate handles it", [])
        # COMPLETE: ordered checks, first failure blocks.
        checks: list[dict] = []
        ms = merge_settings(self.workdir)
        allowed_dirty = ms["allowed_dirty"]
        from .branches import integration_branch as _ib
        integration = ms["integration_branch"] or _ib(self.workdir)
        commit = result.get("commit") or ""

        # (a) TICKET match + COMMIT exists == BRANCH HEAD
        if ticket and result.get("ticket") and result["ticket"] != ticket:
            checks.append({"id": "ticket", "ok": False,
                           "detail": f"TICKET mismatch: RESULT says {result['ticket']}, task is {ticket}"})
            return ("block", checks[-1]["detail"], checks)
        checks.append({"id": "ticket", "ok": True, "detail": f"TICKET {result.get('ticket') or ticket}"})
        for c in resultblock.commit_checks(self.workdir, worktree, result):
            checks.append(c)
            if c["ok"] is False:
                return ("block", c["detail"], checks)

        # (b) worktree clean
        dirty = resultblock.dirty_files(worktree, allowed_dirty)
        if dirty:
            detail = (f"worktree has {len(dirty)} uncommitted file(s): "
                      + ", ".join(dirty[:6]) + (" …" if len(dirty) > 6 else ""))
            checks.append({"id": "clean", "ok": False, "detail": detail})
            return ("block", detail, checks)
        checks.append({"id": "clean", "ok": True, "detail": "worktree clean"})

        # (c) task JSON valid + all green (when one exists or required)
        task_path = self._task_path(ticket)
        expect_sealed = None
        if ticket:
            expect_sealed = SliceState(self.workdir, ticket, cfg["state_dir"]).sealed
        if task_path and (cfg["require_task_json"] or Path(task_path).exists()):
            v = _tj.validate(task_path, expect_sealed)
            if not v["ok"]:
                detail = "task JSON invalid: " + "; ".join(v["problems"])
                checks.append({"id": "task_json", "ok": False, "detail": detail})
                return ("block", detail, checks)
            if v["items_total"] == 0 or v["items_passed"] != v["items_total"]:
                detail = f"task list not all green ({v['items_passed']}/{v['items_total']})"
                checks.append({"id": "task_json", "ok": False, "detail": detail})
                return ("block", detail, checks)
            checks.append({"id": "task_json", "ok": True,
                           "detail": f"task list {v['items_passed']}/{v['items_total']} green"})
            # (c2) v0.24 done_when: re-run each claimed item's own check (allowlisted commands only)
            try:
                from . import donewhen as _dw
                dwc = _dw.settings(self.workdir)
                if dwc.get("enabled"):
                    items = (_tj.load(task_path) or {}).get("items") or []
                    vr = _dw.verify(Path(worktree), items, self.workdir, dwc)
                    ran = [r for r in vr["results"] if r["ok"] is not None]
                    if not vr["ok"]:
                        f0 = vr["failed"][0]
                        detail = (f"acceptance item {f0['id']} claims passes, but its check fails: {f0['detail']}"
                                  + (f" (+{len(vr['failed']) - 1} more)" if len(vr["failed"]) > 1 else "")
                                  + " — fix it, or set passes:false with the evidence")
                        checks.append({"id": "done_when", "ok": False, "detail": detail[:1800]})
                        return ("block", detail[:1800], checks)
                    left = sum(1 for r in vr["results"] if r["ok"] is None)
                    checks.append({"id": "done_when", "ok": True,
                                   "detail": f"{len(ran)} item check(s) verified" + (f", {left} left to the reviewer" if left else "")})
            except Exception as e:
                checks.append({"id": "done_when", "ok": None, "detail": f"done_when error (fail open): {e}"})
        else:
            checks.append({"id": "task_json", "ok": True, "detail": "no task JSON (not required)"})

        # ledger text once (for review + security checks): the main checkout's copy plus the run's own (v0.58.2)
        ledger_text = self._ledger_text(ticket, worktree)
        # v0.58.2: a PASS for an earlier commit still counts when every commit since only touched notes / ledger files
        covered = resultblock.reviewed_commits(Path(worktree), commit) if commit else []

        def stage_pass(stage: str) -> str:
            for c in covered or [commit]:
                hit = (security.ledger_security_pass(ledger_text, c) if stage == "security"
                       else security.ledger_stage_pass(ledger_text, stage, c))
                if hit:
                    return c
            return ""

        def merge_reads(stage: str) -> bool:
            """v0.80.11: would the merge's (strict) reader take the ledger's PASS for this stage and commit? The gate's
            own reader is looser; where they disagree the kit runs the stage a second time."""
            try:
                from .merges import _ledger_verdicts
                keys = [c[:7] for c in (covered or [commit]) if c]
                lines = [l for l in (ledger_text or "").splitlines() if any(k in l for k in keys)]
                return bool(_ledger_verdicts(lines, security_required=True)["passed"].get(stage))
            except Exception:
                return True

        def warn_form(stage: str) -> None:
            # warn-first (one release): from the next one this blocks instead
            if merge_reads(stage):
                return
            detail = (f"the {stage} PASS is not in the form the merge reads — write `- {stage} | PASS | <commit> | note`; "
                      f"the kit will run {stage} again for this ticket. From the next release this stops the run instead.")
            checks.append({"id": f"{stage}_line", "ok": None, "detail": detail})
            try:
                self.log.append(Event(task_id=task_id, agent="kit", type=EventType.run_notification,
                                      data={"text": f"{ticket}: {detail}", "kind": "ledger", "level": "warn"}))
            except Exception:
                pass

        # (d) review PASS in the ledger for the commit (skip when no ticket — §53 calibration)
        _lean = False
        if ticket:
            try:   # v0.80.66 a lean-routed ticket has no review stage by design (the merge gate waives it too); seen live:
                # the gate blocked, and an Opus session wrote a "self-review" PASS line to get past it
                from .pipeline import lean_routed as _lr
                _lean = _lr(self.workdir, ticket)
            except Exception:
                _lean = False
        if ticket and _lean:
            checks.append({"id": "review", "ok": True, "detail": "lean route: no review stage — the kit's checks decide"})
        elif ticket:
            at = stage_pass("review")
            if at:
                checks.append({"id": "review", "ok": True, "detail": "review PASS for COMMIT" + (
                    "" if at[:7] == commit[:7] else f" (given for {at[:12]}; only notes / ledger commits since)")})
                warn_form("review")
            else:
                detail = ("no review PASS in the ledger for the commit under review — after the review passes, the ledger line "
                          "must read `- review | PASS | <commit> | note` (the merge reads only that form; any other is run again). "
                          + self.ledger_explain(ticket, worktree, commit, "review"))
                checks.append({"id": "review", "ok": False, "detail": detail})
                return ("block", detail, checks)

        # (e) security pass when required
        sec = security_settings(self.workdir)
        globs = sec["security_globs"]
        req, paths = security.required(worktree, integration, globs)
        if not req and sec.get("code_scan"):   # v0.80.73 the same code scan as the pipeline and the merge gate
            try:
                _signs = security.code_signs(worktree, integration)
            except Exception as _cse:   # v0.80.74 a scan that can't run never fails the gate (or the run)
                print(f"[done-gate] code scan skipped: {_cse}")
                _signs = []
            if _signs:
                req, paths = True, ["code: " + s for s in _signs[:3]]
        if not (run.get("done_gate") or {}).get("security_evaluated"):
            run.setdefault("done_gate", {})["security_evaluated"] = True
            run.setdefault("done_gate", {})["security"] = {"required": req, "paths": paths}
            try:
                self.log.append(Event(task_id=task_id, type=EventType.security_triggered,
                                      data={"required": req, "paths": paths,
                                            "ledger_pass": bool(stage_pass("security")),
                                            "globs": globs}))
            except Exception:
                pass
        if req:
            if stage_pass("security"):
                checks.append({"id": "security", "ok": True, "detail": "security PASS for COMMIT"})
                warn_form("security")
            else:
                shown = ", ".join(paths[:5]) if paths else "(globs matched)"
                detail = (f"security pass required (changed: {shown}) — no security PASS for COMMIT; the ledger line must read "
                          "`- security | PASS | <commit> | note`. " + self.ledger_explain(ticket, worktree, commit, "security"))
                checks.append({"id": "security", "ok": False, "detail": detail})
                return ("block", detail, checks)
        else:
            checks.append({"id": "security", "ok": True, "detail": "security skipped (no matching paths or risky code)"})

        # (f) smoke check (optional, runs inside the hook)
        ck = self._checks_cfg()
        smoke = ck["smoke"]
        if smoke.get("cmd") and self.checks_runner is not None:
            try:
                res = self.checks_runner.run_one(
                    {"name": "smoke", "cmd": smoke["cmd"],
                     "timeout_minutes": smoke.get("timeout_minutes", 5),
                     "pass_regex": smoke.get("pass_regex")},
                    {"worktree": str(worktree), "workdir": str(self.workdir),
                     "ticket": ticket, "branch": result.get("branch", ""), "task_id": run.get("task_id", "")})
                if res.get("ok"):
                    checks.append({"id": "smoke", "ok": True, "detail": res.get("summary") or "smoke PASS"})
                else:
                    detail = "smoke check red: " + (res.get("summary") or res.get("tail", "")[:200])
                    checks.append({"id": "smoke", "ok": False, "detail": detail})
                    return ("block", detail, checks)
            except Exception as e:
                checks.append({"id": "smoke", "ok": None, "detail": f"smoke check error (fail open): {e}"})
        else:
            checks.append({"id": "smoke", "ok": True, "detail": "smoke not configured"})

        # (g) v0.62.1: test changes are checked at the merge gate (testguard: weakened tests, tolerances, goldens)

        return ("allow", "all checks passed", checks)

    # --- SubagentStop ---

    def _subagent(self, body, worktree, ticket, cfg):
        agent_type = (body.get("agent_type") or "").lower()
        if agent_type not in cfg["subagent_gate"]:
            return ("allow", f"{agent_type or 'subagent'} is not gated", [])
        msg = body.get("last_assistant_message") or ""
        import re
        m = re.search(r"FINAL:\s*(BUILT|BLOCKED)", msg, re.I)
        if not m:
            return ("block", "End with `FINAL: BUILT <commit>` or `FINAL: BLOCKED <reason>`.", [])
        verdict = m.group(1).upper()
        if verdict == "BLOCKED":
            return ("allow", "FINAL: BLOCKED — handed back to the manager", [])
        # BUILT: clean worktree + valid task JSON when one exists
        checks = []
        ms = merge_settings(self.workdir)
        dirty = resultblock.dirty_files(worktree, ms["allowed_dirty"])
        if dirty:
            detail = (f"BUILT but worktree has {len(dirty)} uncommitted file(s): "
                      + ", ".join(dirty[:6]))
            checks.append({"id": "clean", "ok": False, "detail": detail})
            return ("block", detail, checks)
        checks.append({"id": "clean", "ok": True, "detail": "worktree clean"})
        task_path = self._task_path(ticket)
        if task_path and Path(task_path).exists():
            expect = SliceState(self.workdir, ticket, cfg["state_dir"]).sealed if ticket else None
            v = _tj.validate(task_path, expect)
            if not v["ok"]:
                detail = "task JSON invalid: " + "; ".join(v["problems"])
                checks.append({"id": "task_json", "ok": False, "detail": detail})
                return ("block", detail, checks)
            checks.append({"id": "task_json", "ok": True, "detail": "task JSON valid"})
        return ("allow", "FINAL: BUILT and clean", checks)

    # --- finish: cap, override, event ---

    def _finish(self, task_id, run, dg, cap, event, agent_type, agent_id, decision, reason, checks, t0):
        overridden = False
        if decision == "block":
            if event == "SubagentStop" and agent_id:
                sub = dg.setdefault("sub", {})
                sub[agent_id] = sub.get(agent_id, 0) + 1
                n = sub[agent_id]
            else:
                dg["blocks"] = dg.get("blocks", 0) + 1
                n = dg["blocks"]
            dg["last_reason"] = reason
            dg.setdefault("reasons", []).append(reason)
            # the (cap+1)-th block becomes an allow + overridden (post-run gate ends HANDOFF)
            if n > cap:
                decision = "allow"
                overridden = True
                dg["overridden"] = True
        # a gate decision marks progress for the stuck clock (§46)
        if self.mark_progress:
            try:
                self.mark_progress(task_id)
            except Exception:
                pass
        blocks = (dg.get("sub", {}).get(agent_id, 0) if (event == "SubagentStop" and agent_id)
                  else dg.get("blocks", 0))
        try:
            self.log.append(Event(task_id=task_id, type=EventType.done_gate_decision,
                                  data={"event": event, "agent_type": agent_type, "agent_id": agent_id,
                                        "decision": decision, "reason": reason, "blocks": blocks,
                                        "cap": cap, "overridden": overridden,
                                        "checks": checks}))
        except Exception:
            pass
        return self._resp(decision, reason=reason, blocks=blocks, cap=cap, checks=checks,
                          overridden=overridden, event=event, agent_type=agent_type,
                          seconds=round(time.time() - t0, 3))

    # --- helpers ---

    def _resp(self, decision, reason="", blocks=0, cap=0, checks=None, overridden=False,
              event="", agent_type="", note="", seconds=0.0):
        r = {"decision": decision, "reason": reason, "blocks": blocks, "cap": cap,
             "outcome": decision, "checks": checks or [], "overridden": overridden,
             "event": event, "agent_type": agent_type, "seconds": seconds}
        if note:
            r["note"] = note
        return r

    def _task_path(self, ticket):
        if not ticket:
            return None
        cfg = slices_settings(self.workdir)
        from .backlog import load_backlog
        epic = ticket
        try:
            t = load_backlog(self.workdir / "BACKLOG.md").get(ticket)
            if t:
                epic = t.parent or ticket
                if t.task_path:
                    return (self.workdir / t.task_path)
        except Exception:
            pass
        pat = cfg["task_json"].replace("{ticket}", ticket).replace("{epic}", epic)
        return self.workdir / pat

    def _ledger_rel(self, ticket: str) -> str:
        from .config_file import load_config
        lp = (load_config(self.workdir).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
        return lp.replace("{ticket}", ticket)

    def ledger_explain(self, ticket: str, worktree, commit: str, stage: str) -> str:
        """v0.80.42 (BUGS-T10) what the gate read and why it found no PASS: the ledger file(s), the commit it wants (full
        SHA), the lines it saw for this stage, and PASS lines sitting in another file for the ticket that nothing reads.
        Seen live: agents wrote `<ticket>.ledger.md`, the block named neither file nor commit, and managers guessed."""
        return explain_ledger(self.workdir, self._ledger_rel(ticket), ticket, worktree, commit, stage)

    def _ledger_text(self, ticket, worktree=None):
        """The run ledger in the main checkout, plus (v0.58.2) the run's own copy in its worktree. An agent records a
        verdict at the ledger's repo-relative path from inside its worktree; reading both means the
        verdict reaches the gate without a commit, and without opening the main checkout to the agent. The agent
        could already write the main copy (.brain/** is granted), so this trusts nothing new."""
        if not ticket:
            return ""
        from .config_file import load_config
        lp = (load_config(self.workdir).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
        rel = lp.replace("{ticket}", ticket)
        texts = []
        for root in [self.workdir] + ([Path(worktree)] if worktree and Path(worktree) != self.workdir else []):
            try:
                texts.append((root / rel).read_text(encoding="utf-8", errors="replace"))
            except Exception:
                pass
        return "\n".join(texts)

    def _checks_cfg(self):
        from .config_file import checks_settings
        return checks_settings(self.workdir)


_VERDICT = re.compile(r"^\s*[-*]?\s*\**([A-Za-z][\w+-]*)\**\s*\|\s*\**([A-Z]+)\**\s*\|\s*`?([0-9a-fA-F]{7,40})\b")


def _verdicts(text: str, stage: str) -> list[tuple[str, str]]:
    """[(verdict, sha)] for this stage's ledger lines (`- review | PASS | abc1234 | note`), in file order."""
    out = []
    for ln in (text or "").splitlines():
        m = _VERDICT.match(ln)
        if m and (m.group(1).lower() == stage or m.group(1).lower().startswith(stage + "+")):
            out.append((m.group(2).upper(), m.group(3).lower()))
    return out


def explain_ledger(workdir, rel: str, ticket: str, worktree, commit: str, stage: str) -> str:
    """The second half of a ledger block message: which file(s) were read, the commit wanted, what was there."""
    workdir = Path(workdir)
    roots = [("main repo", workdir)] + ([("worktree", Path(worktree))] if worktree and Path(worktree) != workdir else [])
    read, seen, texts = [], [], []
    for label, root in roots:
        f = root / rel
        if f.exists():
            try:
                t = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                t = ""
            texts.append(t)
            read.append(f"`{rel}` ({label})")
        elif label == "main repo":
            read.append(f"`{rel}` (main repo: missing)")
    parts = [f"Read: {', '.join(read) or '`' + rel + '` (missing)'}.",
             f"Wants the {stage} verdict for commit {commit or '?'} (7 to 40 characters of it)."]
    vs = _verdicts("\n".join(texts), stage)
    if vs:
        c = (commit or "").lower()
        same = lambda sha: bool(c) and (c.startswith(sha) or sha.startswith(c))   # noqa: E731 — prefixes of one SHA
        shown = "; ".join(f"{v} for {sha[:12]}" + ("" if same(sha) else " (another commit)") for v, sha in vs[-4:])
        parts.append(f"Its {stage} lines: {shown}.")
    elif texts:
        parts.append(f"It has no `- {stage} | <verdict> | <commit> | note` line.")
    else:
        parts.append(f"Write the line in `{rel}`.")
    others = stray_ledgers([r for _, r in roots], rel, ticket, (stage,))
    if others:
        parts.append(f"{stage} PASS lines are in {', '.join('`' + o + '`' for o in others)}, which the gate and the merge don't "
                     f"read — the {stage} stage writes its line in `{rel}` (copy a line there only if it is that stage's real "
                     "verdict for this commit).")
    return " ".join(parts)


def stray_ledgers(roots, rel: str, ticket: str, stages=("review", "security")) -> list[str]:
    """Other files for this ticket next to the ledger (e.g. `AB-16.ledger.md`) holding PASS lines for these stages —
    which nothing reads. Repo-relative paths, each once."""
    out = []
    for root in roots:
        root = Path(root)
        d = (root / rel).parent
        try:
            cands = sorted(d.glob(f"{ticket}*")) if d.is_dir() else []
        except OSError:
            cands = []
        for f in cands:
            if not f.is_file() or f.resolve() == (root / rel).resolve():
                continue
            if not re.match(re.escape(ticket) + r"[._-]", f.name):   # AB-1 must not pick up AB-16's files
                continue
            try:
                t = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(v == "PASS" for st in stages for v, _ in _verdicts(t, st)):
                r = f.relative_to(root).as_posix()
                if r not in out:
                    out.append(r)
    return out


STRAY_RE = re.compile(r"[\w.-]*\.ledger(?:\.md)?\b|\.brain/briefs/[\w.-]+\.ledger")


def ledger_fact(workdir, ticket: str = "") -> str:
    """v0.80.42 (BUGS-T10) one line of fact for the side models (diagnosis, suggested answers): they invented
    `<ticket>.ledger.md` from a block message that named no file, and later runs followed their advice."""
    try:
        from .config_file import load_config
        lp = (load_config(Path(workdir)).get("git") or {}).get("ledger_path") or ".brain/runs/{ticket}.md"
    except Exception:
        lp = ".brain/runs/{ticket}.md"
    rel = lp.replace("{ticket}", ticket) if ticket else lp
    return (f"Kit fact: the run ledger is `{rel}`. The done-gate and the merge read only that file (in the main repo and in "
            "the run's worktree) and accept the commit in any form from 7 characters. Never advise another ledger file, "
            "changing SHA forms or rewriting ledger lines to get past the gate: the gate's block message names the file it "
            "read, the commit it wants and the lines it saw — follow that.")


def correct_stray_advice(text: str, workdir, ticket: str = "") -> str:
    """When model-written advice names a ledger file the kit doesn't read, append the correction (never rewrites it)."""
    if not text or not STRAY_RE.search(text):
        return text
    return text.rstrip() + "\n\n" + ledger_fact(workdir, ticket) + " (Advice above that names another ledger file is wrong.)\n"
