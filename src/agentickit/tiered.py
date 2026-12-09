"""v0.80.64 tiered checks (feature "tiered_checks"): a check marked `when: after_merge` doesn't run before each ticket's
merge; it runs with every other check on the integration branch after every `checks.after_merge.every` merges (5) or
when the queue has been idle `idle_minutes` (15). Full-tier tickets still run every check before their merge.

A red after-merge run holds auto-continue (the post-merge verify pause), finds the merge that broke it by running the
failing checks on the merges since the last green run (`find_culprit`), and puts a NEEDS YOU card with a drafted P0 bug
ticket in that merge's ticket ledger. Nothing is reverted: you decide.

The runs happen in a shared clone of the repo (`.agentickit/after-merge/repo`, kept between runs so `{build_dir}` builds
are incremental), never in your checkout or a ticket's worktree.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from .proc import run as _bounded

STATE = "after_merge.json"
REPO = ".agentickit/after-merge/repo"
TICKET = "after-merge"     # the {build_dir} ticket folder of these runs


def settings(w: Path) -> dict:
    from .config_file import load_config
    c = ((load_config(Path(w)).get("checks") or {}).get("after_merge") or {})
    c = c if isinstance(c, dict) else {}
    return {"every": max(1, int(c.get("every", 5) or 5)),
            "idle_minutes": max(1.0, float(c.get("idle_minutes", 15) or 15)),
            "find_culprit": c.get("find_culprit", True) is not False}


def later(entry: dict) -> bool:
    return str(entry.get("when") or "ticket").strip().lower().replace("-", "_") == "after_merge"


def split(w: Path, entries: list, ticket: str, tier: str = "") -> tuple[list, list, str]:
    """(run now, run after merge, why). A full-tier ticket runs every check now."""
    lat = [e for e in entries if later(e)]
    if not lat:
        return entries, [], ""
    if not tier and ticket:
        try:
            from .backlog import load_backlog
            from .model_routing import ticket_tier
            t = load_backlog(Path(w) / "BACKLOG.md").get(ticket)
            tier = ticket_tier(t.detail if t else "")
        except Exception:
            tier = ""
    if tier == "full":
        return entries, [], "full tier: every check before the merge"
    return [e for e in entries if not later(e)], lat, "after merges: " + ", ".join(e["name"] for e in lat)


# ---------------- state ----------------
def _path(w: Path) -> Path:
    from .config_file import checks_settings
    d = Path(w) / checks_settings(w)["log_dir"]
    d.mkdir(parents=True, exist_ok=True)
    return d / STATE


def load(w: Path) -> dict:
    try:
        return json.loads(_path(w).read_text(encoding="utf-8"))
    except Exception:
        return {"pending": [], "last_green": "", "running": False, "last": {}}


def _save(w: Path, st: dict) -> None:
    p = _path(w)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def configured(w: Path) -> bool:
    from .config_file import checks_settings
    return any(later(e) for e in checks_settings(w)["pre_merge"])


def note_merge(w: Path, ticket: str, commit: str, now: float | None = None) -> int:
    """A kit merge landed: one more merge the after-merge checks haven't seen. Returns how many are waiting."""
    if not configured(w) or not commit:
        return 0
    st = load(w)
    st.setdefault("pending", []).append({"ticket": ticket, "commit": commit, "at": now or time.time()})
    _save(w, st)
    return len(st["pending"])


def due(w: Path, live_runs: int, now: float | None = None) -> str:
    """Why a run should start now ("" = not yet)."""
    if not configured(w):
        return ""
    st, s = load(w), settings(w)
    pend = st.get("pending") or []
    if not pend or st.get("running"):
        return ""
    last, now = st.get("last") or {}, (now or time.time())
    if last.get("state") == "red" and float(pend[-1].get("at") or 0) <= float(last.get("at") or 0):
        return ""                      # red, and nothing merged since: it waits for the fix, not for another run
    if last.get("state") == "environment" and now - float(last.get("at") or 0) < 3600:
        return ""
    if len(pend) >= s["every"]:
        return f"{len(pend)} merges since the last run"
    if live_runs == 0 and now - float(pend[-1].get("at") or now) >= s["idle_minutes"] * 60:
        return f"the queue has been idle {s['idle_minutes']:.0f} min with {len(pend)} merge(s) unchecked"
    return ""


def bug_id(commit: str) -> str:
    return f"BRK-{int(hashlib.sha1(commit.encode()).hexdigest()[:8], 16) % 10000:04d}"


def card(culprit: dict, failed: list, head: str, tested: int) -> str:
    """The NEEDS YOU line (in the breaking merge's ticket ledger) with a drafted P0 bug ticket."""
    names = ", ".join(f"{i['name']} ({i.get('summary', '')})" for i in failed)
    errs = "; ".join(f"`{e}`" for i in failed for e in (i.get("errors") or [])[:2])[:400]
    tk, c = culprit.get("ticket") or "?", (culprit.get("commit") or "")[:12]
    return (f"NEEDS HUMAN: [AFTER-MERGE RED] {names} red on the integration branch at {head[:12]}; "
            + (f"the merge that broke it: {tk} ({c}), found by running the failing checks on {tested} merge(s)" if tested
               else f"first red after {tk} ({c})")
            + ". Auto-continue holds until a green after-merge run. Approve this P0 bug ticket? (nothing was reverted)\n"
            + f"    - {bug_id(c)} | todo | P0 | Fix {names.split(' (')[0]} red after {tk} | deps: -\n"
            + "      kind: bug\n"
            + f"      The after-merge checks went red after merge {c} ({tk}): {names}." + (f" First errors: {errs}." if errs else "")
            + f"\n      Reproduce on the integration branch at {c}, write the failing test first, then fix. Do not revert {tk} unless that is the fix.")


