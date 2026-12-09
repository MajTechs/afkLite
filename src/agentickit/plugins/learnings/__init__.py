"""Learnings plugin (pro): agents' lessons sorted routine / needs-you, filed or held, weekly brain check, conflicts, the review queue, learnings → skills."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException, Request

from ...models import Event, EventType

FEATURE = "learnings"


def register(app, ctx):
    orch, log, needs_human, fleet, native = ctx.orch, ctx.log, ctx.needs_human, ctx.fleet, ctx.native
    from ... import features as _ftx

    def _feat_on(fid):
        return _ftx.on(orch.workdir, fid)

    def _me(request):
        return ctx.me(request)

    # ---- v0.80.18 audit of skills and learnings by a model: a report, each finding accepted or rejected by you ----
    _audit_busy = {"on": False}

    async def _run_audit(by: str):
        from ... import skillaudit as _sa, alerts as _al
        if _audit_busy["on"]:
            raise HTTPException(409, "an audit is already running")
        _audit_busy["on"] = True
        from ... import kitwork as _kw
        _kw.begin("audit", "", "auditing skills and learnings", str(orch.workdir))
        try:
            rep = await asyncio.to_thread(_sa.run, orch.workdir, by)
        finally:
            _audit_busy["on"] = False
            _kw.end("audit")
        n = len(rep.get("findings") or [])
        try:
            _al.add(orch.workdir, "report", f"Skills & learnings audit: {n} finding(s) to accept or reject" if n else
                    ("Skills & learnings audit failed" if rep.get("error") else "Skills & learnings audit: nothing to change"),
                    rep.get("error") or rep.get("summary") or "", ref="/brain#audit")
        except Exception:
            pass
        log.append(Event(task_id="brain", agent="kit", type=EventType.brain_write,
                         data={"path": f".agentickit/audits/{rep['id']}.json", "action": f"audit: {n} finding(s)"}))
        return rep

    @app.get("/api/audit")
    def api_audit():
        from ... import skillaudit as _sa
        ls = _sa.listing(orch.workdir, 10)
        return {"settings": _sa.settings(orch.workdir), "running": _audit_busy["on"], "reports": ls,
                "latest": _sa.load(orch.workdir, ls[0]["id"]) if ls else None}

    @app.get("/api/audit/{rid}")
    def api_audit_one(rid: str):
        from ... import skillaudit as _sa
        r = _sa.load(orch.workdir, rid)
        if not r:
            raise HTTPException(404, "no such audit")
        return r

    @app.post("/api/audit/run")
    async def api_audit_run(request: Request):
        return await _run_audit(_me(request) or "you")

    @app.post("/api/audit/{rid}/{n}/{verdict}")
    def api_audit_decide(rid: str, n: int, verdict: str, request: Request):
        from ... import skillaudit as _sa
        if verdict not in ("accept", "reject"):
            raise HTTPException(400, "accept or reject")
        try:
            r = _sa.decide(orch.workdir, rid, int(n), verdict == "accept", _me(request) or "")
        except KeyError as e:
            raise HTTPException(404, str(e))
        except Exception as e:
            raise HTTPException(409, f"{type(e).__name__}: {e}")
        if verdict == "accept" and r.get("ok"):
            log.append(Event(task_id="brain", agent=_me(request) or "you", type=EventType.brain_write,
                             data={"path": f".agentickit/audits/{rid}.json", "action": f"audit finding {n} accepted: {r.get('done', '')}"}))
        return r

    ctx.extra["run_audit"] = _run_audit

    @app.get("/api/brain/queue")
    async def api_brain_queue():
        """v0.43: the review queue (≤ 5 shown) — quarantine, lessons → rules, lessons to check, dormant notes, dream branch."""
        from ... import curate as _cu
        return await asyncio.to_thread(_cu.queue, orch.workdir, log)

    @app.post("/api/brain/queue/{rid}")
    async def api_brain_queue_apply(rid: str, request: Request):
        from ... import curate as _cu
        a = str((await request.json()).get("action") or "")
        r = await asyncio.to_thread(_cu.apply, orch.workdir, rid, a, log)
        if not r.get("ok"):
            raise HTTPException(409, r.get("error", "not applied"))
        try:
            await asyncio.to_thread(_cu.write_page, orch.workdir, log)
        except Exception:
            pass
        return r

    @app.get("/api/brain/learnings")
    def api_brain_learnings():
        """v0.27.1: proposed / verified / rejected learnings (agents' LEARNING lines wait here for a check)."""
        from ... import learnstore as _b
        from ... import lessons as _ls
        items = _b.load_proposals(orch.workdir)["items"]
        cfg = _b.settings(orch.workdir)
        ver = [i["text"] for i in items if i.get("state") == "verified"]
        for i in items:   # v0.59: claims filed before the sorting existed get a class on the fly (not saved)
            if i.get("state") == "proposed" and "class" not in i:
                i["class"], i["why"] = _ls.classify(i["text"], [t for t in ver if t != i["text"]])
        from datetime import datetime as _dtm, timedelta as _tdl
        wk = (_dtm.now() - _tdl(days=7)).isoformat(timespec="seconds")
        return {"gate": cfg.get("learnings_gate", "verify"), "verify_after": cfg.get("verify_after", 2),
                "view": cfg.get("learnings_view", "critical"), "auto_accept": cfg.get("auto_accept", True),
                "auto_week": sum(1 for i in items if i.get("how") == "auto · routine" and (i.get("promoted") or "") >= wk),
                "auto_cap": cfg.get("auto_accept_per_week", 20), "check": _ls.week_key(),
                "items": sorted(items, key=lambda i: i.get("last", ""), reverse=True)}

    @app.post("/api/brain/learnings/view")
    def api_brain_learnings_view(body: dict):
        """v0.59: {view: critical | all} — the brain page shows only what needs you, or every claim."""
        from ...config_file import set_section_option
        v = str((body or {}).get("view") or "")
        if v not in ("critical", "all"):
            raise HTTPException(400, "view is critical or all")
        set_section_option(orch.workdir, "brain", "learnings_view", v)
        return {"view": v}

    @app.get("/api/brain/learnings/check")
    async def api_brain_learnings_check():
        """v0.59: this week's learnings check — stale, contradicted, duplicates, the week's auto-accepted, a sample."""
        from ... import lessons as _ls
        from ... import tension as _tn
        items, conflicts = await asyncio.gather(asyncio.to_thread(_ls.check_items, orch.workdir), asyncio.to_thread(_tn.find, orch.workdir))
        return {"week": _ls.week_key(), "items": items, "conflicts": conflicts}

    @app.post("/api/brain/conflict")
    def api_brain_conflict(body: dict, request: Request):
        """v0.59.1 {a, b, answer: a | b | none | undo} — A holds / B holds (the other is marked superseded) / not a conflict."""
        from ... import tension as _tn, ext as _ext
        b = body or {}
        try:
            r = _tn.decide(orch.workdir, str(b.get("a") or ""), str(b.get("b") or ""), str(b.get("answer") or ""),
                           _ext.call("people.who", orch.workdir, request.cookies.get("afk_who"), default=None) or "")
        except ValueError as e:
            raise HTTPException(400, str(e))
        log.append(Event(task_id="brain", agent="you", type=EventType.brain_write,
                         data={"path": str(b.get("b") if b.get("answer") == "a" else b.get("a")), "action": f"conflict: {b.get('answer')}"}))
        return r

    @app.post("/api/brain/learnings/check")
    async def api_brain_learnings_check_post(body: dict, request: Request):
        """{keep: [ids], remove: [ids], all_valid: bool} — remove archives (restorable); keep marks checked."""
        from ... import lessons as _ls, ext as _ext
        b = body or {}
        me = _ext.call("people.who", orch.workdir, request.cookies.get("afk_who"), default=None) or ""
        keep = list(b.get("keep") or [])
        if b.get("all_valid"):
            keep = [x["id"] for x in await asyncio.to_thread(_ls.check_items, orch.workdir)]
        rm = [x for x in (b.get("remove") or []) if x not in keep]
        n_keep = _ls.mark_checked(orch.workdir, keep, me) if keep else 0
        r = _ls.archive(orch.workdir, rm) if rm else {"removed": 0, "proposed_removed": 0}
        log.append(Event(task_id="brain", agent=me or "you", type=EventType.brain_write,
                         data={"path": "wiki/learnings.md", "action": f"weekly check: kept {n_keep}, archived {len(rm)}"}))
        if b.get("all_valid") or b.get("done"):
            try:
                needs_human.answer(f"learncheck-{_ls.week_key()}", "checked")
            except Exception:
                pass
        return {"kept": n_keep, "archived": len(rm), **r}

    @app.post("/api/brain/learnings/merge")
    def api_brain_learnings_merge(body: dict):
        from ... import lessons as _ls
        b = body or {}
        try:
            return _ls.merge(orch.workdir, str(b.get("keep") or ""), str(b.get("drop") or ""))
        except ValueError as e:
            raise HTTPException(404, str(e))

    @app.post("/api/brain/learnings/{lid}/{action}")
    def api_brain_learning_decide(lid: str, action: str):
        from ... import learnstore as _b
        if action not in ("verify", "reject"):
            raise HTTPException(400, "action is verify or reject")
        i = _b.decide(orch.workdir, lid, action == "verify")
        if i is None:
            raise HTTPException(404, "no such learning")
        log.append(Event(task_id="brain", agent="you", type=EventType.brain_write,
                         data={"path": "wiki/learnings.md", "learning": i["text"][:120], "action": action}))
        return i

    @app.get("/api/kit-issues")
    def api_kit_issues(dismissed: bool = False):
        """v0.80.47 (BUGS-T13) what agents filed about the kit itself — kept out of briefs; nothing is sent anywhere."""
        from ... import kitissues as _ki
        return {"items": _ki.items(orch.workdir, dismissed), "tracker": _ki.TRACKER}

    @app.post("/api/kit-issues/{lid}/draft")
    def api_kit_issue_draft(lid: str, body: dict | None = None):
        """v0.80.48 the redacted draft and GitHub's pre-filled link — the kit sends nothing; you submit it on GitHub."""
        from ... import kitissues as _ki
        b = body or {}
        try:
            return _ki.draft(orch.workdir, lid, bool(b.get("hide_ids", True)), bool(b.get("short_paths", True)),
                             bool(b.get("full_block", False)), log)
        except KeyError:
            raise HTTPException(404, "no such kit issue")

    @app.post("/api/kit-issues/link")
    def api_kit_issue_link(body: dict):
        """{title, body} you edited → the pre-filled link (redacted again: the same scan as the draft)."""
        from ... import kitissues as _ki
        b = body or {}
        t, _ = _ki.redact(orch.workdir, str(b.get("title") or ""), bool(b.get("hide_ids", True)), bool(b.get("short_paths", True)))
        x, removed = _ki.redact(orch.workdir, str(b.get("body") or ""), bool(b.get("hide_ids", True)), bool(b.get("short_paths", True)))
        return {"url": _ki.link(t, x), "removed": removed}

    @app.post("/api/kit-issues/{lid}/{status}")
    def api_kit_issue_mark(lid: str, status: str):
        """sent | dismissed | new (undo)."""
        from ... import kitissues as _ki
        try:
            return _ki.mark(orch.workdir, lid, status)
        except KeyError:
            raise HTTPException(404, "no such kit issue")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/brain/learnings/filed")
    def api_brain_learnings_filed():
        """v0.54.1: the learnings agents read (one line each) and how many are archived."""
        from ... import learnstore as _b
        return _b.filed(orch.workdir)

    @app.post("/api/brain/learnings/remove")
    def api_brain_learnings_remove(body: dict):
        """v0.54.1: {ids: [...], mode: archive|delete, all: bool} — undo with /api/brain/learnings/undo."""
        from ... import learnstore as _b
        b = body or {}
        try:
            r = _b.remove(orch.workdir, [str(x) for x in (b.get("ids") or [])], str(b.get("mode") or "archive"), bool(b.get("all")))
        except ValueError as e:
            raise HTTPException(400, str(e))
        log.append(Event(task_id="brain", agent="you", type=EventType.brain_write,
                         data={"path": "wiki/learnings.md", "action": r["mode"], "count": r["removed"] + r["proposed_removed"]}))
        return r

    @app.get("/api/brain/learnings/archived")
    def api_brain_learnings_archived():
        """v0.56.2: what was archived (filed and waiting ones), newest first, each restorable."""
        from ... import learnstore as _b
        return _b.archived(orch.workdir)

    @app.post("/api/brain/learnings/restore")
    def api_brain_learnings_restore(body: dict):
        """v0.56.2: {ids: [...] | all: true} — archived learnings go back to what agents read (undo works too)."""
        from ... import learnstore as _b
        b = body or {}
        r = _b.restore(orch.workdir, [str(x) for x in (b.get("ids") or [])], bool(b.get("all")))
        log.append(Event(task_id="brain", agent="you", type=EventType.brain_write,
                         data={"path": "wiki/learnings.md", "action": "restore", "count": r["restored"]}))
        return r

    @app.post("/api/brain/learnings/undo")
    def api_brain_learnings_undo():
        from ... import learnstore as _b
        r = _b.undo(orch.workdir)
        if not r.get("ok"):
            raise HTTPException(409, r.get("error") or "nothing to undo")
        return r

    @app.get("/api/brain/evolve")
    def api_evolve_themes():
        from ... import extensions as _x
        return {"themes": _x.themes(orch.workdir), "min": _x.EVOLVE_MIN}

    @app.post("/api/brain/evolve")
    async def api_evolve(body: dict):
        """{ids: [verified learning ids]} → a drafted skill, staged in Settings → Skills & MCP."""
        from ... import extensions as _x
        try:
            return await _x.evolve(orch.workdir, [str(i) for i in (body.get("ids") or [])])
        except ValueError as e:
            raise HTTPException(400, str(e))


def loops(ctx):
    orch, log, needs_human = ctx.orch, ctx.log, ctx.needs_human
    from ... import features as _ftx

    def _feat_on(fid):
        return _ftx.on(orch.workdir, fid)

    async def _audit_loop():
        # v0.80.18: the scheduled audit of skills and learnings (skill_audit.schedule: off | daily | weekly)
        from ... import skillaudit as _sa
        await asyncio.sleep(300)
        while True:
            try:
                if _feat_on(FEATURE) and _sa.due(orch.workdir):
                    run = ctx.extra.get("run_audit")
                    if run:
                        await run("schedule")
                    else:
                        await asyncio.to_thread(_sa.run, orch.workdir, "schedule")
            except Exception as ex:
                print(f"[audit] scheduled run skipped: {ex}")
            await asyncio.sleep(1800)

    async def _learn_loop():
        # v0.59: daily — archive expired auto-accepted lessons; once a week, one "learnings check" NEEDS YOU card
        from ... import lessons as _ls, learnstore as _b
        await asyncio.sleep(90)
        try:   # claims filed before v0.59 are sorted once (routine ones filed, under the weekly cap)
            bf = await asyncio.to_thread(_ls.backfill, orch.workdir)
            if bf.get("sorted"):
                log.append(Event(task_id="brain", agent="kit", type=EventType.brain_write,
                                 data={"path": "wiki/learnings.md", "action": f"sorted {bf['sorted']} waiting lesson(s); filed {bf['auto']} routine"}))
        except Exception as ex:
            print(f"[learnings] backfill skipped: {ex}")
        while True:
            try:
                gone = await asyncio.to_thread(_ls.expire, orch.workdir)
                if gone:
                    log.append(Event(task_id="brain", agent="kit", type=EventType.brain_write,
                                     data={"path": "wiki/learnings.md", "action": f"expired {len(gone)} auto-accepted lesson(s) nobody kept"}))
                if _b.settings(orch.workdir).get("learn_check", True):
                    cid = f"learncheck-{_ls.week_key()}"
                    if not (needs_human._state.get(cid) or {}).get("asked"):
                        items = await asyncio.to_thread(_ls.check_items, orch.workdir)
                        try:
                            from ... import tension as _tn
                            items = items + [{"kind": "conflict"} for _ in await asyncio.to_thread(_tn.find, orch.workdir)]
                        except Exception:
                            pass
                        if items:
                            needs_human._state.setdefault(cid, {})["asked"] = True
                            kinds = {}
                            for x in items:
                                kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
                            what = " · ".join(f"{v} {k}" for k, v in kinds.items())
                            log.append(Event(task_id="brain", agent="kit", type=EventType.hook_permission,
                                             data={"id": cid, "ticket": "", "tool": "learnings", "source": "learncheck", "detail": what,
                                                   "options": ["all still valid", "open the check"],
                                                   "question": f"Weekly brain check: {len(items)} to look at ({what}). Keep, remove or settle each on the brain page, or mark the learnings all still valid."}))
            except Exception as ex:
                print(f"[learnings] upkeep skipped: {ex}")
            await asyncio.sleep(6 * 3600)
    return [_learn_loop(), _audit_loop()]
