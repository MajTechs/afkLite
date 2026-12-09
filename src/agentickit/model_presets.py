"""v0.63 model presets + the picker's catalog (core, free).

A preset fills Settings → Models in one click: the model AND effort of every role × ticket tier, the heavy pool,
and which roles run on a provider (Settings → Providers). Nothing is kept until you save Settings.

  max       Max quality   Opus plans, codes and reviews (high effort)
  balanced  Balanced      the kit default: Opus on big code and reviews, Sonnet elsewhere
  saver     Saver         Sonnet everywhere, Haiku for lookups
  local     Local first   your local model writes code, tests and lookups; Claude plans and reviews
  your own  "+ save as preset" stores the grid as it is in models.json → "presets"

The per-ticket cost of each preset is an ESTIMATE: the last 14 days of `agent.turn` events (tokens per role, at
the tier each run had) priced as if each role had run on the preset's model. It can't see effort, or extra rework
a cheaper model may need.

A provider applies to every tier of a role (providers.json → roles), so the picker sets it per role.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .model_routing import (DEFAULT_TABLE, NEVER_HAIKU, ROLES, TIERS, load_table, table_path, turn_cost)

DAYS = 14
SKIP = "skip"      # a cell that skips the stage (null in models.json)
ALL_ROLES = ("manager",) + tuple(ROLES)
_LOCAL_ROLES = ("coder", "researcher", "qa", "test-writer", "git-agent")


def _fill(fn) -> dict:
    """{role: {tier: value}} for manager + every role."""
    return {r: {t: fn(r, t) for t in TIERS} for r in ALL_ROLES}


def _default_cells() -> tuple[dict, dict]:
    m, e = {}, {}
    for r in ALL_ROLES:
        row = DEFAULT_TABLE["manager"] if r == "manager" else DEFAULT_TABLE["roles"].get(r) or {}
        er = DEFAULT_TABLE["effort"].get(r) or {}
        m[r] = {t: (SKIP if (isinstance(row, dict) and t in row and row[t] is None) else (row.get(t) if isinstance(row, dict) else row) or "sonnet")
                for t in TIERS}
        e[r] = {t: er.get(t) or "medium" for t in TIERS}
    return m, e


def _builtin() -> list[dict]:
    dm, de = _default_cells()
    cheap = ("git-agent", "librarian")

    def mx(r, t):
        if r in cheap:
            return "sonnet"
        if dm[r][t] == SKIP:
            return SKIP
        return "sonnet" if r == "researcher" else "@heavy"

    def sv(r, t):
        if dm[r][t] == SKIP:
            return SKIP
        return "haiku" if r == "researcher" else "sonnet"

    def sv_eff(r, t):
        e = de[r][t]
        return "medium" if e in ("high", "xhigh", "max") else e

    return [
        {"id": "max", "name": "Max quality", "desc": "Opus plans, codes and reviews",
         "models": _fill(mx), "effort": _fill(lambda r, t: "low" if r in cheap else "high"), "heavy_pool": "opus", "providers": {}},
        {"id": "balanced", "name": "Balanced", "desc": "The kit default: Opus for big code and reviews",
         "models": dm, "effort": de, "heavy_pool": DEFAULT_TABLE["heavy_pool"], "providers": {}},
        {"id": "saver", "name": "Saver", "desc": "Sonnet everywhere, Haiku for lookups",
         "models": _fill(sv), "effort": _fill(sv_eff), "heavy_pool": "sonnet", "providers": {}},
        {"id": "local", "name": "Local first", "desc": "Your local model codes; Claude plans and reviews",
         "models": dm, "effort": de, "heavy_pool": DEFAULT_TABLE["heavy_pool"], "providers": {r: "@local" for r in _LOCAL_ROLES}},
    ]


# ---------------- the table as cells ----------------
def cells(table: dict) -> tuple[dict, dict]:
    """(models, effort) as {role: {tier: value}} from a models.json table; null cells → SKIP, missing → the default."""
    dm, de = _default_cells()
    m, e = copy.deepcopy(dm), copy.deepcopy(de)
    for r in ALL_ROLES:
        row = table.get("manager") if r == "manager" else (table.get("roles") or {}).get(r)
        if isinstance(row, str):
            row = {t: row for t in TIERS}
        if isinstance(row, dict):
            for t in TIERS:
                if t in row:
                    m[r][t] = SKIP if row[t] is None else (str(row[t]) or m[r][t])
        er = (table.get("effort") or {}).get(r)
        if isinstance(er, str):
            er = {t: er for t in TIERS}
        if isinstance(er, dict):
            for t in TIERS:
                if er.get(t):
                    e[r][t] = str(er[t])
    return m, e


def table_edit(models: dict, effort: dict, heavy_pool: str) -> dict:
    """{models, effort} → the edit merge_table_edit takes (it turns SKIP into null)."""
    out = {"manager": {}, "roles": {}, "effort": {}, "heavy_pool": heavy_pool or "opus"}
    for r in ALL_ROLES:
        mr = models.get(r) or {}
        er = effort.get(r) or {}
        if r == "manager":
            out["manager"] = {t: mr[t] for t in TIERS if mr.get(t) and mr[t] != SKIP}
        else:
            out["roles"][r] = {t: mr[t] for t in TIERS if mr.get(t)}
        out["effort"][r] = {t: er[t] for t in TIERS if er.get(t)}
    return out


# ---------------- providers ----------------
def _providers(w: Path) -> tuple[dict, list[dict]]:
    try:
        from . import providers as P
        cfg = P.load(w)
        return cfg, cfg["list"]
    except Exception:
        return {"roles": {}, "list": []}, []


def _local_id(w: Path) -> str:
    try:
        from . import providers as P
        for p in _providers(w)[1]:
            if P.KINDS.get(p.get("kind"), {}).get("local"):
                return p["id"]
    except Exception:
        pass
    return ""


def resolve_providers(w: Path, pmap: dict) -> dict:
    """A preset's {role: "@local" | id | ""} → {role: provider id | ""} for every provider role."""
    try:
        from .providers import ROLE_KEYS
    except Exception:
        ROLE_KEYS = ()
    loc = _local_id(w)
    out = {}
    for r in ROLE_KEYS:
        v = str((pmap or {}).get(r) or "")
        out[r] = loc if v == "@local" else v
    return out


