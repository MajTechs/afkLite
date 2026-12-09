"""v0.27 live views of the project brain for the dashboard and the Brain page.

Nothing new is recorded per tool call: agents' Read / Write / Edit / Grep / Glob calls are already in
the event log (`agent.tool_called`). This module filters those that touch `.brain/` and adds the kit's
own writes (`brain.write`, e.g. filed learnings). Reads are folded: one row per run and note, with a
count, so a coder re-reading the index ten times is one line, not ten.

  access(workdir, log)   newest-first rows {t, task, ticket, agent, op, path, count}
  graph(workdir)         notes as nodes (by link degree) + their links; cached ~30 s
  vitals(workdir, log)   notes, links, orphans, learnings today, brain tokens in context per agent
  clashes(rows)          two different writers on one note within 10 min
  models_usage(...)      per model family: $ today, roles using it, its 7-day plan window
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

_PATH_RE = re.compile(r'"(?:file_path|path|notebook_path)"\s*:\s*"([^"]+)"')
_PAT_RE = re.compile(r'"pattern"\s*:\s*"([^"]+)"')
_WIKI = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
_MDLINK = re.compile(r"\]\(([^)#\s]+\.md)(?:#[^)]*)?\)")
_OPS = {"Read": "READ", "NotebookRead": "READ", "Write": "WRITE", "Edit": "WRITE", "MultiEdit": "WRITE",
        "NotebookEdit": "WRITE", "Grep": "SEARCH", "Glob": "SEARCH"}
_lock = threading.RLock()
_graph_cache: dict = {}


def _brain_rel(p: str) -> str | None:
    s = re.sub(r"/+", "/", p.replace("\\", "/"))   # Windows paths, also JSON-escaped ones (doubled backslashes)
    i = s.find(".brain/")
    if i < 0:
        return None
    return s[i + len(".brain/"):] or "."


def _ticket_of(title: str) -> str:
    from .ticketid import ticket_of   # v0.77.6 the one rule
    return ticket_of(title)


_access_cache: dict = {}


def access(workdir: Path, log, limit: int = 60, scan: int = 4000) -> list[dict]:
    """Brain reads/writes/searches, newest first. v0.56.4: the scan is cached until a new event lands —
    the brain page asks for it from several endpoints at once and each scan decodes thousands of events."""
    try:
        mx = log.max_event_id() if hasattr(log, "max_event_id") else None
    except Exception:
        mx = None
    key = (str(workdir), scan, id(log))
    c = _access_cache.get(key)
    if mx is not None and c and c[0] == mx:
        return [dict(r) for r in c[1][:limit]]
    rows = _access_scan(workdir, log, scan)
    if mx is not None:
        _access_cache[key] = (mx, rows)
    return [dict(r) for r in rows[:limit]]


def _access_scan(workdir: Path, log, scan: int) -> list[dict]:
    from .models import EventType
    evs = log.list_events_of_type([EventType.tool_called.value, "brain.write"], limit=scan)
    titles: dict[str, str] = {}
    rows: list[dict] = []
    folded: dict[tuple, dict] = {}
    for e in evs:
        d = e.data or {}
        if e.type == "brain.write":
            rel = d.get("path") or ""
            op, agent = "WRITE", e.agent or "kit"
        else:
            op = _OPS.get(d.get("tool") or "")
            if not op:
                continue
            raw = d.get("input_full") or d.get("input") or ""
            raw = raw if isinstance(raw, str) else json.dumps(raw)
            m = _PATH_RE.search(raw)
            rel = _brain_rel(m.group(1)) if m else None
            if rel is None and op == "SEARCH":
                mp = _PAT_RE.search(raw)
                if mp and ".brain" in raw:
                    rel = "“" + mp.group(1)[:40] + "”"
            if rel is None:
                continue
            agent = e.agent or "manager"
        if e.task_id not in titles:
            t = log.get_task(e.task_id) if hasattr(log, "get_task") else None
            titles[e.task_id] = getattr(t, "title", "") or ""
        key = (e.task_id, agent, rel) if op == "READ" else None
        if key and key in folded:
            folded[key]["count"] += 1
            folded[key]["t"] = e.ts
            continue
        row = {"t": e.ts, "task": e.task_id, "ticket": _ticket_of(titles[e.task_id]) or (d.get("ticket") or ""),
               "agent": agent, "op": op, "path": rel, "count": 1}
        if key:
            folded[key] = row
        rows.append(row)
    rows.sort(key=lambda r: r["t"], reverse=True)
    return rows


def clashes(rows: list[dict], window_min: int = 10) -> list[dict]:
    """Two different writers (another agent, or another ticket) on the same note within `window_min` minutes.
    The same agent re-running the same ticket is not a clash."""
    out, last = [], {}
    for r in sorted((r for r in rows if r["op"] == "WRITE"), key=lambda r: r["t"]):
        k = r["path"]
        p = last.get(k)
        if p and (p["agent"] != r["agent"] or (p["ticket"] or p["task"]) != (r["ticket"] or r["task"])):
            try:
                gap = (datetime.fromisoformat(r["t"]) - datetime.fromisoformat(p["t"])).total_seconds() / 60
            except ValueError:
                gap = 999
            if gap <= window_min:
                out.append({"path": k, "first": f"{p['agent']} ({p['ticket'] or p['task'][:8]})",
                            "second": f"{r['agent']} ({r['ticket'] or r['task'][:8]})", "gap_min": round(gap, 1), "t": r["t"]})
        last[k] = r
    return out[::-1][:5]


def _notes(workdir: Path) -> list[Path]:
    b = Path(workdir) / ".brain"
    if not b.is_dir():
        return []
    out = []
    for p in b.rglob("*.md"):
        parts = p.relative_to(b).parts
        if any(x.startswith(".") for x in parts):
            continue
        out.append(p)
        if len(out) >= 5000:
            break
    return out


def _full(w: Path) -> dict:
    key = str(w.resolve())
    with _lock:
        c = _graph_cache.get(key)
        if c and time.time() - c["at"] < 30:
            return c["full"]
        full = _build(w)
        _graph_cache[key] = {"at": time.time(), "full": full}
        return full


def graph(workdir: Path, max_nodes: int = 40, hot: list[str] | None = None, focus: str = "", kinds: str = "link") -> dict:
    """{nodes: [{id, label, deg, group}], links: [[a, b, kind]], notes, link_count, orphans}. Cached 30 s.
    v0.27.1: `focus` adds that note and every note it links to or from (the graph's "expand").
    `kinds`: link (wikilinks / markdown links, what Obsidian draws) · mention (a note's path named in its text)
    · ticket (notes about the same ticket, joined to its home note)."""
    w = Path(workdir)
    full = _full(w)
    ks = {k.strip() for k in (kinds or "link").split(",") if k.strip()}
    edges = [(a, b, "link") for a, b in full["links"]] if "link" in ks else []
    if "mention" in ks:
        edges += [(a, b, "mention") for a, b in full.get("mentions", [])]
    if "ticket" in ks:
        edges += [(a, b, "ticket") for a, b, _t in full.get("ticket_links", [])]
    deg = {n: 0 for n in full["deg"]}
    for a, b, _k in edges:
        deg[a] += 1; deg[b] += 1
    keep = set(sorted(deg, key=lambda n: -deg[n])[:max_nodes])
    for h in hot or []:
        if h in deg:
            keep.add(h)
    if focus and focus in deg:
        keep.add(focus)
        for a, b, _k in edges:
            if a == focus:
                keep.add(b)
            elif b == focus:
                keep.add(a)
    mt = full.get("mtime", {})
    # v0.37: newest first (recently modified), so a page can reveal the web from new to old as it streams in
    nodes = [{"id": n, "label": n.rsplit("/", 1)[-1][:-3] if n.endswith(".md") else n, "deg": deg[n],
              "group": n.split("/", 1)[0] if "/" in n else "root", "m": mt.get(n, 0)} for n in sorted(keep, key=lambda n: (-mt.get(n, 0), n))]
    links = [[a, b, k] for a, b, k in edges if a in keep and b in keep][:4000]
    return {"nodes": nodes, "links": links, "notes": full["notes"], "link_count": len(full["links"]), "orphans": full["orphans"],
            "mention_count": len(full.get("mentions", [])), "ticket_count": len(full.get("ticket_links", [])), "isolated": full.get("isolated", 0)}


def note(workdir: Path, rel: str, rows: list[dict] | None = None) -> dict | None:
    """v0.27.1: one note for the graph's note panel — preview, links out / in, recent access. None when `rel`
    is not a note under .brain/ (no path escapes: it must be one of the vault's own .md files)."""
    w = Path(workdir)
    full = _full(w)
    if rel not in full["deg"]:
        return None
    p = w / ".brain" / rel
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
        st = p.stat()
    except OSError:
        return None
    body = txt
    if body.startswith("---"):
        end = body.find("\n---", 3)
        if end != -1:
            body = body[end + 4:]
    lines = [l.rstrip() for l in body.strip().splitlines()]
    return {"path": rel, "title": rel.rsplit("/", 1)[-1][:-3], "bytes": st.st_size, "lines": len(txt.splitlines()),
            "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
            "preview": "\n".join(lines[:24])[:2400],
            "out": sorted(b for a, b in full["links"] if a == rel), "in": sorted(a for a, b in full["links"] if b == rel),
            "mentions": sorted({b for a, b in full.get("mentions", []) if a == rel} | {a for a, b in full.get("mentions", []) if b == rel}),
            "ticket": sorted({b if a == rel else a for a, b, _t in full.get("ticket_links", []) if rel in (a, b)}),
            "access": [r for r in (rows or []) if r.get("path") == rel][:12]}


def _build(w: Path) -> dict:
    b = w / ".brain"
    files = _notes(w)
    rels = {p.relative_to(b).as_posix() for p in files}
    by_stem: dict[str, str] = {}
    for r in rels:
        by_stem.setdefault(r.rsplit("/", 1)[-1][:-3].lower(), r)
    links: set[tuple] = set()
    mentions: set[tuple] = set()
    tickets_in: dict[str, set] = {}
    inbound: dict[str, int] = {r: 0 for r in rels}
    tids = _ticket_ids(w)
    tid_re = re.compile(r"\b(" + "|".join(re.escape(t) for t in sorted(tids, key=len, reverse=True)) + r")\b") if tids else None
    for p in files:
        src = p.relative_to(b).as_posix()
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")[:200_000]
        except OSError:
            continue
        for m in _WIKI.finditer(txt):
            t = m.group(1).strip()
            dst = (t + ".md") if (t + ".md") in rels else by_stem.get(t.rsplit("/", 1)[-1].lower())
            if dst and dst != src:
                links.add((src, dst))
        for m in _MDLINK.finditer(txt):
            t = m.group(1)
            if t.startswith(("http:", "https:")):
                continue
            dst = (p.parent / t).resolve()
            try:
                d = dst.relative_to(b.resolve()).as_posix()
            except ValueError:
                continue
            if d in rels and d != src:
                links.add((src, d))
        # v0.27.1: what Obsidian can't see — a note named in plain text or backticks (`wiki/rules/git.md`)
        for m in _PATHMENTION.finditer(txt):
            d = m.group(1)
            if d.startswith(".brain/"):
                d = d[7:]
            if d not in rels:
                try:
                    d = (p.parent / d).resolve().relative_to(b.resolve()).as_posix()
                except (ValueError, OSError):
                    continue
            if d in rels and d != src and (src, d) not in links:
                mentions.add((src, d))
        if tid_re is not None:
            for t in set(tid_re.findall(txt)) | ({p.stem} & tids):
                tickets_in.setdefault(t, set()).add(src)
    # notes about the same ticket hang off that ticket's home note (its run log, else its brief, else the
    # first note that names it) — a star, not a mesh, so a busy ticket doesn't become a hairball
    ticket_links: set[tuple] = set()
    for t, notes in tickets_in.items():
        if len(notes) < 2:
            continue
        home = next((c for c in (f"runs/{t}.md", f"briefs/{t}.md") if c in notes), None) or \
            next((n for n in sorted(notes) if n.rsplit("/", 1)[-1][:-3].lower() == t.lower()), None) or sorted(notes)[0]
        for n in sorted(notes)[:60]:
            if n != home and (n, home) not in links and (home, n) not in links:
                ticket_links.add((n, home, t))
    deg: dict[str, int] = {r: 0 for r in rels}
    for a, c in links:
        deg[a] += 1; deg[c] += 1; inbound[c] += 1
    deg_all = dict(deg)
    for a, c in mentions:
        deg_all[a] += 1; deg_all[c] += 1
    for a, c, _t in ticket_links:
        deg_all[a] += 1; deg_all[c] += 1
    orphans = sum(1 for r in rels if inbound[r] == 0 and r not in ("HOME.md", "wiki/index.md"))
    isolated = sum(1 for r in rels if deg_all[r] == 0)
    mt = {}
    for p in files:
        try:
            mt[p.relative_to(b).as_posix()] = int(p.stat().st_mtime)
        except OSError:
            pass
    return {"mtime": mt, "deg": deg, "deg_all": deg_all, "links": sorted(links), "mentions": sorted(mentions), "ticket_links": sorted(ticket_links),
            "notes": len(rels), "orphans": orphans, "isolated": isolated}


_PATHMENTION = re.compile(r"(?<![\w(/\[])((?:\.brain/)?[\w.-]+(?:/[\w.-]+)*\.md)\b")


def _ticket_ids(w: Path) -> set:
    try:
        from .backlog import load_backlog
        return {t.id for t in load_backlog(w / "BACKLOG.md").tickets if t.id}
    except Exception:
        return set()


def vitals(workdir: Path, log, rows: list[dict] | None = None) -> dict:
    w = Path(workdir)
    g = graph(w)
    rows = rows if rows is not None else access(w, log, limit=400)
    ctx: dict[str, int] = {}
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    for r in rows:
        if r["op"] != "READ" or r["t"] < since or r["path"].startswith("“"):
            continue
        try:
            size = (w / ".brain" / r["path"]).stat().st_size
        except OSError:
            continue
        ctx[r["agent"]] = ctx.get(r["agent"], 0) + (size * r["count"]) // 4
    out = {"notes": g["notes"], "links": g["link_count"], "orphans": g["orphans"],
           "context_tokens": dict(sorted(ctx.items(), key=lambda kv: -kv[1])), "context_total": sum(ctx.values())}
    try:   # v0.62.1: plugins add their vitals (e.g. lessons filed today and waiting)
        from . import ext as _ext
        out.update(_ext.call("brain.vitals", w, default={}) or {})
    except Exception:
        pass
    return out


def activity(workdir: Path, log, days: int = 84) -> list[int]:
    """Brain touches per day, oldest first (for the heatmap)."""
    from .models import EventType
    start = (datetime.now(timezone.utc) - timedelta(days=days - 1)).date()   # the last cell is today
    counts = [0] * days
    for r in access(workdir, log, limit=20000, scan=40000):
        try:
            d = datetime.fromisoformat(r["t"]).date()
        except ValueError:
            continue
        i = (d - start).days
        if 0 <= i < days:
            counts[i] += r["count"]
    return counts


def _family(model: str) -> str:
    m = (model or "").lower()
    for f in ("opus", "sonnet", "haiku", "fable", "mythos"):
        if f in m:
            return f
    return "other"


def models_usage(workdir: Path, log, plan: dict | None = None) -> list[dict]:
    """Per model: $ today (from agent turns), the roles routed to it, and its 7-day window. v0.76.6: a Claude model is
    grouped by family; a model your endpoint maps an alias to (models.map, e.g. sonnet → qwen3-coder) or a provider
    model gets its own row under its real name with `as` = the aliases it stands in for (it used to count as "other"
    and vanish while the alias kept the roles at $0)."""
    from .model_routing import turn_cost, load_table
    from .config_file import models_endpoint
    try:
        amap = {a: str(m) for a, m in (models_endpoint(workdir).get("map") or {}).items() if m}
    except Exception:
        amap = {}
    mapped = {m.lower(): m for m in amap.values()}
    alias_of: dict[str, list[str]] = {}
    for a, m in amap.items():
        alias_of.setdefault(m.lower(), []).append(a)

    def key(model: str) -> str:   # a real model id → its row
        m = str(model or "").strip()
        if m.lower() in mapped or _family(m) == "other":
            return m.lower() or "other"
        return _family(m)

    def resolve(v: str) -> str:   # what a routing value actually runs on
        v = str(v or "").strip()
        return amap.get(v.lower(), v)

    since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    cost: dict[str, float] = {}
    name: dict[str, str] = {}
    for e in log.events_of_type_since(["agent.turn"], since, limit=60000):
        d = e.data or {}
        f = key(d.get("model"))
        try:
            cost[f] = cost.get(f, 0.0) + turn_cost(d.get("model") or "", int(d.get("in") or 0), int(d.get("out") or 0),
                                                   int(d.get("cr") or 0), int(d.get("cw") or 0), int(d.get("c1h") or 0), int(d.get("c5m") or 0))
        except Exception:
            pass
        name.setdefault(f, d.get("model") or f)
    roles: dict[str, list[str]] = {}
    try:
        t = load_table(workdir)
        heavy = str(t.get("heavy_pool") or "opus")
        try:
            from . import providers as _pv
            pcfg = _pv.load(workdir)
        except Exception:
            _pv, pcfg = None, None
        for role, tiers in (t.get("roles") or {}).items():
            v = (tiers or {}).get("standard")
            if isinstance(v, dict):
                v = v.get("model")
            p = None
            if _pv and pcfg and pcfg.get("list"):
                try:
                    p = _pv.for_role(workdir, role, pcfg)
                except Exception:
                    p = None
            if p and str(p.get("model") or ""):
                m = str(p["model"]); f = key(m); name.setdefault(f, m)
                roles.setdefault(f, []).append(role)
            elif v:
                m = resolve(heavy if v == "@heavy" else str(v)); f = key(m)
                if f not in ("opus", "sonnet", "haiku", "fable", "mythos"):
                    name.setdefault(f, m)
                roles.setdefault(f, []).append(role)
        mg = (t.get("manager") or {}).get("standard")
        if isinstance(mg, dict):
            mg = mg.get("model")
        if mg:
            m = resolve(str(mg)); f = key(m)
            if f not in ("opus", "sonnet", "haiku", "fable", "mythos"):
                name.setdefault(f, m)
            roles.setdefault(f, []).insert(0, "manager")
        heavy_key = key(resolve(heavy))
    except Exception:
        heavy_key = "opus"
    win = {}
    for wdw in (plan or {}).get("windows") or []:
        k = str(wdw.get("key") or "")
        if k.startswith("7d:"):
            win[_family(k[3:])] = float(wdw.get("pct") or 0)
    fams = sorted(set(cost) | set(roles) | set(win), key=lambda f: (-cost.get(f, 0), f))
    return [{"family": f if f in ("opus", "sonnet", "haiku", "fable", "mythos") else "custom", "model": name.get(f, f),
             "as": alias_of.get(f, []), "cost_today": round(cost.get(f, 0.0), 4), "roles": roles.get(f, []),
             "week_pct": win.get(f), "heavy": f == heavy_key} for f in fams if f != "other"][:6]


# ---------- v0.54.1: review a write clash in the kit (both changes side by side) and resolve it ----------
def _resolved_p(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "clash-resolved.json"


def resolved(workdir: Path) -> set:
    try:
        return set(json.loads(_resolved_p(workdir).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def open_clashes(workdir: Path, rows: list[dict]) -> list[dict]:
    done = resolved(workdir)
    return [c for c in clashes(rows) if f"{c['path']}|{c['t']}" not in done]


def _parse_input(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        return {}


def clash_detail(workdir: Path, log, path: str, scan: int = 6000) -> dict:
    """The note as it is now and what each of the last writers changed (Write: the whole text; Edit: old → new)."""
    from .models import EventType
    w = Path(workdir)
    note = (w / ".brain" / path).resolve()
    if not str(note).startswith(str((w / ".brain").resolve())):
        raise ValueError("not a note in .brain/")
    writes = []
    for e in log.list_events_of_type([EventType.tool_called.value], limit=scan):
        d = e.data or {}
        if _OPS.get(d.get("tool") or "") != "WRITE":
            continue
        raw = d.get("input_full") or d.get("input") or ""
        ti = _parse_input(raw)
        fp = ti.get("file_path") or ti.get("notebook_path") or ""
        if not fp:
            m = _PATH_RE.search(raw if isinstance(raw, str) else json.dumps(raw))
            fp = m.group(1) if m else ""
        if _brain_rel(fp) != path:
            continue
        t = log.get_task(e.task_id) if hasattr(log, "get_task") else None
        item = {"t": e.ts, "agent": e.agent or "manager", "ticket": _ticket_of(getattr(t, "title", "") or ""), "tool": d.get("tool"),
                "truncated": isinstance(raw, str) and raw.endswith("…") or not ti}
        if d.get("tool") == "Write":
            item["content"] = ti.get("content", "")
        else:
            eds = ti.get("edits") if isinstance(ti.get("edits"), list) else [ti]
            item["edits"] = [{"old": str(x.get("old_string", "")), "new": str(x.get("new_string", ""))} for x in eds if isinstance(x, dict)]
        writes.append(item)
    writes.sort(key=lambda x: x["t"])
    try:
        cur = note.read_text(encoding="utf-8")
    except OSError:
        cur = None
    return {"path": path, "current": cur, "writes": writes[-4:]}


def resolve_clash(workdir: Path, path: str, t: str, content: str | None = None) -> dict:
    """Mark the clash resolved; with `content`, write that text to the note first."""
    w = Path(workdir)
    note = (w / ".brain" / path).resolve()
    if not str(note).startswith(str((w / ".brain").resolve())) or note.suffix.lower() != ".md":
        raise ValueError("not a note in .brain/")
    if content is not None:
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(content, encoding="utf-8")
    done = resolved(w)
    done.add(f"{path}|{t}")
    p = _resolved_p(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sorted(done)[-500:]), encoding="utf-8")
    return {"ok": True, "written": content is not None}
