"""v0.80.48 (BUGS-T13) kit issues: what agents wrote about the kit itself, kept out of every brief (lessons.about_kit).

On the brain page (learnings → kit issues) each one can be dismissed, or drafted as an issue for the kit's tracker.
The draft is redacted (secrets, e-mail addresses, your user name, paths shortened, ticket ids hidden by default) and
shown in full; the kit only builds GitHub's pre-filled "new issue" link — you submit it there. Nothing is sent by the kit.

"Probably fixed in vX": after a kit update (or when new issues arrive, at most once a day) a small model reads the
changelog entries newer than each open issue and says which entry fixes it, if any. It goes through the project's side
route (summaries.once): your gateway's small model on a gateway, never Claude in a project that runs without it, and
nothing at all on sovereign routing. A version it names must be one of the entries it was shown.
"""
from __future__ import annotations

import json
import os
import platform
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from .edition import TRACKER   # v0.84.1 the share build has its own tracker
URL_BODY_MAX = 6000           # GitHub's new-issue link carries the body in the URL
CHECK_EVERY_S = 86400
_TICKET = re.compile(r"\b[A-Z][A-Z0-9]{0,9}-[A-Z]?\d+(?:-T\d+)?(?:\.\d+)?\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_ENTRY = re.compile(r"^## v(\d+\.\d+\.\d+)[^\n]*\n(.*?)(?=^## v\d|\Z)", re.M | re.S)


def _version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:
        return "0"


def _vt(v: str) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split(".")[:3])
    except ValueError:
        return (0, 0, 0)


def _state_path(w: Path) -> Path:
    return Path(w) / ".agentickit" / "kit-issues.json"