def current_providers(w: Path) -> dict:
    cfg, lst = _providers(w)
    ids = {p["id"] for p in lst}
    return {r: v for r, v in (cfg.get("roles") or {}).items() if v in ids}


def set_provider_roles(w: Path, roles: dict) -> list[str]:
    """Write providers.json → roles (only the roles given; "" = your main endpoint). Returns errors."""
    from . import providers as P
    cfg = P.load(w)
    ids = {p["id"] for p in cfg["list"]}
    errs = []
    for r, pid in (roles or {}).items():
        r = str(r)
        if r not in P.ROLE_KEYS:
            errs.append(f"{r}: not a role that can run on a provider"); continue
        pid = str(pid or "")
        if pid and pid not in ids:
            errs.append(f"{r}: no provider '{pid}' (Settings → Providers)"); continue
        if pid:
            cfg["roles"][r] = pid
        else:
            cfg["roles"].pop(r, None)
    if errs:
        return errs
    return P.save(w, cfg) or []


# ---------------- the picker's catalog ----------------
def _price(model: str) -> dict:
    from .model_routing import price_row
    r = price_row(model)
    return {"in": r["in"], "out": r["out"], "window": int(r.get("window") or 200000)}


def catalog(w: Path) -> dict:
    """What the picker lists: Claude aliases, pinned ids, your endpoint's custom models, and providers."""
    from .settings_schema import KNOWN_MODELS
    aliases = [{"id": a, **_price(a)} for a in ("fable", "opus", "sonnet", "haiku")]
    pinned = [{"id": k["id"], **_price(k["id"])} for k in KNOWN_MODELS if k["id"].startswith("claude-")]
    custom = []
    try:
        from .config_file import models_endpoint
        for c in models_endpoint(w)["custom"]:
            custom.append({"id": str(c["id"]), "in": float(c.get("in") or 0), "out": float(c.get("out") or 0),
                           "window": int(c.get("window") or 200000)})
    except Exception:
        pass
    provs = []
    try:
        from . import providers as P
        cfg = P.load(w)
        for p in cfg["list"]:
            k = P.KINDS.get(p.get("kind"), {})
            local = bool(k.get("local"))
            ok, why = P.usable(w, p, cfg)
            provs.append({"id": p["id"], "label": p.get("label") or p["id"], "model": P.cc_model(p), "kind": p.get("kind"),
                          "local": local, "offpc": P.is_offpc(p), "in": 0.0 if local else float(p.get("price_in") or 0),
                          "out": 0.0 if local else float(p.get("price_out") or 0), "window": int(p.get("window") or 128000),
                          "usable": ok, "why": why})
    except Exception:
        pass
    try:
        from .providers import ROLE_KEYS
    except Exception:
        ROLE_KEYS = ()
    dm, _ = _default_cells()
    return {"aliases": aliases, "pinned": pinned, "custom": custom, "providers": provs,
            "never_haiku": list(NEVER_HAIKU), "provider_roles": list(ROLE_KEYS),
            "can_skip": sorted(r for r in ALL_ROLES if any(v == SKIP for v in dm[r].values()))}


