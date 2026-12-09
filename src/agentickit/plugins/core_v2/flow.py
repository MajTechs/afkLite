"""Core v2 (`pipeline.mode: core`, v0.82.0).

Why: the kit's checks graded one Sonnet coder against itself (its own tests, a same-model reviewer) and lost to plain
Opus on hard tickets. Core v2 brings the strong model in where it pays and keeps the rest cheap:

  compile   standard/full tickets: the strong model (spec-writer) writes numbered spec items, acceptance tests against
            the ticket's public interfaces, the files it expects to change and a short approach; one commit `spec: <ID>`.
            The kit runs the checks there and expects red (tests that already pass don't prove the ticket), then
            freezes the test files (hashes kept outside the worktree). Questions only when a choice is truly open.
  build     one builder session (Sonnet) with the strong model as Claude Code's advisor; effort by tier. A frozen test
            it thinks is wrong → `FINAL: DISPUTE <file> — <why>`, the strong model rules once (uphold / allow).
  prove     the kit, no model: project checks green, frozen tests unchanged, no tests deleted or skipped (test guard),
            files outside the spec's plan noted. Problems go back to the same session (`core.fix_rounds`).
  check     one strong-model call (spec-checker, read-only) per ticket: each item met / partly / not from the diff and
            the kit's results. A miss goes back once; still open → an amber `spec` row at the merge gate.

Presets (v0.83.0, `core.preset`): lite (default) skips compile — builder + advisor, prove, spec check from the ticket's
own lines on full / security tickets; lean — the strong model builds alone from a short brief (`builder-lean`
agent, no context pack, no advisor, no spec check), prove unchanged; full — everything above.

No reviewer, security-auditor or rework relay: the spec check carries the security checklist when security is
required. The old modes (lean, kit, auto) stay as they were.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

SPEC_DIR = ".agentickit/spec"
LEDGER_RE = re.compile(r"SPEC-CHECK:\s*(ok|open)\b\s*—?\s*(.*)$")
DISPUTE_RE = re.compile(r"^\s*(\S+?)\s*(?:—|-{1,2}|:)\s*(.+)$", re.S)
STRONG_IDS = {"fable": "claude-fable-5-2"}
# v0.83.0 presets (from the benchmark: the compile stage cost time and money and scored lower than going without it;
# scaffolding helped Sonnet, not Opus). They override the switches below them; `full` keeps them as set.
PRESETS = {"lite": {"spec": "off"}, "lean": {"spec": "off", "advisor": "off", "spec_check": "off"}, "full": {}}


# ----------------------------------------------------------------------------------------------------------- settings
def settings(workdir) -> dict:
    from .services import DEFAULTS
    d = DEFAULTS["core"]
    try:
        from ...config_file import load_config
        c = (load_config(Path(workdir)) or {}).get("core") or {}
    except Exception:
        c = {}
    out = {**d, **{k: v for k, v in c.items() if k in d}}
    out["preset"] = str(out.get("preset") or "lite").strip().lower()
    if out["preset"] not in PRESETS:
        out["preset"] = "lite"
    profile, eff = "", ""
    try:   # v0.84.0 pipeline.mode standard / strong fixes the preset and sets the effort
        from ...pipeline import settings as _ps
        ps = _ps(Path(workdir))
        profile = ps.get("profile") or ""
        eff = str(ps.get(f"{profile}_effort") or "").strip().lower() if profile else ""
    except Exception:
        pass
    if profile:
        out["preset"] = "lean" if profile == "strong" else "lite"
    out["profile"] = profile
    for k in ("advisor", "spec", "spec_check"):
        v = out[k]
        out[k] = "on" if v is True else ("off" if v is False else str(v or "off").lower())
    out["effort"] = {**d["effort"], **(out["effort"] if isinstance(out.get("effort"), dict) else {})}
    if profile == "strong" and not eff:
        eff = "high"
    if eff and eff != "tier":
        from ...pipeline import EFFORTS
        if eff in EFFORTS:
            out["effort"] = {k: eff for k in out["effort"]}
    for k, lo, hi in (("fix_rounds", 0, 3), ("disputes", 0, 5), ("brief_cap", 1000, 40000), ("diff_cap", 5000, 400000)):
        try:
            out[k] = max(lo, min(hi, int(out[k])))
        except (TypeError, ValueError):
            out[k] = d[k]
    out.update(PRESETS[out["preset"]])
    if out["preset"] == "lean":
        out["builder_model"] = out["strong_model"]
    return out


def strong_model(s: dict) -> str:
    m = str(s.get("strong_model") or "opus").strip()
    return STRONG_IDS.get(m.lower(), m)


def effort_for(s: dict, tier: str) -> str:
    return str((s.get("effort") or {}).get(tier or "standard") or "")


# ------------------------------------------------------------------------------------------------------ frozen spec
def _frozen_path(workdir, ticket: str) -> Path:
    return Path(workdir) / ".agentickit" / "spec" / f"{ticket}.frozen.json"


def load_frozen(workdir, ticket: str) -> dict:
    try:
        return json.loads(_frozen_path(workdir, ticket).read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_frozen(workdir, ticket: str, data: dict) -> None:
    p = _frozen_path(workdir, ticket)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1), encoding="utf-8")


def file_hash(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    except OSError:
        return ""


def parse_spec(text: str) -> dict | None:
    """The spec JSON the spec-writer wrote: {items: [{n, text, verify, tests}], files, approach, risks}."""
    try:
        d = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("items"), list) or not d["items"]:
        return None
    items = []
    for k, it in enumerate(d["items"]):
        if not isinstance(it, dict) or not str(it.get("text") or "").strip():
            return None
        verify = str(it.get("verify") or "test").lower()
        items.append({"n": int(it.get("n") or k + 1) if str(it.get("n") or "").isdigit() else k + 1,
                      "text": str(it["text"]).strip()[:600], "verify": "manual" if verify == "manual" else "test",
                      "tests": [str(t)[:200] for t in (it.get("tests") or []) if str(t).strip()][:10]})
    return {"items": items, "files": [str(f)[:300] for f in (d.get("files") or []) if str(f).strip()][:60],
            "approach": str(d.get("approach") or "").strip()[:2000],
            "risks": [str(r)[:300] for r in (d.get("risks") or []) if str(r).strip()][:10]}


def frozen_changes(cwd: Path, frozen: dict) -> list[str]:
    """Frozen test files that changed or disappeared since the spec commit."""
    out = []
    for rel, h in (frozen.get("tests") or {}).items():
        now = file_hash(Path(cwd) / rel)
        if now != h:
            out.append(f"{rel} ({'deleted' if not now else 'changed'})")
    return out


def outside_plan(changed: list[str], spec: dict, is_test) -> list[str]:
    plan = [p.replace("\\", "/").strip("/") for p in (spec.get("files") or [])]
    if not plan:
        return []
    out = []
    for f in changed:
        g = f.replace("\\", "/")
        if is_test(g) or g.startswith(".agentickit/") or g.startswith(".brain/"):
            continue
        if not any(g == p or g.startswith(p.rstrip("/") + "/") for p in plan):
            out.append(g)
    return out


# -------------------------------------------------------------------------------------------------------- prompts
def compile_prompt(ticket: str) -> str:
    return (f"\n## Your stage: compile the ticket (you don't build it)\n"
            "1. Read only what you need: the public interfaces the ticket touches and how the project's tests are written "
            "and run.\n"
            "2. If a choice is truly open — two readings that lead to different code and nothing in the ticket, the code or "
            "the conventions settles it — write one `NEEDS HUMAN: [DECISION] <question> | OPTIONS: <a> | <b>` line per "
            "question and stop there. Otherwise don't ask: take the reading the ticket supports and say so in `approach`.\n"
            f"3. Write `{SPEC_DIR}/{ticket}.json`:\n"
            '   {"items": [{"n": 1, "text": "<one acceptance item, testable>", "verify": "test" | "manual", '
            '"tests": ["<test file>::<test name>"]}],\n'
            '    "files": ["<source files or folders you expect the builder to change>"],\n'
            '    "approach": "<at most 10 lines, high level: where it goes and why; no code>",\n'
            '    "risks": ["<what could go wrong>"]}\n'
            "   One item per behaviour the ticket asks for; `manual` only for what no test in this repo can reach "
            "(a real device, a person's judgement).\n"
            "4. Write the acceptance tests for every `test` item, in the project's own test files or folders and style. "
            "Test behaviour through the interfaces the ticket names (or the existing public API), never internals it "
            "doesn't name. Each test must fail now because the behaviour is missing, and pass once the item is met. "
            "Run them and see them fail for that reason (a missing function or route counts; a typo doesn't).\n"
            f"5. Commit the spec file and the tests together, nothing else: `git commit -m \"spec: {ticket}\"`. "
            "Don't implement the ticket.\n"
            "End with FINAL: SPEC <commit sha> or FINAL: BLOCKED <reason>.")


def spec_brief(spec: dict, frozen: dict, cap: int) -> str:
    items = "\n".join(f"{it['n']}. {it['text']}" + (" (checked by hand)" if it["verify"] == "manual" else
                                                     (f" — tests: {', '.join(it['tests'][:4])}" if it["tests"] else ""))
                      for it in spec["items"])
    tests = ", ".join(f"`{t}`" for t in sorted(frozen.get("tests") or {})) or "(none)"
    body = (f"\n## The spec (compiled from the ticket; the kit checks your work against it)\n{items}\n"
            + (f"\nApproach (high level, yours to refine):\n{spec['approach']}\n" if spec.get("approach") else "")
            + (f"\nFiles you will likely change: {', '.join(spec['files'][:20])}\n" if spec.get("files") else "")
            + (f"\nRisks: {'; '.join(spec['risks'][:5])}\n" if spec.get("risks") else ""))
    if len(body) > cap:
        body = body[:cap] + "\n(spec cut to the brief's size limit; the full file is in the worktree)\n"
    return body + (f"\n## Frozen acceptance tests\nCommitted in `spec: ` commit `{(frozen.get('commit') or '')[:12]}`: {tests}. "
                   "Make them pass. Don't edit, delete, rename or skip them. If one is wrong (it contradicts the ticket or "
                   "tests something the ticket doesn't ask for), end with `FINAL: DISPUTE <test file> — <why>` and the "
                   "kit's strong model rules on it.\n")


def build_brief(spec_part: str, advisor: bool) -> str:
    return (spec_part
            + "\n## Your job: build the ticket\nYou are the only builder. Implement every item, add tests for behaviour the "
              "frozen tests don't cover, run the project's tests, commit on the branch above. The kit then runs the "
              "project's checks, verifies the frozen tests are untouched and checks the change item by item. "
              "When something is unclear, take the reading the ticket and spec support, say which in your summary, and "
              "keep going; `NEEDS HUMAN:` only for a decision no reading can settle. "
            + ("You have an advisor (the strong model): ask it before choosing an approach, after the same failure twice, "
               "and before you finish — at most three times. " if advisor else "")
            + "End with FINAL: BUILT <commit sha>, FINAL: DISPUTE <test file> — <why>, or FINAL: BLOCKED <reason>.")


def lean_brief() -> str:
    return ("\n## Your job\nBuild the ticket above and make it work: your own approach, your own tests, the project's "
            "test commands. Commit on the branch. The kit runs the project's checks after you and sends back what fails. "
            "End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.")


def check_prompt(ticket_text: str, spec: dict, diff: str, results: str, sec_req: bool) -> str:
    items = json.dumps([{"n": it["n"], "text": it["text"], "verify": it["verify"], "tests": it["tests"]} for it in spec["items"]],
                       ensure_ascii=False)
    sec = ('\nSecurity is required for this ticket: also list concrete security problems in the diff (input reaching a '
           'shell, SQL, a file path or raw HTML; secrets; missing auth checks) as "security": ["<file:line — problem>"].'
           if sec_req else "")
    return (f"## Your stage: check the change against its spec\n\n### Ticket\n{ticket_text[:6000]}\n\n### Spec items\n{items}\n\n"
            f"### The kit's results (no model)\n{results}\n\n### Diff\n```diff\n{diff}\n```\n{sec}\n"
            "Reply with JSON only, no prose:\n"
            '{"items": [{"n": 1, "verdict": "met" | "partly" | "not", "why": "<one line, file:line>"}]'
            + (', "security": []' if sec_req else "") + "}\nThen one last line: FINAL: CHECKED")


def parse_check(text: str, spec: dict) -> dict:
    """{items: [{n, verdict, why}], security: [...], open: [items not met]} — unreadable → every item unknown (open)."""
    d = None
    t = text or ""
    for m in re.finditer(r"\{", t):
        try:
            d = json.JSONDecoder().raw_decode(t[m.start():])[0]
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("items"), list):
            break
        d = None
    got = {}
    for it in (d or {}).get("items") or []:
        if isinstance(it, dict):
            try:
                n = int(it.get("n"))
            except (TypeError, ValueError):
                continue
            v = str(it.get("verdict") or "").lower()
            got[n] = {"n": n, "verdict": v if v in ("met", "partly", "not") else "not", "why": str(it.get("why") or "")[:300]}
    items = [got.get(it["n"]) or {"n": it["n"], "verdict": "unknown", "why": "not in the checker's reply"} for it in spec["items"]]
    sec = [str(x)[:300] for x in ((d or {}).get("security") or []) if str(x).strip()][:10]
    open_ = [x for x, it in zip(items, spec["items"]) if x["verdict"] != "met" and it["verify"] != "manual"]
    return {"items": items, "security": sec, "open": open_, "readable": d is not None}


def gate_row(workdir, ticket: str) -> dict | None:
    """Amber `spec` row from the ticket's last SPEC-CHECK line (warn only)."""
    if not ticket:
        return None
    try:
        from ...config_file import slices_settings
        tpl = slices_settings(Path(workdir))["progress_log"]
    except Exception:
        tpl = ".brain/runs/{ticket}.md"
    p = Path(workdir) / tpl.replace("{ticket}", ticket).replace("{epic}", ticket)
    try:
        from ...fsutil import read_lenient
        lines = read_lenient(p).splitlines()
    except Exception:
        return None
    last = None
    for ln in lines:
        m = LEDGER_RE.search(ln)
        if m:
            last = m
    if not last:
        return None
    op = last.group(1) == "open"
    return {"id": "spec", "ok": True, "warn": op, "detail": ("spec items open: " if op else "spec met: ") + last.group(2)[:220]}


