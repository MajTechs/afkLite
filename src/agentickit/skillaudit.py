"""v0.80.18: an audit of the project's skills and learnings by a model — a report of findings you accept or reject.

Run on a click, or on a schedule (`skill_audit.schedule`: off | daily | weekly). The model reads every installed skill
(name, description, the start of its text, how often it was used) and every learning agents read, and says which are
deprecated, redundant (with what), wrong for this project, or fine. Nothing is changed until you accept a finding:
  remove a skill   → its folder moves to .agentickit/skills-removed/<name>/ (restorable)
  remove a learning → archived (restorable from the brain page)
  merge two learnings → folded into one, the other archived
Reports live in .agentickit/audits/<id>.json.
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

ACTIONS = ("remove", "merge", "keep")
MAX_BODY = 1400


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        a = dict((load_config(Path(workdir)) or {}).get("skill_audit") or {})
    except Exception:
        a = {}
    sch = str(a.get("schedule") or "off").lower()
    return {"schedule": sch if sch in ("off", "daily", "weekly") else "off", "model": str(a.get("model") or "sonnet")}


def _dir(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "audits"


def _skills(workdir: Path) -> list[dict]:
    from .extensions import _skill_dirs, front_matter
    try:
        from .extensions import inventory
        inv = {x["name"]: x for x in inventory(workdir, 30)}
    except Exception:
        inv = {}
    named = _named_by_tickets(workdir)
    out = []
    for d in _skill_dirs(workdir):
        text = (d / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        meta, body = front_matter(text)
        name = str(meta.get("name") or d.name)
        i = inv.get(name) or {}
        tk = named.get(name) or named.get(d.name) or {}
        out.append({"name": name, "folder": d.name, "description": str(meta.get("description") or "")[:400],
                    "body": body[:MAX_BODY], "uses_30d": i.get("uses", 0), "last_used": (i.get("last_used") or "")[:10],
                    "source": i.get("source", ""), "preloaded_by_roles": i.get("preloaded_by") or [],
                    # v0.80.19: tickets that name it in their `skills:` line — open ones mean it is about to be needed
                    "named_by_open_tickets": tk.get("open", [])[:8], "named_by_done_tickets": len(tk.get("done", []))})
    return out


def _named_by_tickets(workdir: Path) -> dict[str, dict[str, list[str]]]:
    """{skill: {"open": [ticket ids], "done": [ticket ids]}} from the board's `skills:` lines."""
    try:
        from .backlog import load_backlog, ticket_skills
        bl = load_backlog(Path(workdir) / "BACKLOG.md")
    except Exception:
        return {}
    out: dict[str, dict[str, list[str]]] = {}
    for t in bl.tickets:
        names = {n for v in ticket_skills(getattr(t, "detail", "") or "").values() for n in v}
        for n in names:
            out.setdefault(n, {"open": [], "done": []})["done" if t.status == "done" else "open"].append(t.id)
    return out


def _learnings(workdir: Path) -> list[dict]:
    try:
        from . import learnstore as _b
        items = _b.load_proposals(workdir)["items"]
    except Exception:
        return []
    return [{"id": i["id"], "text": str(i.get("text") or "")[:400], "tickets": (i.get("tickets") or [])[:4],
             "checked": (i.get("checked") or "")[:10]} for i in items if i.get("state") == "verified"]


def prompt(workdir: Path, skills: list[dict], learnings: list[dict]) -> str:
    about = ""
    for nm in ("README.md", "readme.md", "CLAUDE.md"):
        try:
            about = (Path(workdir) / nm).read_text(encoding="utf-8", errors="replace")[:800]
            break
        except OSError:
            continue
    return (
        "You audit the skills and learnings an AI coding team uses on this project. Be strict but fair: an item that is "
        "used, or plausibly needed for the open work, is kept.\n"
        + (f"\nThe project:\n{about[:800]}\n" if about else "")
        + "\nSKILLS (folder, description, start of the text, uses in 30 days, the roles that preload it, and the tickets "
        "that name it in their skills: line — a skill named by an OPEN ticket, or preloaded by a role, is needed: never "
        "remove it for being unused):\n"
        + json.dumps(skills, ensure_ascii=False)
        + "\n\nLEARNINGS agents read (id, text, tickets it came from):\n"
        + json.dumps(learnings, ensure_ascii=False)
        + "\n\nReport only items that should change. For each: kind \"skill\" (target = folder) or \"learning\" (target = id); "
        "action \"remove\" (deprecated, wrong for this project, never needed, or fully covered by another) or \"merge\" "
        "(learnings only — the same lesson twice; merge_with = the id to keep); category one of deprecated, redundant, "
        "irrelevant, contradicts, unclear; reason: one plain sentence that names the evidence.\n"
        "Reply with ONE JSON object only: {\"summary\": \"…\", \"findings\": [{\"kind\", \"target\", \"action\", "
        "\"merge_with\", \"category\", \"reason\"}]}")


