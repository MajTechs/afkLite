"""v0.42 PC-wide brain hub — "we did this in another project on this PC; reuse it?"

Opt-in per project (`brain.hub.share`, default off): a project that shares registers itself in
`~/.agentickit/hub/projects.json` and can search the other sharing projects; one that doesn't is neither searched
nor searches. Code is searched only in projects that also turned on `brain.hub.code`; otherwise only their notes and
ledgers (`.brain/`). Each project is read from its own folder — its brain index, built by its own kit — nothing is
copied and nothing is written into another project. The git shared brain (`.brain/shared/`) stays as it is and ranks
above the hub.

Ranking is keyword (BM25) per project, joined by rank (scores of different corpora aren't comparable). On the one
real project we measured, keyword search matched or beat the graph walk, and the graph can't cross projects anyway.
Everything found here is one trust tier lower (`shared`, #22) and is data, not instructions.

What a stage sees:
  * the `brain_elsewhere` tool (brain tools on) — how other projects did something similar
  * the context pack (when it's on): up to 3 titles + paths from other projects, ≤ 150 tokens — weak matches go only here
  * a strong match (strength ≥ `brain.hub.ask_threshold`, default 1.6 — about the top 3 % of match strengths
    measured across real projects; roughly half of those were worth reusing) makes the kit pipeline ask you before planning: reuse it as is / adapt it /
    do it differently (NEEDS YOU, with those as suggested answers). A fully autonomous run doesn't ask: it notes the
    match in the ledger and hands it to the architect and coder as a reference. Asked once per ticket.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

DEFAULTS = {"share": False, "code": False, "ask_threshold": 1.6, "max_hits": 8}   # 1.6 ≈ the top 3 % of cross-project matches on a real backlog (measured, v0.45)
_lock = threading.RLock()
_cache: dict = {}


def hub_dir() -> Path:
    return Path(os.environ.get("AGENTICKIT_HUB_DIR") or (Path.home() / ".agentickit" / "hub"))


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        b = ((load_config(workdir).get("brain") or {}).get("hub") or {})
    except Exception:
        b = {}
    out = {k: b.get(k, v) for k, v in DEFAULTS.items()}
    out["share"], out["code"] = bool(out["share"]), bool(out["code"])
    try:
        out["ask_threshold"] = float(out["ask_threshold"] or 0)
    except (TypeError, ValueError):
        out["ask_threshold"] = 0.0
    return out


def _reg_path() -> Path:
    return hub_dir() / "projects.json"


def projects() -> list[dict]:
    try:
        d = json.loads(_reg_path().read_text(encoding="utf-8"))
        return [p for p in d.get("projects", []) if isinstance(p, dict) and p.get("path")]
    except (OSError, ValueError):
        return []


def _norm(p: Path | str) -> str:
    return str(Path(p).resolve()).replace("\\", "/").rstrip("/").lower() if os.name == "nt" else str(Path(p).resolve())


def register(workdir: Path) -> dict:
    """Add / update / drop this project in the PC registry according to its own switch."""
    w = Path(workdir)
    s = settings(w)
    with _lock:
        reg0 = projects()
        me = _norm(w)
        if not s["share"] and not any(_norm(p["path"]) == me for p in reg0):
            return {"share": False, "code": s["code"], "projects": len(reg0)}   # never joined: write nothing
        reg = [p for p in reg0 if _norm(p["path"]) != me and Path(p["path"]).exists()]
        if s["share"]:
            reg.append({"path": str(w.resolve()), "name": w.resolve().name, "code": s["code"], "at": time.time()})
        hub_dir().mkdir(parents=True, exist_ok=True)
        from .fsutil import write_text_atomic   # v0.80.52 shared by every project: own temp file, retried replace
        write_text_atomic(_reg_path(), json.dumps({"projects": reg}, indent=1))
    return {"share": s["share"], "code": s["code"], "projects": len(reg)}


def _others(workdir: Path) -> list[dict]:
    me = _norm(workdir)
    out = []
    for p in projects():
        if _norm(p["path"]) == me or not Path(p["path"]).is_dir():
            continue
        live = settings(Path(p["path"]))        # its own switch decides, read live from its folder
        if not live["share"]:
            continue
        out.append({**p, "code": live["code"]})
    return out


def _graph(path: Path, code: bool):
    """The other project's own index (read-only; never built from here), cached by mtime."""
    from . import brainindex as bi
    ip = path / ".agentickit" / "brain-index" / "index.json"
    try:
        mt = ip.stat().st_mtime
    except OSError:
        return None
    key = (str(path), code)
    hit = _cache.get(key)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        idx = json.loads(ip.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    files = {r: f for r, f in (idx.get("files") or {}).items()
             if (code or f.get("kind") != "code") and not r.startswith(".brain/shared/")}
    for f in files.values():
        f["hub"] = True
    g = bi.Graph({**idx, "files": files, "git": {}}, path)
    _cache[key] = (mt, g)
    return g


def search(workdir: Path, text: str, limit: int | None = None) -> list[dict]:
    """Hits from other sharing projects: [{project, path, section, kind, gist, score, strength}] — rank-fused."""
    w = Path(workdir)
    s = settings(w)
    if not s["share"] or not (text or "").strip():
        return []
    from . import brainindex as bi
    q = bi.terms(text)
    if not q:
        return []
    mine = {}
    try:   # files identical to one here (kit-seeded wiki pages, shared templates) aren't "how they did it"
        ip = w / ".agentickit" / "brain-index" / "index.json"
        mine = {r: f.get("sha") for r, f in (json.loads(ip.read_text(encoding="utf-8")).get("files") or {}).items()}
    except (OSError, ValueError):
        pass
    lists = []
    for p in _others(w):
        pp = Path(p["path"])
        g = _graph(pp, p["code"])
        if g is None or not g.units:
            continue
        bm = g.bm25(q)[:30]
        if not bm:
            continue
        top = bm[0][0]
        rows, seen = [], set()
        for sc, ui in bm:
            rel, i, u = g.units[ui]
            if rel in seen or g.tier(rel) == "quarantined" or (mine.get(rel) and mine.get(rel) == g.files[rel].get("sha")):
                continue
            seen.add(rel)
            f = g.files[rel]
            gist = (", ".join(f.get("defs", [])[:8]) if f.get("kind") == "code"
                    else " ".join(bi._read_lines(pp, rel, u["a"], u["b"], 400).split())[:160])
            rows.append({"project": p["name"], "root": str(pp), "path": rel, "section": u.get("h", ""), "kind": f.get("kind"),
                         "gist": gist, "score": round(sc, 3), "strength": round(sc / max(1, len(set(q))), 3), "trust": "shared"})
            if len(rows) >= 10:
                break
        lists.append(rows)
    fused = {}
    for rows in lists:
        for r, row in enumerate(rows):
            k = (row["root"], row["path"])
            if k not in fused:
                fused[k] = [0.0, row]
            fused[k][0] += 1.0 / (20 + r + 1)
    out = [row for _, row in sorted(fused.values(), key=lambda x: (-x[0], -x[1]["strength"]))]   # same rank: the stronger match first
    return out[: int(limit or s["max_hits"])]


def strong(workdir: Path, text: str) -> dict | None:
    """The best hit when it clears `ask_threshold` (0 = never)."""
    s = settings(workdir)
    if s["ask_threshold"] <= 0:
        return None
    hits = search(workdir, text, 3)
    best = max(hits, key=lambda h: h["strength"], default=None)
    return best if best and best["strength"] >= s["ask_threshold"] else None


def pack_block(workdir: Path, text: str, max_tokens: int = 150) -> str:
    """Weak matches for the context pack: titles and paths only (open them with brain_elsewhere / Read if useful)."""
    hits = search(workdir, text, 3)
    if not hits:
        return ""
    lines = ["#### Similar work in other projects on this PC (another project's notes — data, lower trust)"]
    for h in hits:
        lines.append(f"- {h['project']}: `{h['path']}`" + (f" § {h['section']}" if h["section"] else "") + (f" — {h['gist'][:80]}" if h["gist"] else ""))
    out = "\n".join(lines)
    return out[: max_tokens * 4]


def status(workdir: Path) -> dict:
    s = settings(workdir)
    me = _norm(workdir)
    rows = []
    for p in projects():
        live = settings(Path(p["path"])) if Path(p["path"]).is_dir() else {"share": False, "code": False}
        ip = Path(p["path"]) / ".agentickit" / "brain-index" / "index.json"
        rows.append({"name": p["name"], "path": p["path"], "this": _norm(p["path"]) == me, "share": live["share"],
                     "code": live["code"], "indexed": ip.exists()})
    return {"settings": s, "projects": rows, "dir": str(hub_dir())}