def ensure_agents(cwd: Path, workdir: Path) -> None:
    """The spec-writer and spec-checker definitions: added when the project doesn't have them yet (never overwritten)."""
    try:
        from ...paths import templates_dir
        src = templates_dir() / "agents"
    except Exception:
        return
    for name in ("spec-writer.md", "spec-checker.md", "builder-lean.md"):
        for d in {Path(cwd), Path(workdir)}:
            tgt = d / ".claude" / "agents" / name
            if not tgt.exists() and (src / name).exists():
                try:
                    tgt.parent.mkdir(parents=True, exist_ok=True)
                    tgt.write_bytes((src / name).read_bytes())
                except OSError:
                    pass


def _is_ancestor(cwd: Path, commit: str) -> bool:
    from ...proc import run as _bounded
    try:
        return _bounded(["git", "-C", str(cwd), "merge-base", "--is-ancestor", commit, "HEAD"], capture_output=True,
                        timeout=30).returncode == 0
    except Exception:
        return False


# ------------------------------------------------------------------------------------------------------------- run
async def run(w, runner, task, ticket_id: str, cwd: Path, routing: dict, cfg: dict, roles: dict, head_brief: str,
              ctx_pack: str, ticket_text: str, security_line: str, branch: str, base: str, stage, log: list) -> dict:
    from ... import pipeline as PL
    s = settings(w)
    tier = str(routing.get("tier") or "standard")
    strong = strong_model(s)
    builder = str(s["builder_model"] or "sonnet")
    eff = effort_for(s, tier)
    checks_runner = getattr(runner, "checks", None)
    lean = s["preset"] == "lean"
    trail: list[str] = [f"core {s['preset']}: {tier}"]
    ensure_agents(cwd, Path(w))
    try:
        from ...cliagents import for_role as _for_role
        on_tool = bool(_for_role(w, "coder"))
    except Exception:
        on_tool = False
    advisor = s["advisor"] == "on" and not on_tool
    if advisor:   # v0.84.2 a gateway / provider serving other models can't run Claude Code's advisor
        try:
            from ...config_file import advisor_ok as _aok
            ok_adv, why_adv = _aok(Path(w), str(s.get("strong_model") or "opus"))
        except Exception:
            ok_adv, why_adv = True, ""
        if not ok_adv:
            advisor = False
            trail.append(f"no advisor ({why_adv})")

    def head() -> str:
        return PL._git(cwd, "rev-parse", "HEAD") or base

    async def checks() -> tuple[bool, str]:
        if checks_runner is None:
            return True, "no checks configured"
        try:
            res = await checks_runner.run_pre_merge(task.id, ticket_id, str(cwd), branch)
        except Exception as e:
            return True, f"checks could not run: {e}"
        if res.get("ok", True):
            return True, "; ".join(f"{i.get('name')}: {i.get('summary')}" for i in res.get("items") or []) or "no checks configured"
        PL._env_hold(res, ticket_id)
        try:
            return False, checks_runner.red_brief_section(res)
        except Exception:
            return False, "\n".join(f"{i.get('name')}: {i.get('summary')}\n{i.get('tail', '')}" for i in res.get("items") or [] if not i.get("ok"))

    def died(c: dict, what: str) -> None:
        t = c.get("text") or ""
        from ...failures import is_limit_stop
        if (not c.get("verdict") and (not t.strip() or is_limit_stop("", t[-2000:]))) or (c.get("rc") not in (0, None) and not c.get("verdict")):
            raise PL.Exceptional(f"core: the {what} session failed: {t[-200:] or 'no reply'}",
                                 f"## The kit's {what} session did not run (no reply / usage limit). Do the ticket.")

    # ---- compile -------------------------------------------------------------------------------------------------
    spec: dict | None = None
    frozen: dict = {}
    if s["spec"] == "on" and tier != "light":
        prev = load_frozen(w, ticket_id)
        if prev.get("spec") and prev.get("commit") and _is_ancestor(cwd, prev["commit"]):
            spec, frozen = prev["spec"], prev   # a ticket that runs again keeps its compiled spec
            trail.append("spec kept")
        else:
            a = await stage("spec-writer", head_brief + ctx_pack + compile_prompt(ticket_id), model=strong, agent="spec-writer",
                            effort=str(s["compile_effort"] or ""))
            died(a, "spec-writer")
            if PL.needs_human(a["text"]):
                return PL._handoff(ticket_id, branch, head(), "the spec needs a decision", PL.needs_human(a["text"]), Path(w))
            sp = Path(cwd) / SPEC_DIR / f"{ticket_id}.json"
            spec = parse_spec(sp.read_text(encoding="utf-8", errors="replace")) if sp.exists() else None
            commit = head()
            if a["verdict"] != "SPEC" or spec is None or commit == base:
                why = ("no readable spec file" if spec is None else "no spec commit" if commit == base else
                       f"spec-writer ended {a['verdict'] or 'without a FINAL line'}")
                PL.ledger_append(w, ticket_id, [f"core: compile skipped — {why}; the builder works from the ticket"])
                trail.append("spec skipped")
                spec = None
            else:
                changed = [f for f in PL._git(cwd, "diff", "--name-only", base, commit).splitlines() if f.strip()]
                tests = {f: file_hash(Path(cwd) / f) for f in changed
                         if PL.is_test_path(f) and not f.startswith(".agentickit/") and (Path(cwd) / f).exists()}
                red_ok, red_out = await checks()
                frozen = {"commit": commit, "tests": tests, "spec": spec, "at": time.time(), "red": not red_ok}
                save_frozen(w, ticket_id, frozen)
                PL.ledger_append(w, ticket_id, [f"SPEC: {len(spec['items'])} items, {len(tests)} frozen test file(s) at {commit[:12]}"
                                                + ("" if not red_ok else " — the tests already pass before the change (they don't prove it)")])
                trail.append(f"spec {len(spec['items'])} items" + ("" if not red_ok else " (tests green on base)"))

    # ---- build ---------------------------------------------------------------------------------------------------
    if lean:   # the strong model alone: the ticket, where to work, the kit's checks after — no context pack, no rules
        brief = head_brief + lean_brief()
    else:
        brief = head_brief + ctx_pack + build_brief(spec_brief(spec, frozen, s["brief_cap"]) if spec else "", advisor)
    extra = ["--advisor", strong] if advisor else []
    build_agent = "builder-lean" if lean and not on_tool else ""
    waits_cap = max(1, int(cfg.get("lean_waits") or 20))

    async def code(prompt: str, resume: str = "") -> dict:
        c = await stage("coder", prompt, resume=resume, model=builder, effort=eff, extra_args=extra, agent=build_agent)
        spent = 0.0
        while c.get("verdict") == "WAITING" and c.get("session_id") and spent < waits_cap:
            t0 = time.time()
            nxt = await PL._lean_wait(cwd, c, int(max(1, waits_cap - spent)))
            spent += (time.time() - t0) / 60
            if not nxt:
                break
            c = await stage("coder", nxt, resume=c["session_id"], model=builder, effort=eff, extra_args=extra, agent=build_agent)
        died(c, "builder")
        return c

    async def rule(c: dict) -> dict:
        """A disputed frozen test: the strong model upholds it or lets the builder change it (once per dispute)."""
        m = DISPUTE_RE.match(c.get("detail") or "")
        f, why = (m.group(1).strip("`'\""), m.group(2).strip()) if m else ((c.get("detail") or "").strip(), "")
        body = ""
        try:
            body = (Path(cwd) / f).read_text(encoding="utf-8", errors="replace")[:12000]
        except OSError:
            pass
        r = await stage("spec-checker", f"## Your stage: rule on a disputed acceptance test\n\n### Ticket\n{ticket_text[:6000]}\n\n"
                        f"### Spec items\n{json.dumps(spec['items'] if spec else [], ensure_ascii=False)}\n\n### The test file `{f}`\n```\n{body}\n```\n\n"
                        f"### The builder says it is wrong\n{why[:2000]}\n\nIs the test right for the ticket? End with "
                        "FINAL: UPHOLD <why> (the builder must make it pass) or FINAL: ALLOW <what to change> (the builder "
                        "may change this test file).", model=strong, agent="spec-checker", effort=str(s["check_effort"] or ""),
                        cap="reviewer")
        if r.get("verdict") == "ALLOW" and f in (frozen.get("tests") or {}):
            frozen["tests"].pop(f, None)
            save_frozen(w, ticket_id, frozen)
            PL.ledger_append(w, ticket_id, [f"SPEC: dispute on {f} allowed — {(r.get('detail') or '')[:200]}"])
            trail.append(f"dispute {f}: allowed")
            return await code(f"The strong model allowed your dispute on `{f}`: {r.get('detail') or ''}\nChange that test as "
                              "it says, finish the ticket, commit. End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.",
                              c.get("session_id") or "")
        PL.ledger_append(w, ticket_id, [f"SPEC: dispute on {f} upheld — {(r.get('detail') or '')[:200]}"])
        trail.append(f"dispute {f}: upheld")
        return await code(f"The strong model upheld `{f}`: {r.get('detail') or ''}\nMake it pass without changing it, commit. "
                          "End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.", c.get("session_id") or "")

    async def settle(c: dict) -> dict:
        n = 0
        while c.get("verdict") == "DISPUTE" and spec and n < s["disputes"] and c.get("session_id"):
            n += 1
            c = await rule(c)
        return c

    c = await settle(await code(brief))
    if PL.needs_human(c["text"]):
        return PL._handoff(ticket_id, branch, head(), "the builder needs a human decision", PL.needs_human(c["text"]), Path(w))
    if c["verdict"] != "BUILT":
        raise PL.Exceptional(f"core: the builder stopped: {c['verdict'] or 'no FINAL line'} {c.get('detail') or ''}"[:400],
                             "## The kit's builder stopped before finishing. Finish the ticket from the branch as it is.")

    # ---- prove (no model) ----------------------------------------------------------------------------------------
    async def prove() -> tuple[bool, list[str], str]:
        ok, red = await checks()
        problems = []
        if not ok:
            problems.append("The project's checks are red:\n" + red)
        ch = frozen_changes(cwd, frozen) if frozen else []
        if ch:
            problems.append("Frozen acceptance tests were changed: " + ", ".join(ch) + ". Put them back as committed in the "
                            "spec commit (`git checkout " + (frozen.get("commit") or "")[:12] + " -- <file>`) and make them pass; "
                            "dispute a wrong one with FINAL: DISPUTE <file> — <why>.")
        try:
            from ... import testguard as _tg
            spec_c = frozen.get("commit") or base
            rng = f"{spec_c}..HEAD"
            deleted = [l[2:].strip() for l in PL._git(cwd, "diff", "--name-status", "--no-renames", rng).splitlines() if l.startswith("D\t")]
            tg = [x for x in _tg.scan_diff(PL._git(cwd, "diff", "-U0", "--no-renames", rng), deleted) if x]
        except Exception:
            tg = []
        if tg:
            problems.append("Tests made easier instead of code fixed (the kit's test guard): " + "; ".join(tg[:8]) +
                            ". Undo that, or say in one `test-integrity: <why>` line of your summary why it is right.")
        return ok, problems, red

    ok, problems, red = await prove()
    rounds = 0
    while problems and rounds < s["fix_rounds"] and c.get("session_id"):
        rounds += 1
        c = await settle(await code("\n\n".join(problems) + "\n\nFix it, re-run the tests, commit. End with FINAL: BUILT <commit sha>, "
                                    "FINAL: DISPUTE <test file> — <why>, or FINAL: BLOCKED <reason>.", c["session_id"]))
        if c["verdict"] != "BUILT":
            trail.append(f"prove fix → {c['verdict'] or 'no FINAL line'}")
            break
        ok, problems, red = await prove()
    trail.append("prove " + ("ok" if not problems else "open: " + "; ".join(p.splitlines()[0][:80] for p in problems)))
    if spec:
        out = outside_plan([f for f in PL._git(cwd, "diff", "--name-only", base, "HEAD").splitlines() if f.strip()], spec, PL.is_test_path)
        if out:
            PL.ledger_append(w, ticket_id, [f"SPEC: changed outside the plan (info): {', '.join(out[:10])}"])

    # ---- spec check (one strong call; a miss goes back once) ---------------------------------------------------------
    security_line = PL.security_now(w, cwd, base, security_line)
    sec_req = (security_line or "").upper().startswith("REQUIRED")
    check_spec = spec
    run_check = s["spec_check"] == "on" or (lean and sec_req)   # lean still gets the security check when it's required
    if not check_spec and ((sec_req or tier == "full") and s["spec_check"] == "on" or (lean and sec_req)):
        # no compiled spec (light / compile skipped): check the ticket's own acceptance lines when it matters
        lines = [l.strip(" -•*\t") for l in ticket_text.splitlines() if re.match(r"^\s*[-•*]\s+\S", l)]
        if lines:
            check_spec = {"items": [{"n": k + 1, "text": t[:600], "verify": "test", "tests": []} for k, t in enumerate(lines[:20])]}
    if ok and check_spec and run_check:
        async def check_once() -> dict:
            diff = PL._git(cwd, "diff", base, "HEAD", "--", ".", ":(exclude).agentickit", ":(exclude).brain")[: s["diff_cap"]]
            results = (f"Project checks: green. Frozen tests: {'unchanged' if frozen and not frozen_changes(cwd, frozen) else 'none' if not frozen else 'changed'}."
                       + (f" Still open from the prove step: {'; '.join(p.splitlines()[0] for p in problems)}" if problems else ""))
            r = await stage("spec-checker", check_prompt(ticket_text, check_spec, diff, results, sec_req), model=strong,
                            agent="spec-checker", effort=str(s["check_effort"] or ""), cap="reviewer")
            return parse_check(r.get("text") or "", check_spec)

        res = await check_once()
        miss = res["open"] or res["security"]
        if miss and c.get("session_id"):
            text = ("The spec check found items not met:\n" + "\n".join(f"- item {x['n']}: {x['verdict']} — {x['why']}" for x in res["open"])
                    + ("\nSecurity problems:\n" + "\n".join(f"- {x}" for x in res["security"]) if res["security"] else "")
                    + "\n\nFix them, re-run the tests, commit. End with FINAL: BUILT <commit sha> or FINAL: BLOCKED <reason>.")
            c = await settle(await code(text, c["session_id"]))
            if c["verdict"] == "BUILT":
                ok, problems, red = await prove()
                if ok:
                    res = await check_once()
            trail.append("spec fix → " + (c["verdict"] or "no FINAL line"))
        met = sum(1 for x in res["items"] if x["verdict"] == "met")
        if res["open"] or res["security"] or not res["readable"]:
            detail = (f"{met}/{len(res['items'])} met; " + "; ".join(f"item {x['n']} {x['verdict']}: {x['why'][:80]}" for x in res["open"][:4])
                      + ("; security: " + "; ".join(res["security"][:2]) if res["security"] else "")
                      + ("" if res["readable"] else "; the checker's reply was unreadable"))
            PL.ledger_append(w, ticket_id, [f"SPEC-CHECK: open — {detail}"])
        else:
            PL.ledger_append(w, ticket_id, [f"SPEC-CHECK: ok — {met}/{len(res['items'])} items met at {head()[:12]}"])
            if sec_req:
                PL.ledger_append(w, ticket_id, [f"security: PASS {head()[:12]} (core spec check)"])
        trail.append(f"spec check {met}/{len(res['items'])}")
    elif not ok:
        trail.append("checks red")
    PL.ledger_append(w, ticket_id, [" · ".join(trail) + f" ({head()[:12]})"])
    return {"kind": "result", "text": PL._result(ticket_id, branch, head(), "core: " + " · ".join(trail))}