def _call(workdir: Path, text: str, model: str, timeout_s: int = 240) -> str:
    """One model turn, read-only. Claude Code by default; the project's side tool when it runs without Claude."""
    from . import cliagents as ca
    kind, _ = ca.side_route(workdir)
    if kind == "tool":
        return ca.side_text_blocking(workdir, text, timeout_s) or ""
    if kind == "off":
        raise RuntimeError("this project runs without Claude and has no agent tool for side calls — the audit is skipped")
    import os
    from .claudebin import claude_exe
    from .sessions import run_blocking
    cwd = Path(workdir) / ".agentickit" / "judge"
    cwd.mkdir(parents=True, exist_ok=True)
    cmd = [claude_exe(), "-p", text, "--model", model, "--output-format", "json", "--max-turns", "1", "--effort", "low",
           "--strict-mcp-config", "--tools", "", "--setting-sources", "project,local", "--disable-slash-commands",
           "--system-prompt", "You are a careful reviewer of an AI team's skills and lessons. Reply with one JSON object only."]
    from .config_file import side_env
    env = side_env(workdir)   # v0.80.43 the project's endpoint (a gateway project never calls Anthropic)
    lines: list[bytes] = []
    r = run_blocking(cmd, cwd=str(cwd), env=env, timeout_s=timeout_s, on_line=lines.append)
    if r.get("timed_out"):
        raise TimeoutError(f"no answer in {timeout_s} s")
    out = b"".join(lines).decode("utf-8", "replace")
    try:
        d = json.loads(out)
        return str(d.get("result") or ""), float(d.get("total_cost_usd") or 0)
    except Exception:
        return out, 0.0


def parse(raw: str, skills: list[dict], learnings: list[dict]) -> tuple[str, list[dict]]:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except Exception:
        d = {}
    folders = {s["folder"] for s in skills} | {s["name"] for s in skills}
    ids = {l["id"] for l in learnings}
    out, seen = [], set()
    for f in (d.get("findings") or [])[:60]:
        if not isinstance(f, dict):
            continue
        kind, tgt, act = str(f.get("kind") or ""), str(f.get("target") or ""), str(f.get("action") or "")
        if act not in ACTIONS or act == "keep" or (kind, tgt) in seen:
            continue
        if kind == "skill" and tgt in folders and act == "remove":
            pass
        elif kind == "learning" and tgt in ids and (act == "remove" or (act == "merge" and str(f.get("merge_with") or "") in ids
                                                                          and str(f.get("merge_with")) != tgt)):
            pass
        else:
            continue                      # the model named something that is not there, or an action we don't do
        seen.add((kind, tgt))
        out.append({"n": len(out), "kind": kind, "target": tgt, "action": act, "merge_with": str(f.get("merge_with") or ""),
                    "category": str(f.get("category") or "")[:20], "reason": " ".join(str(f.get("reason") or "").split())[:400],
                    "state": "pending"})
    return str(d.get("summary") or "")[:600], out


def run(workdir: Path, by: str = "you", caller=None) -> dict:
    """Run an audit now (blocking — call off the loop). `caller(prompt) -> raw` for tests."""
    w = Path(workdir)
    skills, learnings = _skills(w), _learnings(w)
    rid = time.strftime("%Y%m%d-%H%M%S")
    rep = {"id": rid, "at": time.time(), "by": by, "skills": len(skills), "learnings": len(learnings), "summary": "",
           "findings": [], "error": "", "cost_usd": 0.0}
    if not skills and not learnings:
        rep["summary"] = "nothing to audit: no skills installed and no learnings filed"
    else:
        try:
            got = (caller or (lambda p: _call(w, p, settings(w)["model"])))(prompt(w, skills, learnings))
            raw, cost = got if isinstance(got, tuple) else (got, 0.0)
            rep["cost_usd"] = round(float(cost or 0), 4)
            rep["summary"], rep["findings"] = parse(raw, skills, learnings)
            if not raw:
                rep["error"] = "the model gave no answer"
        except Exception as e:
            rep["error"] = f"{type(e).__name__}: {str(e)[:300]}"
    texts = {l["id"]: l["text"] for l in learnings}
    descs = {s["folder"]: s["description"] for s in skills}
    for f in rep["findings"]:
        f["what"] = descs.get(f["target"], "") if f["kind"] == "skill" else texts.get(f["target"], "")
        if f["action"] == "merge":
            f["with_text"] = texts.get(f["merge_with"], "")
    _save(w, rep)
    return rep


def _save(w: Path, rep: dict) -> None:
    d = _dir(w)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{rep['id']}.json.tmp"
    tmp.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    from .fsutil import replace as _rep
    _rep(tmp, d / f"{rep['id']}.json")