# ---------------- estimate ----------------
MIN_REWORK = 5     # coder runs on a model before its rework rate is used


def _fam(model: str) -> str:
    from .ledger import family
    return family(model)


def _history(w: Path, log, days: int = DAYS) -> dict:
    """The last `days`: turns [(task, role, tier, model, in, out, cr, cw, c1h, c5m)], tickets, and per task the coder's
    model family and its rework rounds (a reviewer or QA sent the coder back)."""
    h = {"turns": [], "n": 0, "coder": {}, "rounds": {}}
    if log is None:
        return h
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    try:
        evs = log.events_of_type_since(["agent.turn", "router.decided", "agent.started"], since, limit=500000)
    except Exception:
        return h
    typ = lambda e: str(getattr(getattr(e, "type", ""), "value", getattr(e, "type", "")))   # noqa: E731  (EventType or str)
    try:
        from .providers import role_key
    except Exception:
        role_key = lambda r: r   # noqa: E731
    from .ledger import REVIEWERS
    tier: dict[str, str] = {}
    last: dict[str, str] = {}
    cfam: dict[str, dict] = {}
    for e in evs:
        t = typ(e)
        if t == "router.decided":
            v = str((e.data or {}).get("tier") or "")
            if v in TIERS:
                tier[e.task_id] = v
        elif t == "agent.started":
            a = e.agent or ""
            if a == "coder" and last.get(e.task_id) in REVIEWERS:
                h["rounds"][e.task_id] = h["rounds"].get(e.task_id, 0) + 1
            if a and a != "manager":
                last[e.task_id] = "reviewer" if a.startswith("lang-") else a
    tasks = set()
    for e in evs:
        if typ(e) != "agent.turn":
            continue
        d = e.data or {}
        n = lambda k: int(d.get(k) or 0)   # noqa: E731
        role = role_key(e.agent or "manager")
        h["turns"].append((e.task_id, role, tier.get(e.task_id, "full"), str(d.get("model") or ""),
                           n("in"), n("out"), n("cr"), n("cw"), n("c1h"), n("c5m")))
        tasks.add(e.task_id)
        if role == "coder" and d.get("model"):
            f = cfam.setdefault(e.task_id, {}); k = _fam(str(d["model"])); f[k] = f.get(k, 0) + 1
    h["n"] = len(tasks)
    h["coder"] = {t: max(f, key=f.get) for t, f in cfam.items()}
    h["tier"] = {t: tier.get(t, "full") for t in tasks}
    return h