# ---------------- the run ----------------
def _git(cwd, *args, timeout=300):
    r = _bounded(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def _repo(w: Path, branch: str) -> tuple[Path | None, str]:
    """The kit's own shared clone, fetched to the integration branch's tip."""
    repo = Path(w) / REPO
    if not (repo / ".git").exists():
        repo.parent.mkdir(parents=True, exist_ok=True)
        rc, _, err = _git(Path(w), "clone", "--quiet", "--shared", "--no-checkout", str(Path(w)), str(repo))
        if rc != 0:
            return None, f"could not make the after-merge copy: {err[:200]}"
    rc, _, err = _git(repo, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
    if rc != 0:
        return None, f"could not fetch {branch}: {err[:200]}"
    rc, sha, _ = _git(repo, "rev-parse", f"refs/remotes/origin/{branch}")
    return (repo, sha) if rc == 0 else (None, f"no {branch} in the copy")


def _checkout(repo: Path, sha: str) -> bool:
    _git(repo, "reset", "--hard", "--quiet")
    _git(repo, "clean", "-fdq")
    return _git(repo, "-c", "advice.detachedHead=false", "checkout", "--quiet", "--force", "--detach", sha)[0] == 0


async def run(w: Path, runner, branch: str, verify=None, emit=None, why: str = "") -> dict:
    """One after-merge run: every check at the integration tip; on red, the culprit search and the card."""
    from .config_file import checks_settings
    w = Path(w)
    st = load(w)
    st["running"] = True
    _save(w, st)
    pend = list(st.get("pending") or [])      # the merges this run answers for (taken before the fetch)
    say = emit or (lambda text: None)
    try:
        repo, sha = _repo(w, branch)
        if repo is None:
            st["last"] = {"state": "error", "detail": sha, "at": time.time()}
            return st["last"]
        entries = checks_settings(w)["pre_merge"]
        say(f"after-merge checks on {branch} at {sha[:12]} ({why or 'asked'}): " + ", ".join(e["name"] for e in entries))
        if not _checkout(repo, sha):
            st["last"] = {"state": "error", "detail": f"could not check out {sha[:12]}", "at": time.time()}
            return st["last"]
        res = await runner.run_pre_merge(f"after-merge-{sha[:8]}", TICKET, str(repo), branch, entries=entries, split=False)
        if res.get("ok"):
            st.update(pending=[], last_green=sha)
            st["last"] = {"state": "green", "sha": sha, "at": time.time(), "merges": len(pend), "seconds": res.get("seconds")}
            say(f"after-merge checks green at {sha[:12]} ({len(pend)} merge(s))")
            if verify:
                verify(sha, "", "pass")
            return st["last"]
        failed = [i for i in res.get("items") or [] if not i.get("ok")]
        if res.get("environment") and len(res["environment"]) == len(failed):   # the machine, not the code: retry later
            st["last"] = {"state": "environment", "sha": sha, "at": time.time(),
                          "detail": ", ".join(f"{i['name']}: {i.get('env_reason') or i.get('summary')}" for i in failed)}
            say("after-merge checks could not run (the machine): " + st["last"]["detail"])
            return st["last"]
        culprit, tested = (pend[-1] if pend else {"commit": sha, "ticket": ""}), 0
        if verify:
            verify(sha, culprit.get("ticket") or "", "fail")
        if settings(w)["find_culprit"] and len(pend) > 1 and st.get("last_green"):
            fail_entries = [e for e in entries if e["name"] in {i["name"] for i in failed}]
            lo, hi = -1, len(pend) - 1          # lo: last known good (-1 = last_green), hi: first known bad
            while hi - lo > 1:
                mid = (lo + hi) // 2
                c = pend[mid]["commit"]
                if not _checkout(repo, c):
                    break
                say(f"finding the merge that broke it: {pend[mid].get('ticket') or c[:12]} ({mid + 1} of {len(pend)})")
                r = await runner.run_pre_merge(f"after-merge-{c[:8]}", TICKET, str(repo), branch, entries=fail_entries, split=False)
                tested += 1
                if r.get("ok"):
                    lo = mid
                else:
                    hi = mid
            culprit = pend[hi]
        txt = card(culprit, failed, sha, tested)
        if culprit.get("ticket"):
            try:
                from .pipeline import ledger_append
                ledger_append(w, culprit["ticket"], [txt])
            except Exception:
                pass
        else:
            try:
                from . import alerts as _al
                _al.add(w, "question", "after-merge checks red", txt, "", "", "checks.after_merge")
            except Exception:
                pass
        st["last"] = {"state": "red", "sha": sha, "at": time.time(), "culprit": culprit, "tested": tested,
                      "failed": [i["name"] for i in failed]}
        st["pending"] = [p for p in pend if pend.index(p) >= pend.index(culprit)] if culprit in pend else pend
        say(f"after-merge checks red at {sha[:12]}: " + ", ".join(i["name"] for i in failed)
            + f" — broken by {culprit.get('ticket') or culprit.get('commit', '')[:12]}; card raised, auto-continue holds")
        return st["last"]
    finally:   # v0.80.66 a merge that landed while this ran stays waiting (seen live: it was dropped with the rest)
        seen = {p.get("commit") for p in pend}
        new = [p for p in (load(w).get("pending") or []) if p.get("commit") not in seen]
        st["pending"] = list(st.get("pending") or []) + new
        st["running"] = False
        _save(w, st)