def load(workdir: Path, rid: str) -> dict | None:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", rid or ""):
        return None
    p = _dir(workdir) / f"{rid}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def listing(workdir: Path, n: int = 10) -> list[dict]:
    d = _dir(workdir)
    out = []
    for p in sorted(d.glob("*.json"), reverse=True)[:n] if d.is_dir() else []:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({k: r.get(k) for k in ("id", "at", "by", "skills", "learnings", "summary", "error", "cost_usd")}
                   | {"pending": sum(1 for f in r.get("findings") or [] if f.get("state") == "pending"),
                      "findings": len(r.get("findings") or [])})
    return out


def last_run(workdir: Path) -> float:
    ls = listing(workdir, 1)
    return float(ls[0]["at"]) if ls else 0.0


def due(workdir: Path, now: float | None = None) -> bool:
    s = settings(workdir)["schedule"]
    if s == "off":
        return False
    gap = 86400 if s == "daily" else 7 * 86400
    return (now or time.time()) - last_run(workdir) >= gap


def decide(workdir: Path, rid: str, n: int, accept: bool, by: str = "") -> dict:
    """Accept (apply) or reject one finding."""
    w = Path(workdir)
    rep = load(w, rid)
    if not rep:
        raise KeyError("no such audit")
    f = next((x for x in rep.get("findings") or [] if x.get("n") == n), None)
    if not f:
        raise KeyError("no such finding")
    if f.get("state") != "pending":
        return {"ok": False, "state": f.get("state"), "error": f"already {f.get('state')}"}
    done = ""
    if accept:
        if f["kind"] == "skill":
            done = remove_skill(w, f["target"])
        elif f["action"] == "merge":
            from . import lessons as _ls
            _ls.merge(w, f["merge_with"], f["target"])
            done = f"merged into {f['merge_with']}"
        else:
            from . import lessons as _ls
            _ls.archive(w, [f["target"]])
            done = "archived (restorable on the brain page)"
    f["state"] = "accepted" if accept else "rejected"
    f["decided_by"], f["decided_at"], f["done"] = by or "you", time.time(), done
    _save(w, rep)
    return {"ok": True, "state": f["state"], "done": done}


def remove_skill(workdir: Path, folder: str) -> str:
    """Move a skill out of .claude/skills (restorable): .agentickit/skills-removed/<folder>[-n]."""
    w = Path(workdir)
    root = (w / ".claude" / "skills").resolve()
    src = (root / folder).resolve()
    if root not in src.parents or not (src / "SKILL.md").exists():
        raise KeyError("no such skill")
    dst_root = w / ".agentickit" / "skills-removed"
    dst_root.mkdir(parents=True, exist_ok=True)
    dst, k = dst_root / src.name, 1
    while dst.exists():
        k += 1
        dst = dst_root / f"{src.name}-{k}"
    shutil.move(str(src), str(dst))
    return f"moved to {dst.relative_to(w).as_posix()} (move it back to restore)"


# ---------------- reading and editing a skill ----------------
def skill_path(workdir: Path, name: str) -> Path | None:
    from .extensions import _skill_dirs, front_matter
    for d in _skill_dirs(Path(workdir)):
        if d.name == name:
            return d / "SKILL.md"
    for d in _skill_dirs(Path(workdir)):
        try:
            meta, _ = front_matter((d / "SKILL.md").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if str(meta.get("name") or "") == name:
            return d / "SKILL.md"
    return None


def read_skill(workdir: Path, name: str) -> dict:
    p = skill_path(workdir, name)
    if not p:
        raise KeyError("no such skill")
    files = sorted(x.relative_to(p.parent).as_posix() for x in p.parent.rglob("*") if x.is_file())[:60]
    return {"name": name, "path": p.relative_to(Path(workdir)).as_posix(), "text": p.read_text(encoding="utf-8", errors="replace"),
            "files": files, "mtime": p.stat().st_mtime}


def write_skill(workdir: Path, name: str, text: str, mtime: float | None = None) -> dict:
    """Save SKILL.md. Refused when the file changed since you opened it (mtime), or when the text loses its front matter."""
    p = skill_path(workdir, name)
    if not p:
        raise KeyError("no such skill")
    if mtime and abs(p.stat().st_mtime - float(mtime)) > 0.001:
        raise ValueError("the skill changed since you opened it — reopen it and edit again")
    if not str(text or "").lstrip().startswith("---"):
        raise ValueError("a skill starts with its front matter (--- name / description ---)")
    if len(text) > 200_000:
        raise ValueError("too long")
    bak = p.with_suffix(".md.bak")
    shutil.copy2(p, bak)
    tmp = p.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    from .fsutil import replace as _rep
    _rep(tmp, p)
    return {"ok": True, "path": p.relative_to(Path(workdir)).as_posix(), "mtime": p.stat().st_mtime, "backup": bak.name}
