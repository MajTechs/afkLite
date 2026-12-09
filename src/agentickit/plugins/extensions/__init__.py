"""Skills and extensions plugin (pro): skills chosen by the stack, learnings evolved into skills, MCP servers; the update loop."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi import HTTPException, Request

from ...models import Event, EventType

FEATURE = "extensions"


def register(app, ctx):
    orch, log, needs_human, fleet, native = ctx.orch, ctx.log, ctx.needs_human, ctx.fleet, ctx.native
    from ... import features as _ftx
    from ...autocontinue import StartRefused

    def _feat_on(fid):
        return _ftx.on(orch.workdir, fid)

    def _me(request):
        return ctx.me(request)

    def _start_ticket(tid, title, module, instr, model=None, heavy=None, artifacts=None):
        return ctx.extra["start_ticket"](tid, title, module, instr, model=model, heavy=heavy, artifacts=artifacts)

    @app.get("/api/skills")
    def api_skills():
        """v0.24: detected stack, installed skills, the catalog and the last update check."""
        from ... import skills as _sk
        lock = _sk._lock(orch.workdir)
        st = _sk.detect_stack(orch.workdir)
        cat = _sk.load_catalog()
        inst = {e["name"]: e for e in _sk.installed(orch.workdir)}
        chosen = {e["name"] for e in _sk.select(cat, st, list((orch.config.get("skills") or {}).get("extra") or []),
                                                 list((orch.config.get("skills") or {}).get("exclude") or []))}
        return {"stack": st, "installed": list(inst.values()), "last_check": lock.get("update_check") or {},
                "catalog": [{"name": e["name"], "source": e["source"], "when": e.get("when"), "adapted": e.get("adapted", ""),
                             "installed": e["name"] in inst, "fits": e["name"] in chosen} for e in cat.get("skills") or []],
                "sources": cat.get("sources") or {}}

    @app.post("/api/skills/sync")
    def api_skills_sync(body: dict | None = None):
        from ... import skills as _sk
        return _sk.sync(orch.workdir, dry_run=bool((body or {}).get("dry_run")))

    @app.post("/api/skills/check")
    def api_skills_check():
        from ... import skills as _sk
        return _sk.check_updates(orch.workdir)

    @app.post("/api/skills/apply")
    def api_skills_apply(body: dict):
        from ... import skills as _sk
        if not body.get("name") or not body.get("ref"):
            raise HTTPException(400, "name and ref required")
        return _sk.apply_update(orch.workdir, str(body["name"]), str(body["ref"]))

    @app.get("/api/extensions")
    def api_ext(days: int = 14):
        from ... import extensions as _x
        return {"skills": _x.inventory(orch.workdir, max(1, min(int(days), 90))), "mcp": _x.mcp_servers(orch.workdir),
                "staged": _x.staged(orch.workdir), "installed": list((_x._state(orch.workdir).get("installed") or {}).values()),
                "suggestions": _x.suggestions(orch.workdir),
                "overrides": _x.overrides_for_run(orch.workdir), "days": days}

    @app.get("/api/extensions/skills/{name}/text")
    def api_skill_text(name: str):
        """v0.80.18: a skill's SKILL.md (and the other files in its folder) — to read it, and edit it."""
        from ... import skillaudit as _sa
        try:
            return _sa.read_skill(orch.workdir, name)
        except KeyError:
            raise HTTPException(404, "no such skill")

    @app.put("/api/extensions/skills/{name}/text")
    def api_skill_save(name: str, body: dict, request: Request):
        from ... import skillaudit as _sa
        b = body or {}
        try:
            r = _sa.write_skill(orch.workdir, name, str(b.get("text") or ""), b.get("mtime"))
        except KeyError:
            raise HTTPException(404, "no such skill")
        except ValueError as e:
            raise HTTPException(409, str(e))
        log.append(Event(task_id="brain", agent=_me(request) or "you", type=EventType.brain_write,
                         data={"path": r["path"], "action": "skill edited"}))
        return r

    @app.post("/api/extensions/skills/override")
    def api_ext_override(body: dict):
        from ... import extensions as _x
        try:
            return {"overrides": _x.set_override(orch.workdir, str(body.get("name") or ""), str(body.get("value") or ""))}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/extensions/skills/apply-suggestions")
    def api_ext_suggest():
        from ... import extensions as _x
        return _x.apply_suggestions(orch.workdir)

    @app.post("/api/extensions/stage")
    async def api_ext_stage(body: dict):
        """{kind: skill|mcp, from: path|git|zip|json, value, ref?, subdir?, zip_b64?, filename?} → scanned, staged items."""
        from ... import extensions as _x
        import base64 as _b64
        src = str(body.get("from") or "")
        try:
            if body.get("kind") == "mcp" or src == "json":
                return _x.stage_mcp_json(orch.workdir, str(body.get("value") or ""))
            if src == "catalog":
                return await asyncio.to_thread(_x.stage_catalog, orch.workdir, str(body.get("value") or ""))
            if src == "path":
                return await asyncio.to_thread(_x.stage_skill_path, orch.workdir, str(body.get("value") or ""))
            if src == "git":
                return await asyncio.to_thread(_x.stage_skill_git, orch.workdir, str(body.get("value") or ""),
                                               str(body.get("ref") or ""), str(body.get("subdir") or ""))
            if src == "zip":
                data = _b64.b64decode(str(body.get("zip_b64") or ""), validate=False)
                return await asyncio.to_thread(_x.stage_skill_zip, orch.workdir, data, str(body.get("filename") or "upload.zip"))
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e))
        raise HTTPException(400, "from must be path, git, zip or json")

    @app.post("/api/extensions/{sid}/review")
    async def api_ext_review(sid: str):
        from ... import extensions as _x
        try:
            return await _x.review(orch.workdir, sid)
        except KeyError:
            raise HTTPException(404, "not staged")

    @app.post("/api/extensions/{sid}/install")
    def api_ext_install(sid: str, body: dict | None = None):
        from ... import extensions as _x
        b = body or {}
        try:
            return _x.install(orch.workdir, sid, approve_high=bool(b.get("approve_high")),
                              stages=b.get("stages") if isinstance(b.get("stages"), list) else None)
        except KeyError:
            raise HTTPException(404, "not staged")

    @app.post("/api/extensions/{sid}/discard")
    def api_ext_discard(sid: str):
        from ... import extensions as _x
        return _x.discard(orch.workdir, sid)

    @app.post("/api/extensions/mcp/{name}")
    def api_ext_mcp(name: str, body: dict):
        from ... import extensions as _x
        return _x.set_mcp(orch.workdir, name, enabled=body.get("enabled") if "enabled" in body else None,
                          stages=body.get("stages") if isinstance(body.get("stages"), list) else None)


def loops(ctx):
    orch, log, needs_human, fleet, native = ctx.orch, ctx.log, ctx.needs_human, ctx.fleet, ctx.native
    from ... import features as _ftx

    def _feat_on(fid):
        return _ftx.on(orch.workdir, fid)

    async def _skills_update_loop():
        # v0.24: upstream skill updates (read-only); found ones become one event + a NEEDS-free notice
        from ... import skills as _sk
        await asyncio.sleep(300)
        while True:
            try:
                every = {"daily": 86400, "weekly": 7 * 86400}.get(str((orch.config.get("skills") or {}).get("update_check", "weekly")))
                last = int((_sk._lock(orch.workdir).get("update_check") or {}).get("at") or 0)
                if every and time.time() - last >= every and (orch.workdir / ".claude" / "skills").is_dir():
                    r = await asyncio.to_thread(_sk.check_updates, orch.workdir)
                    if r["updates"]:
                        log.append(Event(task_id="skills", type=EventType.skills_updates,
                                         data={"names": [u["name"] for u in r["updates"]], "count": len(r["updates"])}))
            except Exception as ex:
                print(f"[skills] update check: {ex}")
            await asyncio.sleep(3600)
    return [_skills_update_loop()]