def rework_rates(h: dict) -> dict:
    """coder model family → average rework rounds per ticket (only families with MIN_REWORK coder runs)."""
    by: dict[str, list] = {}
    for t, f in h.get("coder", {}).items():
        by.setdefault(f, []).append(h["rounds"].get(t, 0))
    return {f: round(sum(v) / len(v), 2) for f, v in by.items() if len(v) >= MIN_REWORK}


def _coder_fam(models: dict, heavy_pool: str, pmap: dict, tier: str, plist: dict, kinds: dict) -> str:
    p = plist.get((pmap or {}).get("coder") or "")
    if p:
        return "local model" if kinds.get(p.get("kind"), {}).get("local") else (p.get("label") or p["id"])
    m = (models.get("coder") or {}).get(tier) or "sonnet"
    return _fam(heavy_pool if m == "@heavy" else m)


def estimate(w: Path, h: dict, models: dict, heavy_pool: str, pmap: dict) -> tuple[float | None, dict]:
    """($ per ticket if every logged turn had run on these cells — including the rework rounds your runs saw on each
    coder model where known —, {"rate", "fams", "missing"}). None without history."""
    info = {"rate": None, "fams": [], "missing": []}
    if not h.get("n"):
        return None, info
    try:
        from . import providers as P
        plist = {p["id"]: p for p in P.load(w)["list"]}
        kinds = P.KINDS
    except Exception:
        plist, kinds = {}, {}
    per: dict[str, float] = {}
    for task, role, tier, logged, i, o, cr, cw, c1h, c5m in h["turns"]:
        pid = (pmap or {}).get(role) or ""
        p = plist.get(pid)
        if p:
            if kinds.get(p.get("kind"), {}).get("local"):
                continue
            pin, pout = float(p.get("price_in") or 0), float(p.get("price_out") or 0)
            per[task] = per.get(task, 0.0) + ((i + cw) * pin + cr * pin * 0.1 + o * pout) / 1e6
            continue
        m = (models.get(role) or {}).get(tier) if role in models else logged
        if m == SKIP:
            continue
        if m == "@heavy":
            m = heavy_pool or "opus"
        if m == "haiku" and role in NEVER_HAIKU:
            m = "sonnet"
        try:
            per[task] = per.get(task, 0.0) + turn_cost(m or logged, i, o, cr, cw, c1h, c5m)
        except Exception:
            pass
    rates = rework_rates(h)
    tot, rs, fams, missing = 0.0, [], {}, set()
    for task, c in per.items():
        pf = _coder_fam(models, heavy_pool, pmap, h["tier"].get(task, "full"), plist, kinds)
        lf = h["coder"].get(task)
        f = 1.0
        if lf:
            fams[pf] = fams.get(pf, 0) + 1
            if pf in rates and lf in rates:
                f = (1 + rates[pf]) / (1 + rates[lf]); rs.append(rates[pf])
            elif pf == lf:
                rs.append(h["rounds"].get(task, 0))
            else:
                missing.add(pf)
        tot += c * f
    info["rate"] = round(sum(rs) / len(rs), 1) if rs and not missing else None
    info["fams"] = [k for k, _ in sorted(fams.items(), key=lambda kv: -kv[1])]
    info["missing"] = sorted(missing)
    return round(tot / h["n"], 2), info


# ---------------- user presets ----------------
def _user(w: Path) -> list[dict]:
    try:
        t = json.loads(table_path(w).read_text(encoding="utf-8"))
        return [p for p in (t.get("presets") or []) if isinstance(p, dict) and p.get("id") and p.get("name")]
    except (OSError, ValueError):
        return []


