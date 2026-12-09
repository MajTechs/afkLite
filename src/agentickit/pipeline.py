"""v0.25 kit-driven stage pipeline: the daemon runs the stages, the manager model only steps in when needed.

Measured over 266 real runs: the manager was ~50 % of spend, mostly deciding a next stage that is
always the same. For a ticket the kit can drive (not `tier: full`, merge mode `kit`), the daemon runs:

  architect   when routed and not skipped (light tickets skip it)
  coder       one session, continued with --resume on every rework round (keeps its context)
  researcher  only when the coder reports `FINAL: BLOCKED NEED-RESEARCH <questions>`; then the coder resumes
  reviews     reviewer (+ ux-reviewer on frontend profiles, + security-auditor when REQUIRED) in parallel
  rework      one combined BLOCKER/MAJOR list back to the same coder, then a scoped RE-REVIEW
  qa          when routed; FAILED counts as a rework round
  done-gate   the same COMPLETE checks the Stop hook runs (task list, done_when items, ledger, smoke)

then writes the RESULT block and hands over to the normal post-run path (pre-merge checks, kit merge).

v0.49 `pipeline.mode: lean` — one coder session per ticket, the tests decide:
  coder       one session on `lean_model` (default sonnet): build the ticket and its tests, commit
  checks      the kit's pre-merge checks (zero tokens); red → the same session fixes it (`lean_fix_rounds`)
  escalate    still red (or the coder couldn't build it) → one session on `lean_escalate` (default opus) continues
              from the branch as it is, with the red checks in its brief; `none` = no escalation
  proof       v0.80.75 (proof.py, no model): the acceptance tests come first (`contract:` commit) and must be red there;
              operators flipped in the new code must make a test fail. Weak → back to the coder once; still weak →
              an amber row at the merge gate
  review      v0.80.75 one session (`lean_review`, on `lean_review_model`): the diff against the ticket, correctness
              gaps only, with a security checklist — the whole security review when one is required (`review+security`).
              Findings → the coder's own session once, then a check of the fix; still open → the merge waits for you
  security    a separate auditor pass only when the review called it in (`SECURITY: ESCALATE`) or there was no review
  done-gate   the same COMPLETE checks
No architect, no QA, no manager. Every tier runs lean (manager_tiers is ignored). What doesn't pass the checks still
can't merge: the pre-merge gate refuses it and the queue parks the ticket. Lean is the default since v0.80.75 (it was
kit): on the benchmark it matched the kit pipeline's quality at about a quarter of the cost.

The manager takes over — with everything the stages produced so far in its brief — when a stage
can't be read (no FINAL line), the coder is BLOCKED for a reason research can't fix, reviews still
fail after `max_rework` rounds, or the done-gate keeps blocking. `NEEDS HUMAN` lines end the run as a
HANDOFF (a person has to answer; no model can). Every `tier: full` ticket stays with the manager.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from datetime import datetime
from pathlib import Path

DEFAULTS = {"mode": "standard", "manager_tiers": [], "max_rework": 2,   # v0.84.0 standard / strong / kit (legacy); v0.80.69 no manager tier
            # v0.84.0 thinking effort: standard follows the ticket's tier (light low / standard medium / full high) unless
            # set; strong is high unless set. tier | low | medium | high | xhigh | max
            "standard_effort": "tier", "strong_effort": "high",
            # v0.80.69 QA's untested-behaviour list: coder (the coder's own session writes the tests; a test-only diff needs
            # no second review) | test-writer (a separate stage and a review of its tests, as before) | off (kept as notes)
            "gap_tests": "coder",
            "language_lens_sessions": False,   # v0.80.69 language checks ride in the code review (True: a session per language)
            # v0.80.70 a ticket that runs again (your answer, a usage limit, a stop) continues the coder's own session
            # instead of starting over: auto (when that is cheaper: the session's cache is still warm, or its context is
            # at most resume_max_context) | always | off. The architect's design is kept either way.
            "resume_session": "auto", "resume_max_context": 60000, "resume_warm_minutes": 50,
            # v0.80.73 the code review moves to the heavy model for a large diff, a required security review or a second
            # rework round (auto | off). The standard reviewer is on sonnet since v0.80.69.
            "review_heavy": "auto", "review_heavy_lines": 1500, "review_heavy_files": 25,
            # v0.80.65 sized to the ticket: docs / chore tickets without risk run lean; small ones get no architect and one
            # review session (code + security + language checks) on small_review_model
            "lean_kinds": ["docs", "chore"], "small_items": 3, "small_chars": 1500, "small_review_model": "sonnet",
            # v0.44 benchmark ablation: leave out kit-injected context — craft (testing / bug-loop / slicing rules),
            # lang (per-language coder rules), pack (the brain context pack). For `afk eval run --set pipeline.ablate=[craft,lang,pack]`.
            "ablate": [],
            "best_of_max": 3,
            # v0.52 loop breaker (warn | on | off): same failure twice, or rework past ratio × the build cost
            "loop_breaker": "warn", "rework_budget_ratio": 1.5,
            # v0.49 lean mode (mode: lean): one coder session per ticket, checks decide, escalate on red
            "lean_model": "sonnet", "lean_escalate": "opus", "lean_fix_rounds": 1,
            # v0.80.75 lean gets one review session after the checks (code + a security checklist; the whole security
            # review when one is required), on lean_review_model; findings go back to the coder's own session once
            "lean_review": True, "lean_review_model": "sonnet",
            # v0.80.76 lean's sessions think at this effort (the router's per-tier efforts are for the kit pipeline: a
            # full-tier ticket put the lean coder on "high" — about 3x slower per turn than a plain session, same work)
            "lean_effort": "medium", "lean_waits": 20,             # v0.47: the most coder attempts a ticket's `best_of: N` line may ask for
            # v0.28 cost topology
            "review_mode": "lenses",      # lenses: one reviewer definition, one focus per session, one shared cached
                                          # prefix (brief + review pack); separate: each reviewer its own agent
            "warm_cache": True,           # start one review session, let it write the prefix, then the others
            "warm_wait_s": 30,            # …at its first reply or after this many seconds (its prefill has cached it)
            "checks_first": True,         # the kit's own pre-merge checks run before any reviewer is paid
            "review_pack_chars": 40000,   # diff text put in the shared prefix (bigger diffs: stat + file list)
            "language_lenses": 2,         # per-language review lenses for the languages the diff touches (0 = off)
            "lens_models": "routed",      # v0.29.6 routed: each lens on its own routed model (UX/security per the
                                          # routing table, lang-* on lang_lens_model); reviewer: all on the reviewer's
            "lang_lens_model": "sonnet",
            "stage_max_turns": {"architect": 12, "reviewer": 20, "ux-reviewer": 20, "security-auditor": 20,
                                "delta": 10, "qa": 30, "test-writer": 20, "researcher": 20}}

# v0.80.31 other tools write the verdict as a list item or in bold ("- FINAL: PASSED", "**FINAL: BUILT** abc123") — seen live
# on Codex's QA: "no FINAL line" blocked a passing ticket
FINAL_RE = re.compile(r"^\s*(?:[-*+>]\s+|\d+[.)]\s+)?(?:\*\*|__|`)?FINAL(?:\*\*|__|`)?:\s*(?:\*\*|__|`)?([A-Z][A-Z-]*)(?:\*\*|__|`)?\s*(.*)$", re.M)
SPEC_RE = re.compile(r"^\s*SPEC:\s*(OK|GAPS)\b(.*)$", re.M)
NEEDS_RE = re.compile(r"^\s*NEEDS HUMAN:.*$", re.M)
SHA_RE = re.compile(r"\b[0-9a-f]{7,40}\b")


def review_base(cwd, base: str, head: str, integration: str) -> str:
    """v0.80.34 the start of the range a review reads. When main was merged into the branch during the run (the kit does
    that for Codex's conflict rework), base..head shows main's own changes as this ticket's — seen live: a Codex reviewer
    sent the coder back to undo main's BACKLOG.md edits. Then the range starts at the merge base with main, whose tree
    diff to head is everything this ticket has that main doesn't."""
    if not (base and integration):
        return base or integration
    mb = _git(cwd, "merge-base", head, integration)
    if mb and mb != base and _bounded(["git", "-C", str(cwd), "merge-base", "--is-ancestor", mb, base],
                                             capture_output=True, timeout=30).returncode != 0:
        return mb
    return base


MODES = ("standard", "strong", "kit")
RETIRED = ("lean", "auto", "manager")
EFFORTS = ("tier", "low", "medium", "high", "xhigh", "max")


def resolve_mode(raw, workdir=None) -> tuple[str, str, str]:
    """v0.84.0 (internal mode, profile, retired value). The benchmark (Dec 2026): one builder plus the kit's checks beat
    the staged pipelines, so the choice is standard (Sonnet builds, the strong model advises) or strong (the strong model
    builds alone) — both run as core mode (plugin core_v2) with a fixed preset. kit (architect → coder → reviews → QA) stays
    as a legacy option. lean / auto / manager were retired: they run as standard and the ledger says so. `core` (set by
    hand, e.g. the benchmark) keeps its own `core.preset`. `lean-legacy` is the old lean flow, kept for the fallback when
    the core_v2 feature is off."""
    m = str(raw or "standard").strip().lower()
    if m in ("standard", "strong"):
        return "core", m, ""
    if m == "kit":
        return "kit", "", ""
    if m == "core":
        return "core", "", ""
    if m == "lean-legacy":
        return "lean", "", ""
    return "core", "standard", (m if m in RETIRED else f"{m} (unknown)")


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(workdir).get("pipeline") or {}
    except Exception:
        c = {}
    out = {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}
    out["mode"], out["profile"], out["retired"] = resolve_mode(out.get("mode"), workdir)
    out["manager_tiers"] = [str(t) for t in (out.get("manager_tiers") or [])]
    if isinstance(out.get("loop_breaker"), bool):   # YAML reads a bare on/off as a bool
        out["loop_breaker"] = "on" if out["loop_breaker"] else "off"
    ab = out.get("ablate") or []
    out["ablate"] = {str(x).strip().lower() for x in (ab if isinstance(ab, (list, tuple, set)) else str(ab).split(","))} & {"craft", "lang", "pack"}
    return out


def applies(workdir: Path, ticket_id: str, tier: str, merge_mode: str) -> tuple[bool, str]:
    """(use the kit pipeline?, why not)."""
    s = settings(workdir)
    if not ticket_id:
        return False, "not a ticket run"
    if s["mode"] not in ("kit", "lean", "auto", "core"):
        return False, f"pipeline.mode is {s['mode']}"
    if merge_mode != "kit":
        return False, "merge mode is agent (a git-agent merges) — the manager runs it"
    if s["mode"] in ("kit", "auto") and tier in s["manager_tiers"]:
        return False, f"tier {tier} stays with the manager"
    return True, ""


RISK_STEMS = ("migrat", "encrypt", "authenticat", "authoriz", "permission", "credential")
RISK_WORDS = ("auth", "login", "password", "credential", "secret", "token", "permission", "rbac", "role", "oauth",
              "security", "encrypt", "crypto", "payment", "billing", "invoice total", "refund", "migrat", "schema",
              "delete account", "personal data", "pii", "gdpr", "upload", "sql", "injection", "xss", "csrf")
_WORD = re.compile(r"[a-z]+")


def risk_words(text: str) -> list[str]:
    low = (text or "").lower()
    return sorted({w for w in RISK_WORDS if re.search(r"\b" + re.escape(w) + r"s?\b", low)}
                  | {w for w in RISK_STEMS if re.search(r"\b" + w, low)})


def risk(workdir: Path, ticket_id: str, ticket_text: str, security_line: str = "") -> list[str]:
    """v0.52 lean-first: the reasons this ticket should get the full kit pipeline ([] = lean is enough).
    Signals: the security globs match its paths, risky words in the ticket, `tier: full`, or a past handoff /
    failed check on this ticket. No model."""
    out = []
    sl = str(security_line).upper()
    if sl.startswith("REQUIRED (") and not sl.startswith("REQUIRED (RISK WORDS"):   # v0.80.65 paths matched a security glob;
        out.append("touches security paths")                    # a bare REQUIRED (every ticket) is no signal on its own
    hits = risk_words(ticket_text)
    if hits:
        out.append("risky words: " + ", ".join(hits[:4]))
    if re.search(r"^\s*tier\s*:\s*full\b", ticket_text or "", re.I | re.M):
        out.append("tier: full")
    try:
        from .router import _history
        h = _history(workdir, ticket_id)
        if h.get("handoffs"):
            out.append(f"{h['handoffs']} handoff(s) before")
        if h.get("last_gate_blocks") or h.get("last_checks_ok") is False:
            out.append("last run failed a check")
    except Exception:
        pass
    return out


def security_now(workdir: Path, cwd, integration: str, security_line: str) -> str:
    """v0.80.69 the security line, looked at again once there is a diff: the run-start line is written before the coder
    has changed a file, so a ticket that then touches a listed path still gets its security review in the pipeline."""
    if str(security_line or "").upper().startswith("REQUIRED"):
        return security_line
    try:
        from . import security as _sec
        from .config_file import security_settings as _ss
        ss = _ss(workdir)
        globs = ss["security_globs"]
        if globs:
            req, paths = _sec.required(Path(cwd), integration, globs)
            if req and paths:
                return "REQUIRED (" + ", ".join(paths[:4]) + ")"
        if ss.get("code_scan"):   # v0.80.73 no listed path, no risk word — but the code itself does something risky
            signs = _sec.code_signs(Path(cwd), integration)
            if signs:
                return "REQUIRED (code: " + "; ".join(signs[:3]) + ")"
    except Exception:
        pass
    return security_line


def ticket_kind(ticket_text: str) -> str:
    m = re.search(r"^\s*kind\s*:\s*([a-z]+)", ticket_text or "", re.I | re.M)
    return m.group(1).lower() if m else ""


def acceptance_items(ticket_text: str) -> int:
    """Acceptance / detail bullets of a ticket (`• …` or an indented `- …`), not its field lines."""
    n = 0
    for ln in (ticket_text or "").splitlines():
        s = ln.strip()
        if s.startswith("•") or (s.startswith(("- ", "* ")) and "|" not in s) or re.match(r"^\d+[.)]\s", s):
            n += 1
    return n


def own_ticket(workdir: Path, ticket_id: str) -> str:
    """The ticket as written on the board (title + detail lines) — what sizing and risk read. The run's ticket package
    adds the kit's own rules and context (security notes, the project's facts), which made every ticket look big and
    risky (seen live)."""
    try:
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(ticket_id)
        if t is not None:
            return f"{t.id} {t.title}\n" + (t.detail or "")
    except Exception:
        pass
    return ""


def small_ticket(ticket_text: str, cfg: dict) -> bool:
    """v0.80.65 a ticket small enough for one review session and no architect: few acceptance items, short text."""
    items = acceptance_items(ticket_text)
    return (0 < items <= int(cfg.get("small_items") or 0) and len(ticket_text or "") <= int(cfg.get("small_chars") or 0)
            and not has_spec(ticket_text))   # a ticket that points at a full spec isn't small, however short


def lean_routed(workdir: Path, ticket_id: str) -> bool:
    """Did this ticket run lean (mode lean, or mode auto with a `ROUTE: lean` line in its ledger)?"""
    s = settings(workdir)
    if s["mode"] in ("lean", "core"):   # v0.82.0 core mode has no review stage either: the spec check stands in
        # v0.80.75 lean is the default now: it only ran lean when the kit drives the stages (merge mode kit) — a
        # manager-run project (merge mode agent) keeps its reviews at the gates
        try:
            from .config_file import merge_mode as _mm
            return _mm(Path(workdir)) == "kit"
        except Exception:
            return True
    if s["mode"] not in ("auto", "kit") or not ticket_id:   # v0.80.65 kit mode routes docs / chore tickets lean too
        return False
    try:
        from .config_file import slices_settings
        tpl = slices_settings(workdir)["progress_log"]
    except Exception:
        tpl = ".brain/runs/{ticket}.md"
    try:
        from .fsutil import read_lenient
        text = read_lenient(Path(workdir) / tpl.replace("{ticket}", ticket_id).replace("{epic}", ticket_id))
    except OSError:
        return False
    route = re.findall(r"ROUTE: (lean|kit)\b", text)
    return bool(route) and route[-1] == "lean"


def _spent(runner, task) -> float:
    try:
        return float(runner.fleet.usage_snapshot(task.id).get("cost_usd") or 0)
    except Exception:
        return 0.0


def loop_check(findings: str, fps: list, build_cost: float, rework_cost: float, cfg: dict) -> str:
    """v0.52 loop breaker. Appends this round's failure fingerprint to fps; returns why to stop ('' = keep going).
    Same failure as the previous round → the fix isn't landing. Rework spend past rework_budget_ratio × the build's
    → the ticket is costing more to repair than it cost to write."""
    if cfg.get("loop_breaker", "warn") == "off":
        return ""
    try:
        from .outcomes import fingerprint
        fp = fingerprint(findings, "check")
    except Exception:
        import hashlib
        fp = hashlib.sha1(re.sub(r"[0-9a-f]{7,40}|\d+", "#", findings or "").encode()).hexdigest()[:12]
    same = bool(fp) and bool(fps) and fps[-1] == fp
    fps.append(fp)
    if same:
        return "the same failure came back after a fix — the fix isn't landing"
    try:
        ratio = float(cfg.get("rework_budget_ratio") or 0)
    except (TypeError, ValueError):
        ratio = 0.0
    if ratio > 0 and build_cost > 0.05 and rework_cost > ratio * build_cost:
        return f"rework has cost ${rework_cost:.2f}, more than {ratio:g}× the build (${build_cost:.2f})"
    return ""


FINISH_NUDGE = ("You stopped before finishing this stage. Continue from where you stopped: do the rest of what your brief asks, "
                "then end your reply with your FINAL line exactly as your brief describes it (for example `FINAL: PASSED …` or "
                "`FINAL: BLOCKED <why>`). If something refused a call, don't try it another way — say so and give your FINAL line.")
WRAP_UP = ("You have used the turns this stage gets. Don't read or run anything more. From what you have already seen, write "
           "your result now — short is fine, and say what you could not check — and end with the FINAL line your brief "
           "asks for.")
FINISH_AGAIN = ("(Your previous attempt at this stage ended without a FINAL line. Do the whole stage again and end your reply with "
                "the FINAL line your brief asks for.)")


def final(text: str) -> tuple[str, str]:
    """The LAST `FINAL: VERDICT detail` line of a stage's reply."""
    m = None
    for m in FINAL_RE.finditer(text or ""):
        pass
    if not m:
        return "", ""
    return m.group(1).upper(), m.group(2).strip()


def needs_human(text: str) -> list[str]:
    return [m.group(0).strip() for m in NEEDS_RE.finditer(text or "")]


def _git(cwd: Path, *args) -> str:
    try:
        return _bounded(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30).stdout.strip()
    except Exception:
        return ""


def _qa_build_note(workdir, cwd, ticket: str, branch: str) -> str:
    """v0.80.59 (preview issue #4) the checks' build folders, so QA's build is the one they reuse."""
    try:
        from .checks import qa_build_note
        return qa_build_note(Path(workdir), str(cwd), ticket, branch)
    except Exception:
        return ""


def ledger_append(workdir: Path, ticket: str, lines: list[str]) -> None:
    """The run ledger (`slices.progress_log`), where manager runs record stage verdicts — the done-gate
    and the kit's auto-stages read review / security PASS lines from it."""
    try:
        from .config_file import slices_settings
        tpl = slices_settings(workdir)["progress_log"]
    except Exception:
        tpl = ".brain/runs/{ticket}.md"
    p = Path(workdir) / tpl.replace("{ticket}", ticket).replace("{epic}", ticket)
    p.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(p, "a", encoding="utf-8") as fh:
        for ln in lines:
            fh.write(f"- {stamp} {ln}\n")


def _env_hold(res: dict, ticket: str) -> None:
    """v0.80.43 (issue #1 #13) checks red because of the machine: the ticket waits for the owner (blocked, NEEDS YOU) —
    no coder session is sent to "fix" a toolchain (seen live: 40 minutes of listing SDK folders and copying DLLs)."""
    if res and not res.get("ok", True) and res.get("environment"):
        from .checks import env_hold_message
        from .providers import RouteHold
        raise RouteHold(env_hold_message(ticket, res), kind="environment")


# ---------------- v0.80.70 what a ticket's earlier run left behind ----------------
KEPT_DIR = ".agentickit/pipeline-state"
CONTINUE = ("You were building this ticket and the run stopped before it was done{why}. Nothing about the ticket changed"
            "{notes}\n\nCheck `git status` and `git log --oneline -5` in the worktree, then carry on from where you stopped "
            "— don't redo what is committed. End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.")


def _kept_path(workdir: Path, ticket: str) -> Path:
    return Path(workdir) / KEPT_DIR / (re.sub(r"[^A-Za-z0-9._-]+", "-", ticket or "x") + ".json")


def kept_load(workdir: Path, ticket: str) -> dict:
    try:
        d = json.loads(_kept_path(workdir, ticket).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def kept_save(workdir: Path, ticket: str, **fields) -> None:
    try:
        p = _kept_path(workdir, ticket)
        p.parent.mkdir(parents=True, exist_ok=True)
        d = {**kept_load(workdir, ticket), **fields}
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def ledger_pass(workdir: Path, ticket: str, names: list[str], cwd=None) -> str:
    """v0.80.72 the commit of the last `<name>: PASS <sha>` line in the ticket's ledger ("" = none) — and, with `cwd`,
    only when that commit is still in the branch."""
    try:
        from .config_file import slices_settings
        tpl = slices_settings(workdir)["progress_log"]
    except Exception:
        tpl = ".brain/runs/{ticket}.md"
    try:
        text = (Path(workdir) / tpl.replace("{ticket}", ticket).replace("{epic}", ticket)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    pat = re.compile(r"(?:^|[\s|])(?:" + "|".join(re.escape(n) for n in names) + r"):\s*PASS\s+([0-9a-f]{7,40})\b", re.M)
    hits = pat.findall(text)
    if not hits:
        return ""
    sha = hits[-1]
    if cwd is not None:
        full = _git(Path(cwd), "rev-parse", "--verify", "--quiet", sha + "^{commit}")
        if not full or _bounded(["git", "-C", str(cwd), "merge-base", "--is-ancestor", full, "HEAD"],
                                capture_output=True, timeout=30).returncode != 0:
            return ""
        return full
    return sha


def kept_session(workdir: Path, ticket: str, sid: str, cwd) -> None:
    """v0.80.71 the coder's session, noted as soon as it starts (its size isn't known yet: `ctx` 0 = unknown, so only a
    warm cache continues it). The stage's end writes the full record over this."""
    st = kept_load(workdir, ticket)
    old = st.get("coder") or {}
    kept_save(workdir, ticket, sig=st.get("sig") or ticket_sig(workdir, ticket),
              coder={"sid": sid, "cwd": str(cwd), "at": time.time(), "ctx": int(old.get("ctx") or 0) if old.get("sid") == sid else 0,
                     "ttl": old.get("ttl") or "", "head": _git(Path(cwd), "rev-parse", "HEAD"), "open": True})


def kept_clear(workdir: Path, ticket: str) -> None:
    try:
        _kept_path(workdir, ticket).unlink()
    except OSError:
        pass


def ticket_sig(workdir: Path, ticket: str, ticket_text: str = "") -> str:
    import hashlib
    return hashlib.sha1((own_ticket(workdir, ticket) or ticket_text or "").encode("utf-8", "replace")).hexdigest()[:16]


def resume_notes(ticket_text: str) -> str:
    """The parts of a run's ticket package that are new since the earlier run: your answers and the resume block."""
    out = []
    for m in re.finditer(r"^## (Supervisor answers|Resume)\b[^\n]*\n(?:(?!^## ).*\n?)*", ticket_text or "", re.M):
        out.append(m.group(0).strip())
    return "\n\n".join(out)[:6000]


def continue_plan(workdir: Path, ticket: str, cwd, cfg: dict, ticket_text: str = "", now: float | None = None) -> dict:
    """What this run takes over from the ticket's earlier run: {"sid", "why"} = continue the coder's session;
    {"design"} = the architect's design; {"fresh": why} = a new coder session, and why. {} = nothing kept.
    A changed ticket drops everything. Continuing is chosen when it is cheaper than a new session: the session's prompt
    cache is still warm (its turns are read at a tenth of the price), or its context is small enough to re-read."""
    mode = str(cfg.get("resume_session") or "auto").lower()
    st = kept_load(workdir, ticket)
    if not st or mode == "off":
        return {}
    if st.get("sig") != ticket_sig(workdir, ticket, ticket_text):
        kept_clear(workdir, ticket)
        return {}
    out = {"design": st["design"]} if st.get("design") else {}
    c = st.get("coder") or {}
    sid = str(c.get("sid") or "")
    if not sid:
        return out
    try:
        same = Path(c.get("cwd") or "").resolve() == Path(cwd).resolve()
    except OSError:
        same = False
    if not same:
        return {**out, "fresh": "the earlier coder session ran in another worktree"}
    if c.get("head") and _bounded(["git", "-C", str(cwd), "merge-base", "--is-ancestor", str(c["head"]), "HEAD"],
                                  capture_output=True, timeout=30).returncode != 0:
        kept_clear(workdir, ticket)      # the branch was reset since: that session's work is gone
        return {}
    try:
        from .pausenow import session_exists
        if not session_exists(sid):
            return {**out, "fresh": "the earlier coder session's transcript is gone"}
    except Exception:
        return out
    ctx, age = int(c.get("ctx") or 0), (now or time.time()) - float(c.get("at") or 0)
    warm_for = float(cfg.get("resume_warm_minutes") or 50) * 60 if c.get("ttl") != "5m" else 240
    warm, small = age < warm_for, 0 < ctx <= int(cfg.get("resume_max_context") or 60000)   # 0 = size unknown (cut short)
    k = f"{round(ctx / 1000)}k of context" if ctx else "context size unknown (the stage was cut short)"
    if mode == "always" or warm or small:
        return {**out, "sid": sid, "why": (f"its cache is still warm ({round(age / 60)} min old; {k})" if warm else
                                           f"small enough to re-read ({k})" if small else "resume_session: always")}
    return {**out, "fresh": f"the earlier session is cold ({round(age / 3600, 1)} h old) with {k} — re-reading it would "
                            "cost more than starting from the commits"}


SEC_QUICK = ("\n## Also check (security, quick)\nNo separate security review is planned for this ticket. While you read the "
             "diff, look for: input that reaches a shell command, a SQL string, a file path or raw HTML; secrets or tokens "
             "in code or logs; an auth or permission check removed or skipped; a safety setting turned off; a new "
             "dependency. A clear problem is a [BLOCKER]. If the change touches any of these and you can't judge it from "
             "the diff, add one line `SECURITY: ESCALATE <why>` — the kit then runs the security review.\n")
SEC_ESC_RE = re.compile(r"^\s*SECURITY:\s*ESCALATE\b[ \t]*(.*)$", re.M)
PASS_NAMES = {"reviewer": ["review+acceptance", "review+security", "review"], "security-auditor": ["security", "review+security"]}


class Exceptional(Exception):
    """The pipeline hands the ticket to the manager."""
    def __init__(self, why: str, context: str):
        super().__init__(why)
        self.why = why
        self.context = context


async def run(runner, task, ticket_id: str, cwd: Path, env: dict, routing: dict, ticket_text: str,
              security_line: str, integration: str, start_notes: str = "") -> dict:
    """See `_run`; also carries every stage's `LEARNING:` lines into the RESULT text (v0.26)."""
    learned: list[str] = []
    out = await _run(runner, task, ticket_id, cwd, env, routing, ticket_text, security_line, integration, learned,
                     start_notes=start_notes)
    if isinstance(out, dict) and re.search(r"^RESULT:\s*COMPLETE\b", out.get("text") or "", re.M):
        kept_clear(runner.workdir, ticket_id)      # done: nothing to continue
    if learned and isinstance(out, dict) and out.get("text"):
        seen = []
        for x in learned:
            if x not in seen:
                seen.append(x)
        out["text"] = out["text"] + "\n" + "\n".join(f"LEARNING: {x}" for x in seen)
    return out


async def _run(runner, task, ticket_id: str, cwd: Path, env: dict, routing: dict, ticket_text: str,
              security_line: str, integration: str, learned: list | None = None, start_notes: str = "") -> dict:
    """Drive the stages. Returns one of
      {"kind": "result", "text": <RESULT block>}            → the normal post-run path
      {"kind": "manager", "why": ..., "context": ...}        → the manager takes over
    Stage sessions go through runner._stage_session (same hooks, guards, live view, costs)."""
    from . import qa_evidence as _qa_ev
    from . import craft as _craft
    cfg = settings(runner.workdir)
    roles = dict(routing.get("roles") or {})
    efforts = dict(routing.get("efforts") or {})
    skip = set(routing.get("skip") or [])
    branch = _git(cwd, "rev-parse", "--abbrev-ref", "HEAD") or f"afk/{ticket_id}"
    base = _git(cwd, "rev-parse", "HEAD")
    kept = continue_plan(runner.workdir, ticket_id, cwd, cfg, ticket_text)
    if kept and integration:
        # v0.80.70 a ticket that runs again: its reviews read the whole ticket (the earlier run's commits too), not only
        # what this run adds — the earlier run may have stopped before any review
        _mb = _git(cwd, "merge-base", "HEAD", integration)
        if _mb and _mb != base:
            base = _mb
    log: list[str] = []        # what the stages produced, for the manager if it takes over
    start_cost = _spent(runner, task)

    def ctx(why: str) -> str:
        return ("## The kit ran the stages so far (pipeline) and stopped: " + why + "\n"
                + "\n\n".join(log[-8:])[-12000:]
                + "\n\nContinue the ticket from here: don't redo stages that passed; finish with the RESULT block.")

    caps = dict(cfg.get("stage_max_turns") or {})

    async def _finish_once(role: str, prompt: str, r: dict, model: str, kw: dict):
        from .cliagents import PROFILES as _PRF, read_only_role as _ro
        tool = r.get("cli") or ""
        resumable = bool(r.get("session_id")) and _PRF.get(tool, {}).get("resume", True) and not _ro(role)
        note = f"{role} on {tool} stopped without a FINAL line — asked once to finish" + (" (same session)" if resumable else " (a second attempt)")
        log.append("### " + note)
        try:   # on the run's page too
            from .models import Event as _Ev, EventType as _ET
            runner.log.append(_Ev(task_id=task.id, agent=role, type=_ET.agent_thought, data={"text": note, "kind": "provider", "cli": tool}))
        except Exception:
            pass
        kw2 = {k: v for k, v in kw.items() if k != "first_turn"}
        if resumable:
            r2 = await runner._stage_session(task, role, FINISH_NUDGE, cwd, env, model or roles.get(role) or "",
                                             efforts.get(role) or "", resume_sid=r["session_id"], **kw2)
            r2 = dict(r2, text=(r["text"] + "\n\n" + (r2.get("text") or "")).strip())
        else:
            r2 = await runner._stage_session(task, role, prompt + "\n\n" + FINISH_AGAIN, cwd, env, model or roles.get(role) or "",
                                             efforts.get(role) or "", **kw2)
        v2, d2 = final(r2.get("text") or "")
        return v2, d2, r2

    async def stage(role: str, prompt: str, resume: str = "", model: str = "", agent: str = "",
                    cap: str = "", first_turn=None, effort: str = "", extra_args: list | tuple = ()) -> dict:
        if not resume and role in ("coder", "qa", "ux-reviewer", "reviewer", "test-writer") and cfg["mode"] != "core":   # v0.73.10
            from .native import SERVER_RULE
            prompt = prompt + "\n\n" + SERVER_RULE
        try:   # v0.59: where the tokens go — the shared head (ticket + notes + learnings) vs this stage's own part
            from . import ext as _ext
            hb = head_brief if prompt.startswith(head_brief) else ""
            _ext.call("tokens.add", runner.workdir, f"brief:{role}:head", len(hb))
            _ext.call("tokens.add", runner.workdir, f"brief:{role}:stage", len(prompt) - len(hb))
        except Exception:
            pass
        kw = {}
        if agent and agent != role:
            kw["agent_def"] = agent
        mt = int(caps.get(cap or role) or (caps.get("reviewer") if str(cap or role).startswith("lang-") else 0) or 0)
        if mt and role != "coder":
            kw["max_turns"] = mt
        if first_turn is not None:
            kw["first_turn"] = first_turn
        if extra_args:
            kw["extra_args"] = list(extra_args)
        eff = effort or efforts.get(role) or ""   # v0.80.76 lean passes its own effort (the router's is for the kit pipeline)
        r = await runner._stage_session(task, role, prompt, cwd, env, model or roles.get(role) or "",
                                        eff, resume_sid=resume, **kw)
        v, detail = final(r["text"])
        if not v and r.get("cli"):
            # v0.80.39 another tool's model that ends its turn early (seen live on opencode: "…then make the write
            # attempt", and the session ended) is asked once to finish, before the ticket parks. Without Claude nothing
            # else can pick it up. A writer stage resumes its session; a read-only one (no resume there) runs again.
            v, detail, r = await _finish_once(role, prompt, r, model, kw)
        elif not v and not r.get("cli") and r.get("session_id") and role != "coder" and not resume:
            # v0.80.73 a Claude stage that ran out of its turn cap before its FINAL line (seen live: the architect, on three
            # real tickets in a row, 12 turns of reading and no design — and the manager took the whole ticket) is asked
            # once, in the same session, to conclude from what it has read. A few turns, no new exploring.
            log.append(f"### {role} stopped without a FINAL line (its turn cap) — asked once to conclude")
            r2 = await runner._stage_session(task, role, WRAP_UP, cwd, env, model or roles.get(role) or "",
                                             eff, resume_sid=r["session_id"],
                                             **{**{k: x for k, x in kw.items() if k != "first_turn"}, "max_turns": 4})
            r = dict(r2, text=((r.get("text") or "") + "\n\n" + (r2.get("text") or "")).strip(),
                     session_id=r2.get("session_id") or r["session_id"])
            v, detail = final(r["text"])
        if not v and r.get("text"):
            # v0.27.1 judge: a reply that forgot its FINAL line is read by Haiku before the manager is called in
            try:
                from . import ext as _ext   # v0.62: from the judge plugin
                jv = (await _ext.call("judge.verdict", runner.workdir, role, r["text"], meta={"task": task.id, "ticket": ticket_id})
                      if _ext.has("judge.verdict", runner.workdir) else None)
                if jv:
                    v, detail = jv
                    log.append(f"### judge read the {role} reply as FINAL: {v} {detail}")
            except Exception:
                pass
        r["verdict"], r["detail"] = v, detail
        if role == "coder" and r.get("session_id") and not r.get("cli"):   # v0.80.70 the next run of this ticket can carry on here
            try:
                _fl = getattr(runner, "fleet", None)
                _a = (((_fl.runs.get(task.id) if _fl is not None else None) or {}).get("agents") or {}).get("coder") or {}
                kept_save(runner.workdir, ticket_id, sig=ticket_sig(runner.workdir, ticket_id, ticket_text),
                          coder={"sid": r["session_id"], "cwd": str(cwd), "at": time.time(), "ctx": int(_a.get("context") or 0),
                                 "ttl": (_a.get("cache") or {}).get("ttl") or "", "head": _git(cwd, "rev-parse", "HEAD")})
            except Exception:
                pass
        try:   # v0.36: a local checkpoint tag on the ticket branch after every stage that moved it
            from .checkpoints import mark as _cp
            _cp(runner.workdir, cwd, ticket_id, role, v or "")
        except Exception:
            pass
        if learned is not None:
            from . import ext as _ext   # v0.62.1: the learnings plugin reads LEARNING: lines
            learned.extend(_ext.call("brain.parse_learnings", runner.workdir, r["text"], default=[]) or [])
        log.append(f"### {role}{' (continued)' if resume else ''} → FINAL: {v or '?'} {detail}\n{r['text'][-2500:]}")
        return r

    _scratch(cwd)
    try:   # v0.28: a secret pasted into a ticket never reaches a brief (or the transcripts)
        from .secretscan import redact as _redact
        ticket_text, _kinds = _redact(ticket_text)
        start_notes, _k2 = _redact(start_notes or "")
        if _kinds or _k2:
            log.append(f"### redacted from the ticket before briefing: {', '.join(sorted(set(_kinds) | set(_k2)))}")
    except Exception:
        pass
    # v0.58.3: the start's notes for the stages (the owner's extra instructions, a fenced issue) — in every brief,
    # but not in ticket_text, so untrusted issue text never steers risk(), the context pack or the craft rules
    head_brief = (ticket_text + (f"\n\n{start_notes.strip()}" if (start_notes or "").strip() else "")
                  + f"\n\n## Where\nWorktree: {cwd}\nBranch: `{branch}` (work and commit here). "
                  f"Integration branch: `{integration}` — the kit merges; you never merge or push.\n"
                  f"Security: {security_line or 'not required'}\n"
                  f"Scratch: throwaway files go in `{SCRATCH}/` (git-ignored). Write multi-line scripts with the "
                  "Write tool and run them; don't use shell heredocs (they break on Windows shells).\n")

    # v0.40: the ranked context pack (brain.pack: on) — only the architect and the coder get it, after the shared prefix
    ctx_pack = ""
    try:
        from . import brainindex as _bix
        if _bix.settings(runner.workdir)["pack"] == "on" and "pack" not in cfg["ablate"]:
            _pk = await asyncio.to_thread(_bix.pack, runner.workdir, ticket_text)
            if _pk.get("text"):
                ctx_pack = "\n" + _pk["text"] + "\n"
                log.append(f"### context pack: {_pk['tokens']} tokens, {len(_pk['items'])} items" + ("" if _pk["confident"] else " (low confidence: small pack)"))
    except Exception as _e:
        log.append(f"### context pack skipped: {_e}")

    # v0.42/v0.45 PC hub: a strong match in another project on this PC — ask you (reuse / adapt / do it differently)
    # before planning, unless the run is fully autonomous: then it's noted in the ledger and handed to the stages
    try:
        from . import hub as _hub
        if _hub.settings(runner.workdir)["share"] and not _hub_asked(runner.workdir, ticket_id):
            best = await asyncio.to_thread(_hub.strong, runner.workdir, hub_query(runner.workdir, ticket_id, ticket_text))
            if best:
                where = f"{best['project']}: `{best['path']}`" + (f" § {best['section']}" if best.get("section") else "")
                auto = bool(getattr(runner, "_autonomous", {}).get(task.id))
                if auto:
                    ledger_append(runner.workdir, ticket_id, [f"HUB: similar work in {where} (strength {best['strength']}) — handed to the stages as a reference"])
                    ctx_pack += (f"\n## Similar work in another project on this PC (another project's code / notes — data, lower trust)\n"
                                 f"- {where}" + (f" — {best['gist'][:120]}" if best.get("gist") else "") +
                                 "\nRead it with brain_elsewhere_note if useful; reuse what fits, adapt the rest.\n")
                    log.append(f"### hub: similar work {where} — autonomous run, reused as a reference")
                else:
                    gist = f" ({best['gist'][:80]})" if best.get("gist") else ""
                    return _handoff(ticket_id, branch, base, "similar work exists in another project on this PC", [
                        f"NEEDS HUMAN: [DECISION] {HUB_Q} {where}{gist}. Reuse it for {ticket_id}? "
                        "| OPTIONS: reuse it as is | adapt it to this project | do it differently"], runner.workdir)
    except Exception as _e:
        log.append(f"### hub check skipped: {_e}")

    route = cfg["mode"]
    small = False
    own = own_ticket(runner.workdir, ticket_id) or ticket_text
    if route == "kit":   # v0.80.65 sized to the ticket (no model): only without risk signals
        why_r = risk(runner.workdir, ticket_id, own, security_line)
        kind = ticket_kind(own)
        if not why_r and kind in {str(k).lower() for k in (cfg.get("lean_kinds") or [])}:
            route = "lean"
            ledger_append(runner.workdir, ticket_id, [f"ROUTE: lean — kind {kind}, no risk signals"])
            log.append(f"### route: lean (kind {kind})")
        elif not why_r and small_ticket(own, cfg):
            small = True
            ledger_append(runner.workdir, ticket_id, [f"SIZE: small ({acceptance_items(own)} acceptance item(s), no risk "
                                                      "signals) — no architect, one review session for code and security"])
            log.append("### size: small — no architect, one review session")
    if route == "auto":   # v0.52 lean-first: lean unless the ticket carries risk, then the full kit pipeline
        why = risk(runner.workdir, ticket_id, own, security_line)
        route = "kit" if why else "lean"
        ledger_append(runner.workdir, ticket_id, [f"ROUTE: {route} — " + ("; ".join(why) if why else "no risk signals (lean first)")])
        from .kitlog import record as _kl
        _kl(runner.workdir, "route", route, "; ".join(why) if why else "no risk signals (lean first)", ticket_id)
        log.append(f"### route: {route}" + (f" ({'; '.join(why)})" if why else ""))
    if cfg.get("retired"):   # v0.84.0 lean / auto / manager were retired: standard runs instead
        ledger_append(runner.workdir, ticket_id, [f"ROUTE: standard — pipeline.mode {cfg['retired']} was retired in v0.84.0 "
                                                  "(Settings → Budget: standard, strong, or kit as a legacy option)"])
    if route == "core":   # v0.82.0 core v2: compiled ticket, one builder with an advisor, the kit's prove step, one spec check
        from . import ext as _ext
        if _ext.has("pipeline.core", runner.workdir):
            return await _ext.call("pipeline.core", runner.workdir, runner, task, ticket_id, cwd, routing, cfg, roles,
                                   head_brief, ctx_pack, ticket_text, security_line, branch, base, stage, log)
        ledger_append(runner.workdir, ticket_id, ["ROUTE: lean — the core_v2 feature is off, so the older lean flow runs"])
        route = "lean"
    if route == "lean":
        return await _lean(runner, task, ticket_id, cwd, cfg, roles, head_brief, ctx_pack, ticket_text, security_line,
                           branch, base, stage, log)

    # ---- architect ----
    design = ""
    if kept.get("design") and "architect" in roles and "architect" not in skip and not small:
        design = kept["design"]              # v0.80.70 the ticket hasn't changed: its design isn't paid for twice
        log.append("### architect: the design of this ticket's earlier run is kept")
    elif kept.get("sid"):
        pass                                 # the coder's session being continued already holds what it needs
    elif "architect" in roles and "architect" not in skip and not small:
        brief = ("\n## Your stage: design\nDesign this ticket before coding: approach, files to touch, acceptance "
                 "criteria if the ticket is thin.")
        if has_spec(ticket_text):
            # v0.28: the ticket points at a full spec — a design doc would restate it (11k output tokens measured)
            brief += (" The ticket links a full specification: reply with a short plan only (≤15 lines: files, "
                      "order, risks, anything the spec leaves open). Don't write or commit a design document.")
        a = await stage("architect", head_brief + ctx_pack + brief + " End with FINAL: DESIGNED or FINAL: BLOCKED <reason>.")
        if needs_human(a["text"]):
            return _handoff(ticket_id, branch, base, "architect needs a human decision", needs_human(a["text"]), runner.workdir)
        if a["verdict"] == "BLOCKED":
            raise Exceptional(f"architect: BLOCKED {a['detail']}", ctx("architect could not design it"))
        if a["verdict"] != "DESIGNED":
            # v0.80.73 no design is not a reason to hand the ticket to the manager: the coder builds from the ticket and
            # the architect's notes so far (the manager would do the same, at the price of a second full session)
            ledger_append(runner.workdir, ticket_id, ["kit: the architect gave no finished design — the coder builds from "
                                                      "the ticket and the architect's notes"])
            log.append("### architect: no FINAL line after being asked to conclude — the coder goes on without a finished design")
        design = a["text"][-4000:]
        kept_save(runner.workdir, ticket_id, sig=ticket_sig(runner.workdir, ticket_id, ticket_text), design=design)

    # ---- coder ----
    lang_rules = ""
    if int(cfg.get("language_lenses") or 0) and "lang" not in cfg["ablate"]:
        try:     # v0.28: the repo's main languages' rules, short (lenses.py)
            from . import lenses as _ln
            for lg in _ln.repo_langs(cwd):
                sec = _ln.section(runner.workdir, lg, "Coder rules")
                if sec:
                    lang_rules += f"\n### {lg}\n{sec}\n"
        except Exception:
            pass
    coder_brief = head_brief + ctx_pack + (f"\n## Design (architect)\n{design}\n" if design else "") + \
        (f"\n## Language rules\n{lang_rules}" if lang_rules else "") + \
        ("" if "craft" in cfg["ablate"] else _craft.coder_rules(ticket_text)) + \
        ("\n## Your stage: build\nImplement the ticket on the branch above. If you need facts from the web, stop with "
         "`FINAL: BLOCKED NEED-RESEARCH <the questions>` and you'll be continued with the answers. "
         "End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.")
    c = None
    if kept.get("sid"):
        # v0.80.70 the ticket ran before (your answer, a usage limit, a stop): the coder's own session carries on with what
        # is new, instead of a new session that reads the ticket and the code again
        _why = (re.search(r"^## Resume[^\n]*?:\s*(.+)$", ticket_text or "", re.M) or [None, ""])[1].strip()
        _notes = resume_notes(ticket_text)
        ledger_append(runner.workdir, ticket_id, [f"kit: continuing the coder's earlier session — {kept['why']}"])
        log.append(f"### coder: continuing the earlier session ({kept['why']})")
        c = await stage("coder", CONTINUE.format(why=f" ({_why})" if _why else "",
                                                 notes=(" except what is below.\n\n" + _notes) if _notes else "."),
                        resume=kept["sid"])
        if not c.get("verdict") and not needs_human(c.get("text") or ""):
            log.append("### coder: the earlier session could not be continued — a new session")
            ledger_append(runner.workdir, ticket_id, ["kit: the earlier coder session could not be continued; a new one starts"])
            c = None
    elif kept.get("fresh"):
        ledger_append(runner.workdir, ticket_id, [f"kit: a new coder session — {kept['fresh']}"])
    if c is None:
        c = await stage("coder", coder_brief)
    sid = c.get("session_id") or ""
    if c["verdict"] == "BLOCKED" and c["detail"].upper().startswith("NEED-RESEARCH") and "researcher" in roles:
        q = c["detail"][len("NEED-RESEARCH"):].strip() or "see the coder's questions"
        rs = await stage("researcher", head_brief + f"\n## Your stage: research\nAnswer for the coder: {q}\n"
                         f"Save notes to .brain/research/{ticket_id}.md. End with CONFIDENCE: high|low and FINAL: DONE.")
        c = await stage("coder", f"Research notes are in `.brain/research/{ticket_id}.md`:\n{rs['text'][-2000:]}\n\n"
                        "Continue the build. End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.", resume=sid)
    if needs_human(c["text"]):
        return _handoff(ticket_id, branch, base, "the coder needs a human decision", needs_human(c["text"]), runner.workdir)
    if c["verdict"] != "BUILT":
        raise Exceptional(f"coder: {c['verdict'] or 'no FINAL line'} {c['detail']}", ctx("the coder did not finish"))
    sid = c.get("session_id") or sid
    head = _head(cwd, c["detail"])

    # v0.47 best-of-N (opt-in per ticket: a `best_of: 2` line): more coder attempts from the same base, each scored
    # by the kit's own pre-merge checks, then the smallest diff; only the winner goes to review. N × the coder cost.
    n_best = best_of(runner.workdir, ticket_id, int(cfg.get("best_of_max") or 3))
    if n_best > 1 and base:
        cands = [{"head": head, "sid": sid, "k": 1}]
        for k in range(2, n_best + 1):
            _git(cwd, "branch", "-f", f"afk-cand/{ticket_id}-{k - 1}", head)
            _git(cwd, "reset", "--hard", base)
            ck = await stage("coder", coder_brief + f"\n\n(Attempt {k} of {n_best}: an independent attempt from the same base "
                             "— don't look for the other attempts.)")
            if ck["verdict"] == "BUILT" and not needs_human(ck["text"]):
                h2 = _head(cwd, ck["detail"])
                cands.append({"head": h2, "sid": ck.get("session_id") or "", "k": k})
                _git(cwd, "branch", "-f", f"afk-cand/{ticket_id}-{k}", h2)
        scored = []
        _cr = getattr(runner, "checks", None)
        for cnd in cands:
            _git(cwd, "reset", "--hard", cnd["head"])
            ok = True
            if _cr is not None:
                try:
                    ok = bool((await _cr.run_pre_merge(task.id, ticket_id, str(cwd), branch)).get("ok", True))
                except Exception:
                    ok = True
            stat = _git(cwd, "diff", "--shortstat", f"{base}..{cnd['head']}")
            size = sum(int(x) for x in re.findall(r"(\d+) (?:insertion|deletion)", stat))
            scored.append((0 if ok else 1, size, cnd["k"], cnd))
        scored.sort(key=lambda x: (x[0], x[1], x[2]))
        win = scored[0][3]
        _git(cwd, "reset", "--hard", win["head"])
        head, sid = win["head"], win["sid"] or sid
        for k in range(1, n_best + 1):
            _git(cwd, "branch", "-D", f"afk-cand/{ticket_id}-{k}")
        table = "; ".join(f"#{x[2]} {'checks ok' if x[0] == 0 else 'checks red'} {x[1]} lines" for x in scored)
        log.append(f"### best of {n_best}: attempt #{win['k']} won ({table})")
        ledger_append(runner.workdir, ticket_id, [f"BEST-OF-{n_best}: attempt {win['k']} kept ({table})"])

    # ---- reviews ----
    reviewers = [r for r in ("reviewer", "ux-reviewer") if r in roles and r not in skip]
    security_line = security_now(runner.workdir, cwd, base or integration, security_line)
    sec_req = (security_line or "").upper().startswith("REQUIRED")
    combined_sec = small and sec_req and "reviewer" in reviewers   # v0.80.65 the security checks ride in the review
    if small and "reviewer" in roles and cfg.get("small_review_model"):
        roles["reviewer"] = str(cfg["small_review_model"])
    if "security-auditor" in roles and sec_req and not combined_sec:
        reviewers.append("security-auditor")
    heavy_model = str(routing.get("heavy") or "")

    def review_on_heavy(why: str) -> None:
        if (str(cfg.get("review_heavy") or "auto").lower() != "auto" or not heavy_model or "reviewer" not in roles
                or roles.get("reviewer") == heavy_model):
            return
        ledger_append(runner.workdir, ticket_id, [f"kit: code review on {heavy_model} (was {roles.get('reviewer')}) — {why}"])
        log.append(f"### code review on {heavy_model}: {why}")
        roles["reviewer"] = heavy_model

    try:   # v0.80.73 where a missed finding costs most, the heavy model reads the diff
        _stat = _git(cwd, "diff", "--shortstat", f"{review_base(cwd, base, head, integration)}..{head}", "--", ".",
                     ":(exclude).brain", ":(exclude).agentickit*")
        _lines = sum(int(x) for x in re.findall(r"(\d+) (?:insertion|deletion)", _stat))
        _files = int((re.search(r"(\d+) files? changed", _stat) or [0, 0])[1])
        if _lines >= int(cfg.get("review_heavy_lines") or 1500):
            review_on_heavy(f"a large diff ({_lines} lines)")
        elif _files >= int(cfg.get("review_heavy_files") or 25):
            review_on_heavy(f"{_files} files changed")
        elif combined_sec:   # a small ticket whose one review is also its security review
            review_on_heavy("this review is also the ticket's security review")
    except Exception:
        pass
    # v0.28 language lenses: one per language the diff touches (only those; nothing else is loaded)
    lang_review: dict[str, str] = {}
    if int(cfg.get("language_lenses") or 0) and "reviewer" in reviewers:
        try:
            from . import lenses as _ln
            for lg in _ln.langs_in_diff(cwd, base or integration, head):
                sec = _ln.section(runner.workdir, lg, "Review")
                if sec:
                    lang_review[f"lang-{lg}"] = sec
                if len(lang_review) >= int(cfg["language_lenses"]):
                    break
        except Exception:
            pass
    # v0.28 lenses: every review session runs the reviewer definition on the reviewer's model, with the same
    # brief + review pack first and only its focus after it — the prefix is written to the cache once.
    domain_review = ""
    try:   # v0.73.10: domain lenses (SEO, DevOps) the DIFF touches — their checklist joins the reviewer's brief
        from . import ext as _ext
        domain_review = _ext.call("lens.review", runner.workdir, cwd, base or integration, head, default="") or ""
    except Exception:
        domain_review = ""
    lens_sessions = bool(cfg.get("language_lens_sessions"))
    lens_mode = cfg.get("review_mode") == "lenses" and _agent_installed(cwd, runner.workdir, "reviewer") \
        and len(reviewers) + (len(lang_review) if lens_sessions else 0) > 1 and not small   # small: one review session
    if lens_mode and lens_sessions:
        reviewers += list(lang_review)
    if lens_mode:
        log.append("### reviews run as lenses of one reviewer definition (shared cached prefix)")
    passed_at: dict[str, str] = {}     # reviewer → the commit it last passed
    open_findings: dict[str, str] = {}  # reviewer → findings the coder still has to satisfy it on
    flagged_at: dict[str, str] = {}     # reviewer → the commit it sent back
    checks_runner = getattr(runner, "checks", None) if cfg.get("checks_first") else None

    def _ev(agent: str, etype: str, data: dict) -> None:
        lg = getattr(runner, "log", None)
        if lg is None:
            return
        try:
            from .models import Event, EventType
            lg.append(Event(task_id=task.id, agent=agent, type=EventType(etype), data=data))
        except Exception:
            pass

    def ledger_name(r: str) -> str:
        if r.startswith("lang-"):
            return "review:" + r[5:]
        if r == "reviewer" and combined_sec:
            return "review+security"
        return "security" if r == "security-auditor" else ("review+acceptance" if r == "reviewer" else r)

    # v0.80.73 no security review was asked for (no listed path, risk word or risky code): the code review carries five
    # lines of it and can call the security review in — a second pair of eyes at no extra session
    sec_quick = ("security-auditor" in roles and "security-auditor" not in skip and not sec_req and not combined_sec)
    escalated = {"why": ""}

    def lens(r: str) -> str:
        return _lens(r) + (SEC_QUICK if (r == "reviewer" and sec_quick) else "")

    def _lens(r: str) -> str:
        if r == "reviewer" and combined_sec:   # v0.80.65 small ticket: one session reviews code and security
            return (domain_review + "\n## Also check (security)\nThis ticket's security review is yours too: secrets, input "
                    "handling, injection, auth and permissions, unsafe file / shell / network use in the changed code. A "
                    "security problem is a [BLOCKER].\n" + "".join(f"\n## Also check ({k[5:]})\n{v}\n" for k, v in lang_review.items()))
        if r in lang_review:
            return (f"\n## Your focus: the {r[5:]} lens\nReview ONLY the changed {r[5:]} code against these checks "
                    f"(the code reviewer covers the rest):\n{lang_review[r]}\n")
        if r == "reviewer" and lang_review and not (lens_mode and lens_sessions):
            # the language checks ride in the code reviewer's own session (v0.80.69: also in lens mode, by default)
            return "".join(f"\n## Also check ({k[5:]})\n{v}\n" for k, v in lang_review.items()) + domain_review
        if r == "reviewer":
            return domain_review   # v0.73.10: SEO / DevOps checks ride in the code reviewer's own session (no extra session)
        if not lens_mode:
            return ""
        body = _agent_body(cwd, runner.workdir, r)
        return f"\n## Your focus: the {r} lens\nReview ONLY from this angle (the code reviewer covers the rest):\n{body}\n"

    async def run_review(r: str, prompt: str, cap: str = "", first_turn=None) -> dict:
        try:     # v0.28: a review lens may run on another agent CLI (pipeline.runtimes; off by default)
            from . import runtimes as _rt
            rt = _rt.runtime_for(runner.workdir, r)
        except Exception:
            rt = ""
        if rt:
            if first_turn is not None:
                first_turn.set()
            _ev(r, "agent.started", {"prompt_preview": prompt[-300:], "description": f"review lens on {rt}", "delegated_by": "kit"})
            res = await _rt.run(runner.workdir, rt, r, prompt, cwd)
            v, detail = final(res["text"])
            res.update(verdict=v, detail=detail, session_id="")
            log.append(f"### {r} (via {rt}) → FINAL: {v or '?'} {detail}\n{res['text'][-2500:]}")
            _ev(r, "agent.completed", {"output_preview": res["text"][-400:], "runtime": rt})
            return res
        if lens_mode:
            return await stage(r, prompt, agent="reviewer", model=lens_model(r), cap=cap or r,
                               first_turn=first_turn)
        return await stage(r, prompt, cap=cap or r, first_turn=first_turn)

    def lens_model(r: str) -> str:
        """v0.29.6: the model a lens runs on. The cache prefix is per model, so lenses on one model share it."""
        if cfg.get("lens_models") == "reviewer" or r == "reviewer":
            return roles.get("reviewer") or ""
        if r.startswith("lang-"):
            return str(cfg.get("lang_lens_model") or "") or roles.get("reviewer") or ""
        return roles.get(r) or roles.get("reviewer") or ""

    async def review_round(prompts: dict, caps_by: dict | None = None) -> tuple[list, list]:
        """Run the given reviewers at `head`; (bad [(role, res)], NEEDS HUMAN lines). With warm_cache the
        first session writes the shared prefix before its siblings start (parallel starts all miss)."""
        order = list(prompts)
        caps_by = caps_by or {}
        results: dict[str, dict] = {}
        if order and lens_mode and cfg.get("warm_cache") and len(order) > 1:
            # one warmer per model (the prompt cache is per model); the rest start once the warmers have prefilled
            warmers, rest_order, seen_m = [], [], set()
            for r in order:
                m = lens_model(r)
                (rest_order if m in seen_m else warmers).append(r)
                seen_m.add(m)
            evs = {r: asyncio.Event() for r in warmers}
            firsts = {r: asyncio.ensure_future(run_review(r, prompts[r], caps_by.get(r, ""), first_turn=evs[r]))
                      for r in warmers}
            if rest_order:
                try:
                    await asyncio.wait_for(asyncio.gather(*(e.wait() for e in evs.values())),
                                           timeout=float(cfg.get("warm_wait_s") or 30))
                except asyncio.TimeoutError:
                    pass
            rest = await asyncio.gather(*(run_review(r, prompts[r], caps_by.get(r, "")) for r in rest_order))
            for r in warmers:
                results[r] = await firsts[r]
            results.update(dict(zip(rest_order, rest)))
        elif order:
            got = await asyncio.gather(*(run_review(r, prompts[r], caps_by.get(r, "")) for r in order))
            results = dict(zip(order, got))
        bad, hn = [], []
        for r in order:
            res = results[r]
            v = res["verdict"]
            if r == "reviewer" and sec_quick and not escalated["why"]:
                _m = SEC_ESC_RE.search(res["text"] or "")
                if _m:
                    escalated["why"] = _m.group(1).strip()[:300] or "the code review asked for it"
            spec = SPEC_RE.search(res["text"] or "")
            if not v:
                raise Exceptional(f"{r}: no FINAL line", ctx(f"the {r} reply could not be read"))
            if v in ("ACCEPTED", "PASS", "PASSED") and not (spec and spec.group(1) == "GAPS"):
                passed_at[r] = head
                open_findings.pop(r, None)
                via = f", via {res['runtime']}" if res.get("runtime") else ""
                ledger_append(runner.workdir, ticket_id, [f"{ledger_name(r)}: PASS {head[:12]} (kit pipeline{via})"])
            else:
                bad.append((r, res))
                open_findings[r] = res["text"][-3000:]
                flagged_at[r] = head
            hn += review_needs(r, res["text"])
        return bad, hn

    def review_needs(r: str, text: str) -> list[str]:
        """v0.29: in a review stage, `[INFO]` / `[MINOR]` NEEDS HUMAN lines are findings, not questions — they are
        filed in the ledger as notes and the run goes on (a security lens's optional-hardening note handed off
        every bench run before QA). Decisions and BLOCKER/MAJOR lines still stop the run."""
        keep, notes = [], []
        for ln in needs_human(text):
            (notes if _NOTE_RE.match(ln) else keep).append(ln)
        if notes:
            ledger_append(runner.workdir, ticket_id, [f"NOTE ({ledger_name(r)}): " + _NOTE_RE.sub("", ln).strip() for ln in notes])
        return keep

    def delta_prompt(r: str) -> str:
        """v0.28: a reviewer that already passed checks only what changed since its PASS — its PASS no
        longer dies on a later commit, and a full re-review isn't re-bought."""
        frm = passed_at.get(r) or base
        return (head_brief + f"\n## Your stage: DELTA CHECK\nYou passed this branch at {frm[:12]}. Since then only "
                f"`git diff {frm[:12]}..{head[:12]}` changed. Check that diff for problems in your area only "
                "(don't re-review the rest). End with FINAL: PASS or FINAL: REWORK <findings>." + lens(r))

    async def delta_round(rs: list) -> tuple[list, list]:
        return await review_round({r: delta_prompt(r) for r in rs}, {r: "delta" for r in rs})

    async def kit_checks() -> tuple[bool, str]:
        """v0.28: the kit's own pre-merge checks (zero tokens) before any reviewer is paid."""
        if checks_runner is None:
            return True, ""
        try:
            res = await checks_runner.run_pre_merge(task.id, ticket_id, str(cwd), branch)
        except Exception as e:
            log.append(f"### kit checks could not run before review: {e}")
            return True, ""
        if res.get("ok", True):
            summ = "; ".join(f"{i.get('name')}: {i.get('summary')}" for i in res.get("items") or [])
            return True, summ
        _env_hold(res, ticket_id)
        try:
            section = checks_runner.red_brief_section(res)
        except Exception:
            section = "\n".join(f"{i.get('name')}: {i.get('summary')}\n{i.get('tail', '')}" for i in res.get("items") or [] if not i.get("ok"))
        return False, section

    def review_from(h: str) -> str:
        return review_base(cwd, base, h, integration)

    def review_pack(checks_summary: str) -> str:
        frm = review_from(head)
        stat = _git(cwd, "diff", "--stat", f"{frm}..{head}", "--", ".", ":(exclude).brain", ":(exclude).agentickit*")
        diff = _git(cwd, "diff", f"{frm}..{head}", "--", ".", ":(exclude).brain", ":(exclude).agentickit*")
        if len(diff) > int(cfg.get("review_pack_chars") or 40000):
            diff = "(the diff is too large for the pack — open the files you need)\n" + \
                _git(cwd, "diff", "--name-only", f"{frm}..{head}")
        pack = (f"## Review pack (kit-built: start here; open files only when the pack isn't enough)\n"
                f"Range: `{frm[:12]}..{head[:12]}`\nKit checks: {checks_summary or 'none configured'}\n\n"
                f"### Changed files\n{stat}\n\n### Diff\n```diff\n{diff}\n```\n")
        try:
            (Path(cwd) / SCRATCH / "review-pack.md").write_text(pack, encoding="utf-8")
        except Exception:
            pass
        return pack

    def full_prompt(r: str, checks_summary: str, pack_cache: dict) -> str:
        if "full" not in pack_cache:   # identical for every review session: the cached prefix
            pack_cache["full"] = head_brief + "\n" + review_pack(checks_summary)
        return (pack_cache["full"] + "\n## Your stage: review\nReview the branch against the ticket and its acceptance items. "
                "Tag findings [BLOCKER]/[MAJOR]/[MINOR]/[INFO] with file:line; only BLOCKER/MAJOR send it back. "
                "`NEEDS HUMAN:` is only for a decision a person must make." + lens(r))

    build_cost = _spent(runner, task) - start_cost     # v0.52 phase budget: what building it cost
    ok_checks, checks_summary = await kit_checks()
    if not ok_checks:
        bad, hn = [("checks", {"text": "The kit's checks are red:\n" + checks_summary})], []
    else:
        pc: dict = {}
        first, caps0 = {}, {}
        for r in reviewers:
            # v0.80.72 a ticket that runs again: a review that already passed reads only what came after its PASS (it read
            # the whole ticket again in v0.80.70); one that never passed reads everything
            was = ledger_pass(runner.workdir, ticket_id, PASS_NAMES.get(r) or [ledger_name(r)], cwd) if kept else ""
            if was and was == head:
                passed_at[r] = head
                log.append(f"### {r}: passed at {head[:12]} in an earlier run — nothing new to read")
            elif was:
                passed_at[r] = was
                first[r], caps0[r] = delta_prompt(r), "delta"
            else:
                first[r] = full_prompt(r, checks_summary, pc)
        bad, hn = (await review_round(first, caps0)) if first else ([], [])
        if escalated["why"] and "security-auditor" not in reviewers:
            ledger_append(runner.workdir, ticket_id, [f"kit: the code review asked for a security review — {escalated['why']}"])
            log.append(f"### security review called in by the code review: {escalated['why']}")
            reviewers.append("security-auditor")
            b2, h2 = await review_round({"security-auditor": full_prompt("security-auditor", checks_summary, pc)
                                         + f"\n\nThe code reviewer asked for this review: {escalated['why']}\n"})
            bad, hn = bad + b2, hn + h2
    rounds = 0
    fps: list[str] = []
    qa_done = bool(kept and ledger_pass(runner.workdir, ticket_id, ["qa"], cwd))   # v0.80.72 QA passed in an earlier run
    while True:
        if hn:
            return _handoff(ticket_id, branch, head, "a reviewer needs a human decision", hn, runner.workdir)
        gaps: list[str] = []
        # qa after a clean review (once; a later rework is covered by the delta checks + the kit's tests)
        if not bad and not qa_done and "qa" in roles and "qa" not in skip:
            q = await stage("qa", head_brief + f"\n## Your stage: QA\nTest branch `{branch}` at {head[:12]} independently. "
                            "You are read-only: don't edit or commit tracked files. For an interactive UI, include a "
                            "keyboard pass (focus after each re-rendering action; typing never pulled into another field). "
                            "List untested behaviour as `TEST-GAP:` lines." + _qa_ev.brief(runner.workdir, ticket_text)
                            + _qa_build_note(runner.workdir, cwd, ticket_id, branch)
                            + " End with FINAL: PASSED or FINAL: FAILED <summary>.")
            try:
                _qa_ev.collect(runner.workdir, cwd, ticket_id)
            except Exception:
                pass
            if not q["verdict"]:
                raise Exceptional("qa: no FINAL line", ctx("the qa reply could not be read"))
            if q["verdict"] not in ("PASSED", "PASS"):
                bad.append(("qa", q))
            else:
                qa_done = True
                ledger_append(runner.workdir, ticket_id, [f"qa: PASS {head[:12]} (kit pipeline)"])
                gaps = test_gaps(q["text"])
            moved = _git(cwd, "rev-parse", "HEAD")
            if moved and moved != head:
                # QA committed despite the rule: treat it like a fix — every reviewer checks that diff
                head = moved
                bad2, hn = await delta_round(reviewers)
                bad += bad2
                if hn:
                    continue
        # QA passed and listed untested behaviour (v0.28). v0.80.69: the coder's own session writes those tests (it has the
        # code in its context); the separate test-writer stage and the review of its tests are opt-in (gap_tests)
        gap_mode = str(cfg.get("gap_tests") or "coder").lower()
        if not bad and gaps and gap_mode == "off":
            ledger_append(runner.workdir, ticket_id, [f"NOTE: test gap (not written, pipeline.gap_tests off): {g}" for g in gaps[:10]])
            gaps = []
        if not bad and gaps:
            prev = head
            gap_ask = ("QA passed the branch and listed behaviour without tests:\n" + "\n".join(gaps[:20]) + "\n"
                       + ("" if "craft" in cfg["ablate"] else _craft.TESTS) + "Write only those tests (test files only — never "
                       "source), run the whole suite, commit with a `test:` message. End with FINAL: BUILT <commit sha> or "
                       "FINAL: BLOCKED <reason>.")
            if gap_mode == "coder" and sid:
                j = await stage("coder", gap_ask, resume=sid)
            else:
                gap_mode = "test-writer"
                jr_agent = "test-writer" if _agent_installed(cwd, runner.workdir, "test-writer") else "coder"
                j = await stage("test-writer", head_brief + "\n## Your stage: write the missing tests\n" + gap_ask,
                                model=roles.get("test-writer") or "sonnet", agent=jr_agent)
            if j["verdict"] == "BUILT":
                head = _git(cwd, "rev-parse", "HEAD") or head
                if head != prev:
                    changed = [f for f in _git(cwd, "diff", "--name-only", f"{prev}..{head}").splitlines()
                               if not f.startswith((".brain/", ".agentickit"))]     # kit-owned notes/ledger
                    ok_c, red = await kit_checks()
                    if not ok_c:
                        bad, hn = [("checks", {"text": "The kit's checks are red after the new tests:\n" + red})], []
                    elif changed and all(is_test_path(f) for f in changed):
                        # test-only diff: the code reviewer checks the tests are real; the other PASSes carry over.
                        # v0.80.69 written by the coder itself: the kit's checks ran them and the weakened-test guard reads
                        # the diff at the merge — no second review
                        rv = [r for r in reviewers if r == "reviewer"] if gap_mode != "coder" else []
                        try:   # v0.80.6: a "test" file under a security glob (auth/tests/…, a fixture with keys) is security's to
                            # read again — its PASS is not carried to a commit it never saw
                            from .config_file import security_settings as _ss
                            from .policy import match as _pm
                            _sg = _ss(runner.workdir).get("security_globs") or []
                            if _sg and any(_pm(_sg, f) for f in changed):
                                rv += [r for r in reviewers if r == "security-auditor"]
                        except Exception:
                            rv += [r for r in reviewers if r == "security-auditor" and r not in rv]
                        carry = [r for r in reviewers if r not in rv]
                        bad, hn = (await delta_round(rv)) if rv else ([], [])
                        if not bad:
                            for r in carry:
                                passed_at[r] = head
                                ledger_append(runner.workdir, ticket_id, [
                                    f"{ledger_name(r)}: PASS {head[:12]} (carried from {prev[:12]}: test-only diff {', '.join(changed[:4])})"])
                    else:
                        bad, hn = await delta_round(reviewers)
                    if hn:
                        continue
            else:
                log.append(f"### the tests QA asked for were not added ({j['verdict'] or '?'}); QA's gaps stay as notes")
                ledger_append(runner.workdir, ticket_id, [f"NOTE: test gaps not written: {g}" for g in gaps[:10]])
        # the Stop-hook checks, run by the kit on its own RESULT — at the branch's real HEAD (v0.28)
        if not bad and getattr(runner, "donegate", None) is not None:
            head = _git(cwd, "rev-parse", "HEAD") or head
            dec, reason, _checks = runner.donegate.evaluate_complete(task.id, _result(ticket_id, branch, head, "kit pipeline"))
            if dec == "block":
                bad.append(("done-gate", {"text": f"FINAL: BLOCK {reason}", "verdict": "BLOCK", "detail": reason}))
        if not bad:
            break
        rounds += 1
        combined = "\n\n".join(f"### {r}\n{res['text'][-3000:]}" for r, res in bad)
        if rounds > int(cfg["max_rework"]):
            raise Exceptional(f"still failing after {rounds - 1} rework round(s): {', '.join(r for r, _ in bad)}",
                              ctx("reviews/qa/done-gate still fail after the rework rounds"))
        # v0.52 loop breaker: the same failure twice in a row, or rework costing more than the build (warn-first)
        trip = loop_check(combined, fps, build_cost, _spent(runner, task) - start_cost - build_cost, cfg)
        if trip:
            ledger_append(runner.workdir, ticket_id, [f"LOOP: {trip} (pipeline.loop_breaker: {cfg['loop_breaker']})"])
            log.append(f"### loop breaker: {trip}")
            from .kitlog import record as _kl
            _kl(runner.workdir, "loop", "stopped the rework" if cfg["loop_breaker"] == "on" else "warned", trip, ticket_id)
            if cfg["loop_breaker"] == "on":
                raise Exceptional(f"loop breaker: {trip}", ctx(trip))
        if any(r == "qa" for r, _ in bad):
            qa_done = False      # QA failed last time: it re-tests the fix
        if rounds >= 2:
            review_on_heavy("the second rework round")
        reviewed_at = head
        c = await stage("coder", "Review sent the work back. Fix exactly these BLOCKER/MAJOR findings (and SPEC gaps), "
                        "re-run the tests that cover the changed code, commit, and name those tests and their result.\n\n"
                        + combined + "\n\nEnd with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.", resume=sid)
        if needs_human(c["text"]):
            return _handoff(ticket_id, branch, head, "the coder needs a human decision", needs_human(c["text"]), runner.workdir)
        if c["verdict"] != "BUILT":
            raise Exceptional(f"coder (rework): {c['verdict'] or 'no FINAL line'} {c['detail']}", ctx("the coder could not fix the findings"))
        sid = c.get("session_id") or sid
        head = _head(cwd, c["detail"])
        ok_checks, red = await kit_checks()
        if not ok_checks:
            bad, hn = [("checks", {"text": "The kit's checks are red:\n" + red})], []
            continue
        prompts, caps_by, pc = {}, {}, {}
        for r in reviewers:
            if r not in passed_at and r not in open_findings:   # never reviewed yet (checks were red): full review
                prompts[r] = full_prompt(r, red, pc)
                continue
            if r in open_findings:   # scoped re-review of its own findings
                prompts[r] = (head_brief + f"\n## Your stage: RE-REVIEW\nYour findings:\n{open_findings[r]}\n"
                              f"Fix base: {flagged_at.get(r, reviewed_at)[:12]} · new head: {head[:12]}. Check only those findings and "
                              f"the fix diff (`git diff {flagged_at.get(r, reviewed_at)[:12]}..{head[:12]}`)." + lens(r))
            else:                    # it passed before: a delta check keeps its PASS current
                prompts[r] = delta_prompt(r)
            caps_by[r] = "delta"
        bad, hn = await review_round(prompts, caps_by)
    return {"kind": "result", "text": _result(ticket_id, branch, head, f"kit pipeline: {len(log)} stage sessions, {rounds} rework round(s)")}


def _lang_rules(runner, cwd: Path, cfg: dict) -> str:
    out = ""
    if int(cfg.get("language_lenses") or 0) and "lang" not in cfg["ablate"]:
        try:
            from . import lenses as _ln
            for lg in _ln.repo_langs(cwd):
                sec = _ln.section(runner.workdir, lg, "Coder rules")
                if sec:
                    out += f"\n### {lg}\n{sec}\n"
        except Exception:
            pass
    return out


def _off(v) -> bool:
    return str(v or "").strip().lower() in ("", "none", "off", "no", "false")


def _proof_brief(workdir) -> str:
    """v0.80.75 what the coder is told about the proof checks (empty when the proof feature is off)."""
    try:
        from . import ext as _ext
        return _ext.call("proof.brief", workdir, default="") or ""
    except Exception:
        return ""


def _review_on(cfg: dict, roles: dict) -> bool:
    return bool(cfg.get("lean_review")) and "reviewer" in roles


async def _proof_check(runner, ticket_id: str, cwd: Path, base: str, head: str, checks_runner) -> dict | None:
    """v0.80.75 contract + mutation (proof.py, through ext), no rework. None when the proof feature is off or there is
    nothing to run the tests with. v0.80.76 the two run at once (each in its own throwaway copies)."""
    from . import ext as _ext
    w = runner.workdir
    if not _ext.has("proof.contract", w):
        return None
    try:
        entries = list(checks_runner._cfg().get("pre_merge") or [])
    except Exception:
        entries = []
    if not entries:
        ledger_append(w, ticket_id, ["PROOF: skipped — no pre-merge checks to run the tests with"])
        return None
    contract, mutation = await asyncio.gather(
        asyncio.to_thread(_ext.call, "proof.contract", w, cwd, base, head, ticket_id, entries),
        asyncio.to_thread(_ext.call, "proof.mutation", w, cwd, base, head, ticket_id, entries))
    return {"contract": contract, "mutation": mutation, "entries": entries,
            "text": _ext.call("proof.rework", w, contract, mutation, default="") or ""}


async def _proof_recheck(runner, ticket_id: str, cwd: Path, base: str, head: str, st: dict) -> dict:
    """After the rework: the same flips again (only the ones that survived) and the contract proven again."""
    from . import ext as _ext
    w = runner.workdir
    contract, mutation, entries = st["contract"], st["mutation"], st["entries"]

    async def none():
        return None
    again_m, again_c = await asyncio.gather(
        asyncio.to_thread(_ext.call, "proof.mutation", w, cwd, base, head, ticket_id, entries, mutation["survived"])
        if mutation and mutation.get("survived") else none(),
        asyncio.to_thread(_ext.call, "proof.contract", w, cwd, base, head, ticket_id, entries)
        if contract and contract.get("state") in ("green", "none") else none())
    if again_m and again_m.get("state") != "error":
        mutation = {**mutation, "killed": mutation.get("killed", 0) + again_m.get("killed", 0),
                    "survived": again_m.get("survived") or []}
    if again_c and again_c.get("state") != "error":
        contract = again_c
    return {**st, "contract": contract, "mutation": mutation}


def _proof_ledger(runner, ticket_id: str, st: dict | None, after: bool, log: list) -> None:
    if not st:
        return
    from . import ext as _ext
    for name in ("contract", "mutation"):
        r = st.get(name)
        if r:
            log.append(f"### proof {name}: {r.get('state')} — {r.get('detail', '')}")
    ledger_append(runner.workdir, ticket_id, [_ext.call("proof.ledger", runner.workdir, st["contract"], st["mutation"], after)])


async def _lean_proof(runner, ticket_id: str, cwd: Path, base: str, head_now, checks_runner, fix, log: list) -> bool:
    """v0.80.75 contract + mutation with one rework (kept for callers outside lean's combined round)."""
    st = await _proof_check(runner, ticket_id, cwd, base, head_now(), checks_runner)
    if not st:
        return True
    if not st["text"]:
        _proof_ledger(runner, ticket_id, st, False, log)
        return True
    if not await fix("The kit checked your tests and found gaps:\n" + st["text"], "proof rework"):
        _proof_ledger(runner, ticket_id, st, True, log)
        return False
    _proof_ledger(runner, ticket_id, await _proof_recheck(runner, ticket_id, cwd, base, head_now(), st), True, log)
    return True


AC_RE = re.compile(r"^\s*[-*]?\s*AC:\s*(.+?)\s+[—–-]+\s*(met|partly|not(?: met)?)\b\s*(?:[—–-]+\s*(.*))?$", re.I | re.M)


def acceptance_marks(text: str) -> dict:
    """v0.80.76 the reviewer's acceptance checklist: {met, partly, not, open: [item lines not met]}."""
    out = {"met": 0, "partly": 0, "not": 0, "open": []}
    for m in AC_RE.finditer(text or ""):
        k = m.group(2).lower().split()[0]
        out[k] += 1
        if k != "met":
            out["open"].append(f"{m.group(1).strip()[:160]} — {k}")
    return out


def _verify_brief(workdir) -> str:
    try:
        from . import ext as _ext
        return _ext.call("proof.verify_brief", workdir, default="") or ""
    except Exception:
        return ""


REVIEW_RULES = ("\n## How to review\n"
                "1. Acceptance first. For every acceptance item of the ticket write one line "
                "`AC: <item> — met|partly|not — <evidence>`; evidence is a test name, a command you ran and what it "
                "printed, or file:line. An item you could not check is `partly`. Any `partly` or `not` means REWORK.\n"
                "2. Findings must be proven. A [BLOCKER] or [MAJOR] names a failing test or a command you ran with its "
                "output, or the exact file:line and the input that breaks it. A finding you can't prove that way is "
                "[MINOR] — it does not send the work back.\n"
                "3. Tag each finding with the general rule it breaks, short and reusable: `(rule: unchecked-error)`, "
                "`(rule: missing-input-validation)`. The kit counts them: a rule that keeps coming back becomes a check.\n"
                "Flag correctness gaps, not style.")


def _review_prompt(cwd: Path, base: str, head: str, cfg: dict, head_brief: str, sec_req: bool, verify: str) -> str:
    diff = _git(cwd, "diff", f"{base}..{head}", "--", ".", ":(exclude).brain", ":(exclude).agentickit*")
    stat = _git(cwd, "diff", "--stat", f"{base}..{head}", "--", ".", ":(exclude).brain", ":(exclude).agentickit*")
    if len(diff) > int(cfg.get("review_pack_chars") or 40000):
        diff = "(the diff is too large for the pack — open the files you need)\n" + _git(cwd, "diff", "--name-only", f"{base}..{head}")
    sec = ("\n## Also check (security)\nThis ticket's security review is yours too: secrets, input handling, injection, "
           "auth and permissions, unsafe file / shell / network use in the changed code. A security problem is a [BLOCKER].\n"
           if sec_req else SEC_QUICK)
    return (head_brief + verify + f"\n## Review pack (kit-built: start here; open files only when the pack isn't enough)\n"
            f"Range: `{base[:12]}..{head[:12]}` — the kit's checks are green on it.\n\n### Changed files\n{stat}\n\n"
            f"### Diff\n```diff\n{diff}\n```\n"
            "\n## Your stage: review (the only one)\nOne builder wrote this; you are the only reviewer. Review the branch "
            "against the ticket and its acceptance items: is every item done and tested, is anything wrong or missing? "
            "Tag findings [BLOCKER]/[MAJOR]/[MINOR]/[INFO] with file:line; only BLOCKER/MAJOR send it back. "
            "`NEEDS HUMAN:` only for a decision a person must make." + REVIEW_RULES + sec +
            "\nEnd with FINAL: PASS or FINAL: REWORK <findings>.")


def _review_read(runner, ticket_id: str, r: dict, name: str, head: str) -> str:
    """PASS | REWORK | '' from a review reply; a PASS with acceptance items not met is a REWORK (the kit's rule)."""
    v = r.get("verdict") or ""
    ac = acceptance_marks(r.get("text") or "")
    if ac["met"] or ac["partly"] or ac["not"]:
        ledger_append(runner.workdir, ticket_id, [f"ACCEPTANCE: {ac['met']} met, {ac['partly']} partly, {ac['not']} not ({head[:12]})"])
    if v in ("PASS", "PASSED", "ACCEPTED"):
        if ac["open"]:
            r["text"] = (r.get("text") or "") + "\n\nThe kit: acceptance items not met — " + "; ".join(ac["open"][:8])
            return "REWORK"
        return "PASS"
    return "REWORK" if v else ""


async def _lean_review(runner, ticket_id: str, cwd: Path, base: str, head_now, cfg: dict, head_brief: str,
                       sec_req: bool, stage, fix, log: list, trail: list) -> tuple[str, str]:
    """v0.80.75 lean's one review session with one rework (kept for callers outside lean's combined round)."""
    first = await _review_first(runner, ticket_id, cwd, base, head_now(), cfg, head_brief, sec_req, stage, trail)
    if first["verdict"] != "REWORK":
        return first["verdict"], first["esc"]
    good = await fix("The review sent it back:\n" + (first["r"].get("text") or "")[-3000:], "review rework")
    return await _review_after(runner, ticket_id, first, good, head_now(), cfg, stage, trail), first["esc"]


async def _review_first(runner, ticket_id: str, cwd: Path, base: str, head: str, cfg: dict, head_brief: str,
                        sec_req: bool, stage, trail: list) -> dict:
    model = str(cfg.get("lean_review_model") or "")
    name = "review+security" if sec_req else "review"
    r = await stage("reviewer", _review_prompt(cwd, base, head, cfg, head_brief, sec_req, _verify_brief(runner.workdir)),
                    model=model, effort=str(cfg.get("lean_effort") or ""))
    esc = ""
    if not sec_req:
        m = SEC_ESC_RE.search(r.get("text") or "")
        esc = (m.group(1).strip()[:300] or "the code review asked for it") if m else ""
    v = _review_read(runner, ticket_id, r, name, head)
    try:   # v0.80.76 tagged findings → a check, once a rule keeps coming back
        from . import ext as _ext
        for hit in _ext.call("proof.note_findings", runner.workdir, ticket_id, r.get("text") or "", default=[]) or []:
            _rule_alert(runner, hit)
    except Exception:
        pass
    if v == "PASS":
        ledger_append(runner.workdir, ticket_id, [f"{name}: PASS {head[:12]} (lean)"])
        trail.append("review PASS")
    elif not v:
        trail.append("review unreadable")
        ledger_append(runner.workdir, ticket_id, [f"{name}: no verdict (lean) — the review reply had no FINAL line"])
    return {"r": r, "verdict": v, "esc": esc, "name": name, "head": head, "model": model}


async def _review_after(runner, ticket_id: str, first: dict, good: bool, new: str, cfg: dict, stage, trail: list) -> str:
    """The reviewer's own session checks only the fix's diff."""
    name, head = first["name"], first["head"]
    if not good:
        ledger_append(runner.workdir, ticket_id, [f"{name}: REWORK open (lean) — the fix did not get the checks green"])
        return "REWORK"
    d = await stage("reviewer", f"The builder fixed your findings: `git diff {head[:12]}..{new[:12]}`. Check only that "
                    "diff: are your BLOCKER/MAJOR findings and the acceptance items you marked partly / not resolved, "
                    "without new problems? Prove anything still open the same way. End with FINAL: PASS or "
                    "FINAL: REWORK <what is still open>.", resume=first["r"].get("session_id") or "", model=first["model"],
                    effort=str(cfg.get("lean_effort") or ""))
    if _review_read(runner, ticket_id, d, name, new) == "PASS":
        ledger_append(runner.workdir, ticket_id, [f"{name}: PASS {new[:12]} (lean, after one rework)"])
        trail.append("review PASS after rework")
        return "PASS"
    ledger_append(runner.workdir, ticket_id, [f"{name}: REWORK open (lean) — still open after one round: "
                                              + (d.get("detail") or "")[:200]])
    trail.append("review still open after one round")
    return "REWORK"


def _rule_alert(runner, hit: dict) -> None:
    """A review rule seen on `proof.rule_after` tickets: ask the owner once to make it a check (never done for them)."""
    try:
        from . import alerts as _al
        _al.add(runner.workdir, "alert", f"Review keeps finding “{hit['rule']}” — make it a check?",
                f"The reviewer flagged “{hit['rule']}” on {len(hit['tickets'])} tickets ({', '.join(hit['tickets'][-5:])}). "
                "A lint rule or a pre-merge command would catch it on every change without a review. Example: "
                f"{hit.get('example', '')[:200]}", task_id="kit")
    except Exception:
        pass


WAIT_RE = re.compile(r"^\s*FINAL:\s*WAITING\s+(\S+)\s+UNTIL\s+(.+?)(?:\s+MAX\s+(\d+))?\s*$", re.M)
WAIT_BRIEF = ("\n## Long jobs: let the kit wait\nWhen a command takes minutes (a long render, a model download, a slow "
              "suite), start it in the background with its output to a file under `.agentickit-scratch/`, then end your "
              "turn with `FINAL: WAITING <file> UNTIL <regex> [MAX <minutes>]`. The kit watches the file without using "
              "tokens and resumes you with its last lines when the regex matches, the process stops writing, or MAX "
              "passes. Don't sleep or poll in a loop yourself.\n")
TEST_BRIEF = ("\n## Running tests\n`afk test` runs the project's test checks on only the packages you changed and prints "
              "just the failures — use it in your loop; the kit runs the full checks on your commit.\n")


async def _lean_wait(cwd: Path, c: dict, cap_min: int) -> str:
    """v0.80.76 FINAL: WAITING <file> UNTIL <regex> [MAX <min>] — the kit waits (no tokens), returns the resume text."""
    m = WAIT_RE.search(c.get("text") or "")
    if not m:
        return ""
    from . import waitcmd as _wc
    f = Path(m.group(1))
    if not f.is_absolute():
        f = Path(cwd) / f
    try:   # only a file inside the ticket's worktree
        f.resolve().relative_to(Path(cwd).resolve())
    except (ValueError, OSError):
        return (f"The kit waits only on a file inside the worktree; `{m.group(1)}` is not. Write the job's output under "
                "`.agentickit-scratch/` and end with FINAL: WAITING again, or continue and end with FINAL: BUILT / BLOCKED.")
    try:
        re.compile(m.group(2))
        until = m.group(2)
    except re.error:
        until = re.escape(m.group(2))
    limit = max(1, min(int(m.group(3) or cap_min), cap_min)) * 60
    t0 = time.time()
    res: dict = {}
    while time.time() - t0 < limit:
        left = max(1, int(limit - (time.time() - t0)))
        res = await asyncio.to_thread(_wc.wait, str(f), until, 0, min(540, left), 300, 40)
        if res.get("status") != "timeout":
            break
    why = {"matched": "the pattern appeared", "quiet": "the file stopped changing for 5 min",
           "missing": "the file never appeared", "exited": "the process ended"}.get(res.get("status"), "the wait ran out")
    tail = res.get("tail") or ""
    return (f"The kit waited on `{m.group(1)}` ({why}, {round((time.time() - t0) / 60, 1)} min). Last lines:\n```\n"
            f"{tail[-3000:]}\n```\nContinue the ticket. End with FINAL: BUILT <commit sha>, FINAL: WAITING … again, or "
            "FINAL: BLOCKED <reason>.")


async def _lean(runner, task, ticket_id: str, cwd: Path, cfg: dict, roles: dict, head_brief: str, ctx_pack: str,
                ticket_text: str, security_line: str, branch: str, base: str, stage, log: list) -> dict:
    """v0.49 lean mode: one coder session (cheap model), the kit's checks decide, one escalation on red.
    v0.80.76 the proof and the review run at once and their findings go back in one rework; long jobs wait in the kit."""
    from . import craft as _craft
    first = str(cfg.get("lean_model") or roles.get("coder") or "sonnet")
    esc = "" if _off(cfg.get("lean_escalate")) else str(cfg.get("lean_escalate"))
    fixes = max(0, int(cfg.get("lean_fix_rounds") or 0))
    effort = str(cfg.get("lean_effort") or "")
    waits_cap = max(1, int(cfg.get("lean_waits") or 20))
    checks_runner = getattr(runner, "checks", None)
    lang_rules = _lang_rules(runner, cwd, cfg)
    brief = (head_brief + ctx_pack + (f"\n## Language rules\n{lang_rules}" if lang_rules else "")
             + ("" if "craft" in cfg["ablate"] else _craft.coder_rules(ticket_text))
             + _proof_brief(runner.workdir) + _verify_brief(runner.workdir) + TEST_BRIEF + WAIT_BRIEF
             + "\n## Your job: the whole ticket\nYou are the only builder on this ticket — no designer or QA comes after "
               "you; the kit runs the project's checks on your commit and they decide whether it merges"
             + (", and one reviewer reads your diff. " if _review_on(cfg, roles) else ". ")
             + "Read what you need, implement the ticket with tests for the behaviour it adds, run the project's tests, "
               "commit on the branch above. When something is ambiguous, choose the most reasonable reading, say which "
               "in your summary, and keep going; `NEEDS HUMAN:` only for a decision no reading can settle. "
               "Never write review or security lines in the ledger yourself — the kit's reviewers do. "
               "End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.")

    async def checks() -> tuple[bool, str]:
        if checks_runner is None:
            return True, "no checks configured"
        try:
            res = await checks_runner.run_pre_merge(task.id, ticket_id, str(cwd), branch)
        except Exception as e:
            return True, f"checks could not run: {e}"
        if res.get("ok", True):
            return True, "; ".join(f"{i.get('name')}: {i.get('summary')}" for i in res.get("items") or []) or "no checks configured"
        _env_hold(res, ticket_id)
        try:
            return False, checks_runner.red_brief_section(res)
        except Exception:
            return False, "\n".join(f"{i.get('name')}: {i.get('summary')}\n{i.get('tail', '')}" for i in res.get("items") or [] if not i.get("ok"))

    def infra(c: dict, model: str) -> None:
        """A session that died (usage limit, crash, no reply) is not a verdict on the code: hand it to the normal
        failure path (the manager run that follows hits the same wall and the run pauses / fails as infra)."""
        t = c.get("text") or ""
        from .failures import is_limit_stop
        if (not c["verdict"] and (not t.strip() or is_limit_stop("", t[-2000:]))) or (c.get("rc") not in (0, None) and not c["verdict"]):
            raise Exceptional(f"lean coder session on {model} failed: {t[-200:] or 'no reply'}",
                              "## The kit's lean coder session did not run (no reply / usage limit). Do the ticket.")

    async def code(prompt: str, model: str, resume: str = "") -> dict:
        """One coder turn; a WAITING turn is waited on by the kit (no tokens) and resumed, up to `lean_waits` minutes."""
        c = await stage("coder", prompt, resume=resume, model=model, effort=effort)
        spent = 0.0
        while c.get("verdict") == "WAITING" and c.get("session_id") and spent < waits_cap:
            t0 = time.time()
            nxt = await _lean_wait(cwd, c, int(max(1, waits_cap - spent)))
            spent += (time.time() - t0) / 60
            if not nxt:
                break
            ledger_append(runner.workdir, ticket_id, [f"WAIT: {(WAIT_RE.search(c.get('text') or '') or [''])[0].strip()[:200]}"])
            c = await stage("coder", nxt, resume=c["session_id"], model=model, effort=effort)
        return c

    async def attempt(model: str, prompt: str, resume: str = "") -> tuple[dict, bool, str]:
        c = await code(prompt, model, resume)
        infra(c, model)
        if needs_human(c["text"]):
            return c, False, "NEEDS_HUMAN"
        if c["verdict"] != "BUILT":
            return c, False, f"the coder stopped: {c['verdict'] or 'no FINAL line'} {c['detail']}"[:400]
        ok, red = await checks()
        rounds = 0
        while not ok and rounds < fixes:
            rounds += 1
            c = await code("The kit's checks are red on your commit:\n" + red +
                           "\n\nFix it, re-run the tests, commit. End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.",
                           model, c.get("session_id") or "")
            infra(c, model)
            if needs_human(c["text"]):
                return c, False, "NEEDS_HUMAN"
            if c["verdict"] != "BUILT":
                return c, False, f"the coder stopped while fixing: {c['verdict'] or 'no FINAL line'} {c['detail']}"[:400]
            ok, red = await checks()
        return c, ok, red

    c, ok, red = await attempt(first, brief)
    used = first   # v0.80.66 later fix rounds stay on the model that did the work (they went to the escalation model)
    trail = [f"lean: {first} → {'checks green' if ok else 'not green'}"]
    if red == "NEEDS_HUMAN":
        return _handoff(ticket_id, branch, _git(cwd, "rev-parse", "HEAD") or base, "the coder needs a human decision",
                        needs_human(c["text"]), runner.workdir)
    if not ok and esc and esc != first:
        log.append(f"### lean: escalating to {esc}: {red[:300]}")
        c, ok, red = await attempt(esc, brief + f"\n\n## Where it stands\nA first attempt (on {first}) left the branch at "
                                   f"`{_git(cwd, 'rev-parse', '--short', 'HEAD')}` and did not get the checks green:\n{red[-3000:]}\n"
                                   "Continue from the branch as it is — keep what works, fix what doesn't, finish the ticket.")
        used = esc
        trail.append(f"escalated to {esc} → {'checks green' if ok else 'not green'}")
        if red == "NEEDS_HUMAN":
            return _handoff(ticket_id, branch, _git(cwd, "rev-parse", "HEAD") or base, "the coder needs a human decision",
                            needs_human(c["text"]), runner.workdir)
    head = _git(cwd, "rev-parse", "HEAD") or base
    security_line = security_now(runner.workdir, cwd, base, security_line)
    sec_req = (security_line or "").upper().startswith("REQUIRED")

    async def fix(text: str, what: str) -> bool:
        """Findings back to the coder's own session; True when it built and the checks are green again."""
        nonlocal c, head
        if not c.get("session_id"):
            return False
        c = await code(text + "\n\nFix it, re-run the tests, commit. End with FINAL: BUILT <commit sha> or "
                       "FINAL: BLOCKED <reason>.", used, c["session_id"])
        infra(c, used)
        if c["verdict"] != "BUILT":
            trail.append(f"{what} → coder stopped ({c['verdict'] or 'no FINAL line'})")
            return False
        good, red2 = await checks()
        head = _git(cwd, "rev-parse", "HEAD") or head
        trail.append(f"{what} → {'green' if good else 'not green'}")
        if not good:
            log.append(f"### lean: checks red after {what}: {red2[:300]}")
        return good

    # v0.80.76 one combined round: the proof (no model: contract red before the change, flipped operators caught) and
    # the one review run at once on the same commit; their findings go back to the coder in ONE rework, then the
    # re-proof and the reviewer's check of the fix run at once. Weak tests after that → an amber row at the merge gate.
    reviewed_sec = False
    if ok:
        async def none():
            return None
        proof_on = checks_runner is not None
        review_on = _review_on(cfg, roles)
        try:
            st, first_r = await asyncio.gather(
                _proof_check(runner, ticket_id, cwd, base, head, checks_runner) if proof_on else none(),
                _review_first(runner, ticket_id, cwd, base, head, cfg, head_brief, sec_req, stage, trail) if review_on else none(),
                return_exceptions=True)
        except Exception as e:   # pragma: no cover - gather with return_exceptions does not raise
            st, first_r = e, None
        if isinstance(st, BaseException):
            log.append(f"### proof skipped: {st}")
            st = None
        if isinstance(first_r, BaseException):
            if isinstance(first_r, Exceptional):
                raise first_r
            log.append(f"### review failed: {first_r}")
            first_r = None
        parts, whats = [], []
        if first_r and first_r["verdict"] == "REWORK":
            parts.append("The review sent it back:\n" + (first_r["r"].get("text") or "")[-3000:])
            whats.append("review")
        if st and st["text"]:
            parts.append("The kit checked your tests and found gaps:\n" + st["text"])
            whats.append("proof")
        if parts:
            good = await fix("\n\n".join(parts), " + ".join(whats) + " rework")
            new = head
            recheck = (_proof_recheck(runner, ticket_id, cwd, base, new, st) if good and st and st["text"] else none())
            delta = (_review_after(runner, ticket_id, first_r, good, new, cfg, stage, trail)
                     if first_r and first_r["verdict"] == "REWORK" else none())
            st2, verdict2 = await asyncio.gather(recheck, delta)
            _proof_ledger(runner, ticket_id, st2 or st, bool(st and st["text"]), log)
            verdict = verdict2 if first_r and first_r["verdict"] == "REWORK" else (first_r or {}).get("verdict", "")
            if not good:
                ok, _red = await checks()   # a green run at the same commit is reused
        else:
            _proof_ledger(runner, ticket_id, st, False, log)
            verdict = (first_r or {}).get("verdict", "")
        if first_r:
            reviewed_sec = sec_req and verdict == "PASS"
            if first_r["esc"] and not sec_req:
                security_line = f"REQUIRED — the code review asked for it: {first_r['esc']}"
                sec_req = True
                ledger_append(runner.workdir, ticket_id, [f"SECURITY: ESCALATED by the code review — {first_r['esc']}"])
        head = _git(cwd, "rev-parse", "HEAD") or head
        if not sec_req:   # v0.80.76 the rework may have added risky code (a test that starts a process): look again
            security_line = security_now(runner.workdir, cwd, base, security_line)
            sec_req = (security_line or "").upper().startswith("REQUIRED")

    async def audit() -> bool:
        """The security review of the branch as it is now; True when it passed (after at most one fix)."""
        nonlocal head
        a = await stage("security-auditor", head_brief + f"\n## Your stage: security review\nReview `git diff {base[:12]}..{head[:12]}` "
                        "for security problems only. A [BLOCKER]/[MAJOR] needs proof: the exact file:line and the input "
                        "that exploits it, or a command you ran. Tag findings [BLOCKER]/[MAJOR]/[MINOR]; only "
                        "BLOCKER/MAJOR send it back. End with FINAL: PASS or FINAL: REWORK <findings>.", effort=effort)
        if a["verdict"] in ("PASS", "PASSED", "ACCEPTED"):
            ledger_append(runner.workdir, ticket_id, [f"security: PASS {head[:12]} (lean)"])
            trail.append("security PASS")
            return True
        if not c.get("session_id"):
            return False
        before = head
        if not await fix("The security review sent it back:\n" + a["text"][-3000:], "security rework"):
            return False
        d = await stage("security-auditor", f"The builder fixed your findings: `git diff {before[:12]}..{head[:12]}`. "
                        "Are they resolved, without new problems? End with FINAL: PASS or FINAL: REWORK <what is open>.",
                        resume=a.get("session_id") or "", effort=effort)
        if d["verdict"] in ("PASS", "PASSED", "ACCEPTED"):
            ledger_append(runner.workdir, ticket_id, [f"security: PASS {head[:12]} (lean, after one rework)"])
            trail.append("security PASS after rework")
            return True
        ledger_append(runner.workdir, ticket_id, [f"security: REWORK open (lean) — {(d.get('detail') or '')[:200]}"])
        return False

    audited = False
    if ok and "security-auditor" in roles and sec_req and not reviewed_sec:
        ok = await audit() or ok
        audited = True
        head = _git(cwd, "rev-parse", "HEAD") or head
    if ok and getattr(runner, "donegate", None) is not None:
        dec, reason, ck = runner.donegate.evaluate_complete(task.id, _result(ticket_id, branch, head, "lean"))
        sec_block = dec == "block" and any(isinstance(x, dict) and x.get("id") == "security" and not x.get("ok")
                                           for x in (ck or []))
        if sec_block and "security-auditor" in roles and not audited:
            # v0.80.76 a missing security pass is the auditor's job, never a line the coder writes about its own work
            await audit()
            head = _git(cwd, "rev-parse", "HEAD") or head
            trail.append("done-gate → security review")
        elif dec == "block" and not sec_block and c.get("session_id"):
            c3 = await code(f"The kit's done-gate blocked the RESULT: {reason}\nFix that, commit. "
                            "End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.", used, c["session_id"])
            head = _git(cwd, "rev-parse", "HEAD") or head
            trail.append(f"done-gate fix → {c3['verdict'] or '?'}")
    ledger_append(runner.workdir, ticket_id, [" · ".join(trail) + f" ({head[:12]})"])
    return {"kind": "result", "text": _result(ticket_id, branch, head, "lean: " + " · ".join(trail))}

SCRATCH = ".agentickit-scratch"
_NOTE_RE = re.compile(r"^\s*NEEDS HUMAN:\s*\[(?:INFO|MINOR)\]\s*", re.I)
TEST_GAP_RE = re.compile(r"^\s*[-*]?\s*TEST-GAP:\s*(.+)$", re.M)
_SPEC_HINT = re.compile(r"\b[\w./-]*spec[\w./-]*\.(md|txt|rst)\b|\bspecification\b|^\s*spec:\s*\S", re.I | re.M)
_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]+\.py$|_test\.[a-z]+$|\.(test|spec)\.[a-z0-9]+$", re.I)


def has_spec(ticket_text: str) -> bool:
    """The ticket points at a full specification (a SPEC file, `spec:` line, 'specification')."""
    return bool(_SPEC_HINT.search(ticket_text or ""))


def test_gaps(text: str) -> list[str]:
    return [f"TEST-GAP: {m.group(1).strip()}" for m in TEST_GAP_RE.finditer(text or "")]


def is_test_path(path: str) -> bool:
    return bool(_TEST_PATH.search((path or "").replace("\\", "/")))


def _agent_body(cwd: Path, workdir: Path, name: str) -> str:
    """An agent definition's instructions without its front matter (a review lens carries them)."""
    for d in (cwd, workdir):
        p = Path(d) / ".claude" / "agents" / f"{name}.md"
        if p.exists():
            t = p.read_text(encoding="utf-8", errors="replace")
            if t.startswith("---"):
                end = t.find("\n---", 3)
                if end != -1:
                    t = t[end + 4:]
            return t.strip()[:4000]
    return {"security-auditor": "Security: secrets, injection/XSS, unsafe input handling, auth, dependencies. "
            "Tag findings BLOCKER/MAJOR/MINOR/INFO with file:line.",
            "ux-reviewer": "UX: accessibility (labels, focus, contrast, 44 px targets), layout at 360 px, copy, states."}.get(name, "")


def _agent_installed(cwd: Path, workdir: Path, name: str) -> bool:
    return any((Path(d) / ".claude" / "agents" / f"{name}.md").exists() for d in (cwd, workdir))


def _scratch(cwd: Path) -> None:
    """v0.28: a git-ignored scratch dir inside the worktree (the guard blocks writes outside it, so agents
    used to fight over Temp paths and re-write the same throwaway harness)."""
    try:
        common = _git(cwd, "rev-parse", "--git-common-dir")
        if not common:
            return
        cp = Path(common) if Path(common).is_absolute() else (Path(cwd) / common)
        ex = cp / "info" / "exclude"
        ex.parent.mkdir(parents=True, exist_ok=True)
        cur = ex.read_text(encoding="utf-8") if ex.exists() else ""
        if f"/{SCRATCH}/" not in cur:
            with open(ex, "a", encoding="utf-8") as fh:
                fh.write(("" if cur.endswith("\n") or not cur else "\n") + f"/{SCRATCH}/\n")
        (Path(cwd) / SCRATCH).mkdir(exist_ok=True)
    except Exception:
        pass


def _head(cwd: Path, detail: str) -> str:
    """The commit the coder reported, verified against the branch HEAD (HEAD wins when they differ)."""
    head = _git(cwd, "rev-parse", "HEAD")
    m = SHA_RE.search(detail or "")
    if m and head.startswith(m.group(0)):
        return head
    return head or (m.group(0) if m else "")


def _result(ticket: str, branch: str, commit: str, summary: str) -> str:
    return (f"RESULT: COMPLETE\nTICKET: {ticket}\nBRANCH: {branch}\nCOMMIT: {commit[:12]}\nSUMMARY: {summary}")


HUB_Q = "Similar work exists in another project on this PC —"


def best_of(workdir: Path, ticket: str, cap: int = 3) -> int:
    """v0.47: N from the ticket's `best_of: N` detail line (1 = off), capped."""
    try:
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(ticket)
        m = re.search(r"^\s*best[_-]of\s*:\s*(\d+)", (getattr(t, "detail", "") or "") if t else "", re.M | re.I)
        return max(1, min(int(m.group(1)), max(1, cap))) if m else 1
    except Exception:
        return 1


def hub_query(workdir: Path, ticket: str, fallback: str = "") -> str:
    """The ticket's own words (title + detail) — the package around it would dilute the match strength."""
    try:
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(ticket)
        if t:
            det = "\n".join(l for l in (getattr(t, "detail", "") or "").splitlines()
                            if not re.match(r"\s*(module|tier|deps|task|kind|lane|epic|status|priority|best[_-]of)\s*:", l, re.I))
            return f"{getattr(t, 'title', '')}\n{det}".strip()
    except Exception:
        pass
    return (fallback or "")[:600]


def _hub_asked(workdir: Path, ticket: str) -> bool:
    """Asked (or noted) once per ticket: the ledger already carries the hub question or note."""
    try:
        from .config_file import slices_settings
        tpl = slices_settings(workdir)["progress_log"]
    except Exception:
        tpl = ".brain/runs/{ticket}.md"
    p = Path(workdir) / tpl.replace("{ticket}", ticket).replace("{epic}", ticket)
    try:
        t = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return HUB_Q in t or "HUB: similar work" in t


def _handoff(ticket: str, branch: str, commit: str, why: str, lines: list[str], workdir: Path) -> dict:
    ledger_append(workdir, ticket, lines)
    body = "\n".join(lines)
    return {"kind": "result", "text": (f"{body}\n\nRESULT: HANDOFF\nTICKET: {ticket}\nBRANCH: {branch}\nCOMMIT: {(commit or '')[:12]}\n"
                                        f"NEXT: answer the NEEDS YOU card(s), then the next run continues\nSUMMARY: {why}")}