def _state(w: Path) -> dict:
    try:
        return json.loads(_state_path(w).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(w: Path, st: dict) -> None:
    p = _state_path(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    tmp.replace(p)


def items(w: Path, dismissed: bool = False) -> list[dict]:
    """Kit issues, newest first: {id, text, tickets, first, last, status: new|sent|dismissed, sent_at, fixed_in, fixed_why}."""
    from .learnstore import load_proposals
    out = []
    for i in load_proposals(w)["items"]:
        if i.get("state") != "kit":
            continue
        st = i.get("kit_status") or "new"
        if st == "dismissed" and not dismissed:
            continue
        out.append({"id": i["id"], "text": i["text"], "tickets": list(i.get("tickets") or []), "first": i.get("first", ""),
                    "last": i.get("last", ""), "status": st, "sent_at": i.get("sent_at", ""), "kit_version": i.get("kit_version", ""),
                    "fixed_in": i.get("fixed_in", ""), "fixed_why": i.get("fixed_why", "")})
    out.sort(key=lambda x: x["last"], reverse=True)
    order = {"new": 0, "sent": 1, "dismissed": 2}
    return sorted(out, key=lambda x: order.get(x["status"], 3))


def mark(w: Path, lid: str, status: str) -> dict:
    """status: sent | dismissed | new (undo)."""
    if status not in ("sent", "dismissed", "new"):
        raise ValueError("status is sent, dismissed or new")
    from . import learnstore as _b
    with _b._lock:
        data = _b.load_proposals(w)
        i = next((x for x in data["items"] if x["id"] == lid and x.get("state") == "kit"), None)
        if i is None:
            raise KeyError(lid)
        i["kit_status"] = status
        if status == "sent":
            i["sent_at"] = datetime.now().isoformat(timespec="seconds")
        _b._save(w, data)
    return {"id": lid, "status": status}


# ---------- the draft: redacted, shown in full, a pre-filled GitHub link ----------
def _user_names() -> list[str]:
    names = {Path.home().name}
    for k in ("USERNAME", "USER", "LOGNAME"):
        if os.environ.get(k):
            names.add(os.environ[k])
    return [n for n in names if n and len(n) >= 3]


def redact(w: Path, text: str, hide_ids: bool = True, short_paths: bool = True, tickets: list[str] | None = None) -> tuple[str, list[str]]:
    """(text, what was removed). Secrets always; e-mails and your user name always; paths and ticket ids by the switches."""
    removed: list[str] = []
    t = text or ""
    try:
        from .secretscan import redact as _sec
        t, kinds = _sec(t)
        removed += [f"a {k}" for k in kinds]
    except Exception:
        pass
    n = len(_EMAIL.findall(t))
    if n:
        t = _EMAIL.sub("<email>", t); removed.append(f"{n} e-mail address(es)")
    if short_paths:
        w = Path(w)
        for root, name in ((str(w.resolve()), "<project>"), (str(w), "<project>"), (str(Path.home()), "~")):
            for form in {root, root.replace("\\", "/"), root.replace("/", "\\")}:
                if form and form in t:
                    t = t.replace(form, name); removed.append("a local path") if "a local path" not in removed else None
        t = re.sub(r"/(?:mnt/)?([a-z])/New_Workspace/[^\s`'\"]+", "<path>", t)
    for u in _user_names():
        if re.search(rf"\b{re.escape(u)}\b", t, re.I):
            t = re.sub(rf"\b{re.escape(u)}\b", "<user>", t, flags=re.I); removed.append("your user name")
    if hide_ids:
        n = 0
        for tk in sorted(set(tickets or []), key=len, reverse=True):
            if tk in t:
                n += t.count(tk); t = t.replace(tk, "<ticket>")
        m = len(_TICKET.findall(t))
        if m:
            t = _TICKET.sub("<ticket>", t); n += m
        if n:
            removed.append(f"{n} ticket id(s)")
        pn = Path(w).name
        if len(pn) >= 3 and re.search(rf"\b{re.escape(pn)}\b", t, re.I):
            t = re.sub(rf"\b{re.escape(pn)}\b", "<project>", t, flags=re.I); removed.append("the project name")
    return t, removed


def _runner(w: Path) -> str:
    try:
        from . import cliagents as _ca
        s = _ca.settings(Path(w))
        if s.get("enabled") and s.get("default"):
            return str(s["default"])
    except Exception:
        pass
    return "Claude Code"


def _first_block(log, tickets: list[str]) -> str:
    """The first gate / guard block message seen on these tickets (for 'attach the first block message')."""
    if log is None or not tickets:
        return ""
    try:
        from .models import EventType
        tasks = {t.id for t in log.list_tasks() if any(str(t.title).startswith(tk + ":") for tk in tickets)}
        for e in log.list_events_of_type([EventType.done_gate_decision.value, "guard.blocked"]):
            if e.task_id in tasks:
                d = e.data or {}
                if d.get("decision", "block") == "block" and d.get("reason"):
                    return str(d["reason"])[:1500]
    except Exception:
        pass
    return ""


def draft(w: Path, lid: str, hide_ids: bool = True, short_paths: bool = True, full_block: bool = False, log=None) -> dict:
    it = next((x for x in items(w, dismissed=True) if x["id"] == lid), None)
    if it is None:
        raise KeyError(lid)
    first = re.split(r"(?<=[.!?])\s", it["text"].strip(), maxsplit=1)[0]
    title = "Kit issue: " + (first if len(first) <= 80 else first[:77].rstrip() + "…")
    span = f"{it['first'][:10]} – {it['last'][:10]}" if it["first"][:10] != it["last"][:10] else it["first"][:10]
    body = (f"**What agents reported** ({len(it['tickets'])} ticket(s), {span})\n{it['text']}\n\n"
            f"**Kit facts**\n- kit v{_version()} · {platform.system()} {platform.release()} · {_runner(w)}\n"
            + (f"- reported first on kit v{it['kit_version']}\n" if it.get("kit_version") else "")
            + ("- ticket ids: hidden\n" if hide_ids else f"- tickets: {', '.join(it['tickets'][:12])}\n"))
    blk = _first_block(log, it["tickets"]) if full_block else ""
    if blk:
        body += f"\n**First block message**\n```\n{blk}\n```\n"
    if it.get("fixed_in"):
        body += f"\n_The kit's changelog check thinks v{it['fixed_in']} fixed this ({it['fixed_why']})._\n"
    title, r1 = redact(w, title, hide_ids, short_paths, it["tickets"])
    body, r2 = redact(w, body, hide_ids, short_paths, it["tickets"])
    removed = list(dict.fromkeys(r1 + r2))
    url = f"{TRACKER}/issues/new?" + urlencode({"title": title, "body": body[:URL_BODY_MAX]})
    return {"id": lid, "title": title, "body": body, "url": url, "removed": removed, "tracker": TRACKER,
            "truncated": len(body) > URL_BODY_MAX}


def link(title: str, body: str) -> str:
    """The pre-filled link for a draft you edited (the page sends the edited text back)."""
    return f"{TRACKER}/issues/new?" + urlencode({"title": title[:250], "body": (body or "")[:URL_BODY_MAX]})


# ---------- "probably fixed in vX" ----------
def changelog_text() -> str:
    here = Path(__file__).resolve().parent
    for p in (here / "CHANGELOG.md", here.parent.parent / "CHANGELOG.md"):
        try:
            return p.read_text(encoding="utf-8")
        except OSError:
            continue
    return ""


def entries(text: str | None = None) -> list[tuple[str, str]]:
    """[(version, entry text)] newest first."""
    return [(m.group(1), m.group(0).strip()) for m in _ENTRY.finditer(text if text is not None else changelog_text())]


FIX_PROMPT = """Below are problems that coding agents reported about a tool called AgenticKit (the kit), and the kit's \
changelog entries released after each problem was first reported. For each problem decide whether ONE changelog entry \
clearly fixes that same behaviour. Be strict: a related area is not enough; say null unless the entry clearly changes \
what the problem describes.
Answer with one JSON object per line and nothing else:
{"id": "<problem id>", "fixed_in": "<version like 0.80.46, or null>", "why": "<at most 15 words>"}

PROBLEMS
"""


def check_fixed(w: Path, call=None, force: bool = False, now: float | None = None) -> dict:
    """Ask a small model which open kit issues a newer changelog entry fixes. {"checked": n, "fixed": n} or {"skipped": why}."""
    now = time.time() if now is None else now
    open_ = [i for i in items(w) if i["status"] in ("new", "sent") and not i.get("fixed_in")]
    if not open_:
        return {"skipped": "nothing open"}
    ver = _version()
    st = _state(w)
    key = ver + "|" + ",".join(sorted(i["id"] for i in open_))
    if not force and st.get("fix_key") == key:
        return {"skipped": "already checked"}
    if not force and st.get("fix_version") == ver and now - float(st.get("fix_at") or 0) < CHECK_EVERY_S:
        return {"skipped": "checked today"}
    try:
        from . import ext as _ext
        if call is None and not _ext.call("providers.hosted_ok", Path(w), "", default=True):
            return {"skipped": "sovereign routing"}
    except Exception:
        return {"skipped": "routing unknown"}
    es = entries()
    if not es:
        return {"skipped": "no changelog"}
    shown: set[str] = set()
    blocks = []
    for i in open_:
        since = i.get("kit_version") or ""
        newer = [(v, t) for v, t in es if (since and _vt(v) > _vt(since))] if since else es[:5]
        newer = newer[:8]
        if not newer:
            continue
        shown.update(v for v, _ in newer)
        blocks.append((i, newer))
    if not blocks:
        st.update(fix_key=key, fix_version=ver, fix_at=now); _save_state(w, st)
        return {"checked": 0, "fixed": 0}
    prompt = FIX_PROMPT + "\n".join(f'- id {i["id"]}: {i["text"]}' for i, _ in blocks) + "\n\nCHANGELOG ENTRIES\n"
    seen_v = set()
    for _, newer in blocks:
        for v, t in newer:
            if v not in seen_v:
                seen_v.add(v)
                prompt += "\n" + t[:2500] + "\n"
    if call is None:
        from . import summaries as SM
        text = SM.once(w, prompt, model="haiku", effort="low", timeout=180.0)
    else:
        text = call(prompt, model="haiku", effort="low", timeout=180.0)
    fixed = 0
    got: dict[str, tuple[str, str]] = {}
    for ln in (text or "").splitlines():
        ln = ln.strip().strip(",")
        if not ln.startswith("{"):
            continue
        try:
            j = json.loads(ln)
        except ValueError:
            continue
        v = str(j.get("fixed_in") or "").lstrip("v").strip()
        if j.get("id") and v and v in shown:
            got[str(j["id"])] = (v, str(j.get("why") or "")[:120])
    if got:
        from . import learnstore as _b
        with _b._lock:
            data = _b.load_proposals(w)
            for x in data["items"]:
                if x["id"] in got and x.get("state") == "kit" and not x.get("fixed_in"):
                    x["fixed_in"], x["fixed_why"] = got[x["id"]]
                    fixed += 1
            _b._save(w, data)
    st.update(fix_key=key, fix_version=ver, fix_at=now)
    _save_state(w, st)
    return {"checked": len(blocks), "fixed": fixed}