def _write_user(w: Path, lst: list[dict]) -> None:
    t = copy.deepcopy(load_table(w))
    t["presets"] = lst
    p = table_path(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(t, indent=2) + "\n", encoding="utf-8")


def save_user(w: Path, name: str, models: dict, effort: dict, heavy_pool: str, providers: dict) -> dict:
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:40]
    if not name:
        raise ValueError("a preset needs a name")
    pid = "u-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "preset")
    lst = [p for p in _user(w) if p["id"] != pid]
    pr = {"id": pid, "name": name, "desc": "your preset", "user": True,
          "models": {r: {t: str((models.get(r) or {}).get(t) or "") for t in TIERS} for r in ALL_ROLES},
          "effort": {r: {t: str((effort.get(r) or {}).get(t) or "") for t in TIERS} for r in ALL_ROLES},
          "heavy_pool": str(heavy_pool or "opus"), "providers": {str(k): str(v or "") for k, v in (providers or {}).items()}}
    lst.append(pr)
    _write_user(w, lst[-8:])
    return pr


def delete_user(w: Path, pid: str) -> bool:
    lst = _user(w)
    keep = [p for p in lst if p["id"] != pid]
    if len(keep) == len(lst):
        return False
    _write_user(w, keep)
    return True


# ---------------- what the Models tab shows ----------------
def _same(a_models, a_eff, a_heavy, a_prov, b_models, b_eff, b_heavy, b_prov) -> bool:
    uses_heavy = any(v == "@heavy" for row in a_models.values() for v in row.values())
    return (all((a_models.get(r) or {}).get(t) == (b_models.get(r) or {}).get(t) and
                (a_eff.get(r) or {}).get(t) == (b_eff.get(r) or {}).get(t) for r in ALL_ROLES for t in TIERS)
            and (not uses_heavy or a_heavy == b_heavy)
            and {k: v for k, v in a_prov.items() if v} == {k: v for k, v in b_prov.items() if v})


def view(w: Path, log=None) -> dict:
    t = load_table(w)
    cm, ce = cells(t)
    ch = str(t.get("heavy_pool") or "opus")
    cp = current_providers(w)
    hist = _history(w, log)
    n = hist["n"]
    loc = _local_id(w)
    out = []
    for p in _builtin() + _user(w):
        dm, de = cells({})   # fill gaps in a user preset with the defaults
        pm = {r: {tt: ((p["models"].get(r) or {}).get(tt) or dm[r][tt]) for tt in TIERS} for r in ALL_ROLES}
        pe = {r: {tt: ((p["effort"].get(r) or {}).get(tt) or de[r][tt]) for tt in TIERS} for r in ALL_ROLES}
        prov = resolve_providers(w, p.get("providers") or {})
        avail, why = True, ""
        if any(v == "@local" for v in (p.get("providers") or {}).values()) and not loc:
            avail, why = False, "needs a local model"
        ids = {x["id"] for x in _providers(w)[1]}
        gone = sorted({v for v in (p.get("providers") or {}).values() if v and v != "@local" and v not in ids})
        if gone:
            avail, why = False, f"needs provider {', '.join(gone)}"
        est, rw = estimate(w, hist, pm, p.get("heavy_pool") or "opus", prov) if avail else (None, None)
        out.append({"id": p["id"], "name": p["name"], "desc": p.get("desc", ""), "user": bool(p.get("user")),
                    "models": pm, "effort": pe, "heavy_pool": p.get("heavy_pool") or "opus", "providers": prov,
                    "available": avail, "why": why,
                    "est": est, "rework": rw,
                    "current": avail and _same(pm, pe, p.get("heavy_pool") or "opus", prov, cm, ce, ch, cp)})
    return {"presets": out, "days": DAYS, "tickets": n, "est_now": estimate(w, hist, cm, ch, cp)[0], "min_rework": MIN_REWORK,
            "now": {"models": cm, "effort": ce, "heavy_pool": ch, "providers": cp}, "catalog": catalog(w)}
