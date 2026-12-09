"""v0.64 ticket importers (core, free): Jira and Notion items become tickets — picked, previewed, fenced.

  Jira    Cloud (https://<site>.atlassian.net, your email + an API token) or Server / Data Center (a personal access
          token). Search by JQL or text; one issue per ticket.
  Notion  one database you pick (share it with your integration); its title column is the ticket title, the page's
          text is the body, a status column (status or select) is written back.

Everything an item says is untrusted (anyone who can edit it can write to an agent): it goes through the quarantine
lint, personal data is masked (when the PII guard is on), and the text reaches agents fenced as quoted data. A
hostile-looking item can go to the backlog for you to read, but is never started from here.

Status back (one way, never read back): when a run of the ticket starts → the "in progress" status; when it merges →
the "done" status and one comment with the ticket and merge commit. Each can be turned off; a failure is recorded and
shown, never retried in a loop.

Config `sources:` in config.yaml; tokens in .agentickit/secrets.env (AGENTICKIT_JIRA_TOKEN, AGENTICKIT_NOTION_TOKEN).
Plain HTTPS with the standard library: no new dependency.
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SOURCES = ("jira", "notion")
SECRET = {"jira": "AGENTICKIT_JIRA_TOKEN", "notion": "AGENTICKIT_NOTION_TOKEN"}
NOTION_VERSION = "2022-06-28"
DEFAULTS = {
    "jira": {"url": "", "kind": "cloud", "email": "", "jql": "", "start_status": "In Progress", "done_status": "Done",
             "status_back": True, "comment": True},
    "notion": {"database": "", "title_prop": "", "status_prop": "Status", "start_status": "In progress", "done_status": "Done",
               "status_back": True, "comment": True},
}
LOG = ".agentickit/imports.jsonl"
TIMEOUT = 30
_lock = threading.RLock()
# tests replace this: fn(method, url, headers, body_bytes) -> (status, parsed json | text)
TRANSPORT = None


# ---------------- config ----------------
def settings(w: Path) -> dict:
    try:
        from .config_file import load_config
        s = (load_config(w).get("sources") or {})
    except Exception:
        s = {}
    out = {}
    for k, d in DEFAULTS.items():
        v = s.get(k) if isinstance(s.get(k), dict) else {}
        out[k] = {**d, **{kk: vv for kk, vv in v.items() if kk in d}}
    return out


def _token(w: Path, src: str) -> str:
    try:
        from .config_file import load_secrets
        return str(load_secrets(w).get(SECRET[src], "") or "").strip()
    except Exception:
        return ""


def ready(w: Path, src: str, cfg: dict | None = None) -> tuple[bool, str]:
    c = (cfg or settings(w))[src]
    if src == "jira":
        if not str(c["url"]).startswith(("https://", "http://")):
            return False, "set the Jira URL"
        if c["kind"] == "cloud" and not c["email"]:
            return False, "set the email of the Jira account"
    if src == "notion" and not c["database"]:
        return False, "pick the Notion database"
    if not _token(w, src):
        return False, "add the token"
    return True, ""


def save_settings(w: Path, src: str, values: dict, token: str | None = None) -> dict:
    """Settings → Ticket sources: write config `sources.<src>` (known keys only) and the token to secrets.env."""
    if src not in SOURCES:
        raise ValueError(f"unknown source {src!r}")
    from .config_file import load_config, set_section_option
    cur = dict(((load_config(w).get("sources") or {}).get(src) or {}))
    for k, v in (values or {}).items():
        if k not in DEFAULTS[src]:
            continue
        d = DEFAULTS[src][k]
        if isinstance(d, bool):
            v = bool(v)
        else:
            v = str(v or "").strip()
        if k == "kind" and v not in ("cloud", "server"):
            raise ValueError("kind: cloud or server")
        if k == "url" and v:
            if not v.startswith(("https://", "http://")):
                raise ValueError("the Jira URL starts with https://")
            v = v.rstrip("/")
        if k == "database" and v:
            v = notion_id(v)
        cur[k] = v
    set_section_option(w, "sources", src, cur)
    if token is not None and str(token).strip():
        _write_secret(w, SECRET[src], str(token).strip())
    return settings(w)[src]


def _write_secret(w: Path, name: str, value: str) -> None:
    from .config_file import write_secret
    write_secret(w, name, value)


def notion_id(s: str) -> str:
    """A Notion database / page id from an id or its URL (32 hex chars, dashes optional)."""
    m = re.findall(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", s or "")
    if not m:
        raise ValueError("not a Notion id or link (it has 32 hex characters)")
    h = m[-1].replace("-", "").lower()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


# ---------------- http ----------------
class SourceError(RuntimeError):
    pass


def _http(method: str, url: str, headers: dict, body=None):
    data = json.dumps(body).encode() if body is not None else None
    hdr = {"Accept": "application/json", **headers}
    if data is not None:
        hdr["Content-Type"] = "application/json"
    if TRANSPORT is not None:
        st, out = TRANSPORT(method, url, hdr, data)
    else:
        req = urllib.request.Request(url, data=data, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                st, raw = r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            st, raw = e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise SourceError(f"could not reach {urllib.parse.urlsplit(url).netloc}: {getattr(e, 'reason', e)}")
        try:
            out = json.loads(raw) if raw.strip() else {}
        except ValueError:
            out = raw
    if st >= 400:
        msg = ""
        if isinstance(out, dict):
            msg = "; ".join(out.get("errorMessages") or []) or str(out.get("message") or "") or json.dumps(out.get("errors") or "")[:200]
        raise SourceError({401: "the token was refused (401)", 403: "no permission (403)", 404: "not found (404) — check the URL / id and that it is shared with you"}.get(st, f"HTTP {st}")
                          + (f": {msg[:200]}" if msg and st not in (401,) else ""))
    return out


# ---------------- Jira ----------------
def _jira(w: Path) -> tuple[dict, dict, str]:
    c = settings(w)["jira"]
    ok, why = ready(w, "jira")
    if not ok:
        raise SourceError(f"Jira: {why} (Settings → Ticket sources)")
    tok = _token(w, "jira")
    if c["kind"] == "cloud":
        auth = "Basic " + base64.b64encode(f"{c['email']}:{tok}".encode()).decode()
        api = "/rest/api/3"
    else:
        auth = "Bearer " + tok
        api = "/rest/api/2"
    return c, {"Authorization": auth}, c["url"].rstrip("/") + api


def adf_text(node) -> str:
    """Atlassian document format → plain text (paragraphs, lists as '- ', code kept)."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    out: list[str] = []

    def walk(n, prefix=""):
        t = n.get("type")
        if t == "text":
            out.append(n.get("text", "")); return
        if t == "hardBreak":
            out.append("\n"); return
        if t == "mention":
            out.append((n.get("attrs") or {}).get("text", "@someone")); return
        if t == "listItem":
            out.append(prefix)
        if t == "taskItem":
            out.append("- [x] " if (n.get("attrs") or {}).get("state") == "DONE" else "- [ ] ")
        sub = {"bulletList": "- ", "orderedList": "1. "}.get(t, prefix)
        for k in n.get("content") or []:
            walk(k, sub)
        if t in ("paragraph", "heading", "codeBlock", "blockquote", "taskItem") or (t == "listItem" and out and not out[-1].endswith("\n")):
            out.append("\n")

    walk(node)
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def _jira_row(c: dict, it: dict) -> dict:
    f = it.get("fields") or {}
    return {"source": "jira", "ref": f"jira:{it['key']}", "key": it["key"], "title": str(f.get("summary") or ""),
            "status": ((f.get("status") or {}).get("name") or ""), "type": ((f.get("issuetype") or {}).get("name") or ""),
            "url": f"{c['url'].rstrip('/')}/browse/{it['key']}"}


_KEY = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")


def jira_search(w: Path, q: str = "", limit: int = 25) -> list[dict]:
    c, h, api = _jira(w)
    q = (q or "").strip()
    if _KEY.match(q.upper()):
        return [_jira_row(c, _http("GET", f"{api}/issue/{q.upper()}?fields=summary,status,issuetype", h))]
    if q and re.search(r"\b(project|status|assignee|labels?|sprint|order by|text)\b\s*(=|~|in\b|is\b|by\b)", q, re.I):
        jql = q
    else:
        base = c["jql"] or "statusCategory != Done"
        jql = f"({base}) AND text ~ \"{q.replace(chr(34), '')}\"" if q else base
        if "order by" not in jql.lower():
            jql += " ORDER BY updated DESC"
    fields = "summary,status,issuetype"
    if c["kind"] == "cloud":   # Cloud: /search/jql (the old /search is gone there)
        d = _http("GET", f"{api}/search/jql?" + urllib.parse.urlencode({"jql": jql, "fields": fields, "maxResults": limit}), h)
    else:
        d = _http("GET", f"{api}/search?" + urllib.parse.urlencode({"jql": jql, "fields": fields, "maxResults": limit}), h)
    return [_jira_row(c, it) for it in (d.get("issues") or [])][:limit]


def jira_fetch(w: Path, key: str) -> dict:
    c, h, api = _jira(w)
    it = _http("GET", f"{api}/issue/{urllib.parse.quote(key)}?fields=summary,description,status,issuetype,labels,reporter,priority", h)
    f = it.get("fields") or {}
    body = adf_text(f.get("description")) if c["kind"] == "cloud" else str(f.get("description") or "")
    row = _jira_row(c, it)
    return {**row, "body": body, "labels": [str(x) for x in f.get("labels") or []],
            "author": ((f.get("reporter") or {}).get("displayName") or ""), "priority": ((f.get("priority") or {}).get("name") or "")}


def _jira_status(w: Path, key: str, target: str) -> str:
    c, h, api = _jira(w)
    d = _http("GET", f"{api}/issue/{urllib.parse.quote(key)}/transitions", h)
    ts = d.get("transitions") or []
    t = next((x for x in ts if str((x.get("to") or {}).get("name") or "").lower() == target.lower()), None) \
        or next((x for x in ts if str(x.get("name") or "").lower() == target.lower()), None)
    if t is None:
        cur = _http("GET", f"{api}/issue/{urllib.parse.quote(key)}?fields=status", h)
        if str(((cur.get("fields") or {}).get("status") or {}).get("name") or "").lower() == target.lower():
            return "already there"
        raise SourceError(f"no transition to “{target}” from here (has: {', '.join(sorted({(x.get('to') or {}).get('name') or x.get('name') for x in ts})) or 'none'})")
    _http("POST", f"{api}/issue/{urllib.parse.quote(key)}/transitions", h, {"transition": {"id": t["id"]}})
    return "moved"


def _jira_comment(w: Path, key: str, text: str) -> None:
    c, h, api = _jira(w)
    body = ({"body": {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]}}
            if c["kind"] == "cloud" else {"body": text})
    _http("POST", f"{api}/issue/{urllib.parse.quote(key)}/comment", h, body)


# ---------------- Notion ----------------
def _notion(w: Path) -> tuple[dict, dict]:
    c = settings(w)["notion"]
    ok, why = ready(w, "notion")
    if not ok:
        raise SourceError(f"Notion: {why} (Settings → Ticket sources)")
    return c, {"Authorization": f"Bearer {_token(w, 'notion')}", "Notion-Version": NOTION_VERSION}


def notion_schema(w: Path) -> dict:
    """The database's columns: {title, props: {name: type}, statuses: {name: [options]}}."""
    c, h = _notion(w)
    d = _http("GET", f"https://api.notion.com/v1/databases/{c['database']}", h)
    props = {k: v.get("type") for k, v in (d.get("properties") or {}).items()}
    opts = {}
    for k, v in (d.get("properties") or {}).items():
        t = v.get("type")
        if t in ("status", "select"):
            opts[k] = [o.get("name") for o in ((v.get(t) or {}).get("options") or [])]
    title = next((k for k, t in props.items() if t == "title"), "")
    name = "".join(x.get("plain_text", "") for x in d.get("title") or [])
    return {"name": name, "title": title, "props": props, "statuses": opts}


def _rt(xs) -> str:
    return "".join(x.get("plain_text", "") for x in xs or [])


def _notion_row(c: dict, page: dict, tprop: str) -> dict:
    p = page.get("properties") or {}
    title = _rt((p.get(tprop) or {}).get("title")) if tprop else ""
    if not title:
        title = next((_rt(v.get("title")) for v in p.values() if v.get("type") == "title"), "")
    st = p.get(c["status_prop"]) or {}
    status = ((st.get(st.get("type") or "") or {}) or {}).get("name", "") if st.get("type") in ("status", "select") else ""
    return {"source": "notion", "ref": f"notion:{page['id']}", "key": page["id"][:8], "title": title, "status": status,
            "type": "", "url": page.get("url", "")}


def notion_search(w: Path, q: str = "", limit: int = 25) -> list[dict]:
    c, h = _notion(w)
    tprop = c["title_prop"] or notion_schema(w)["title"]
    body: dict = {"page_size": min(100, limit), "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}]}
    if q.strip():
        body["filter"] = {"property": tprop, "title": {"contains": q.strip()}}
    d = _http("POST", f"https://api.notion.com/v1/databases/{c['database']}/query", h, body)
    return [_notion_row(c, pg, tprop) for pg in (d.get("results") or [])][:limit]


_BLOCK_TEXT = ("paragraph", "heading_1", "heading_2", "heading_3", "bulleted_list_item", "numbered_list_item", "to_do",
               "quote", "callout", "toggle", "code")


def _blocks_text(w: Path, h: dict, pid: str, depth: int = 0) -> list[str]:
    out, cur = [], None
    for _ in range(10):   # pages of 100 blocks
        url = f"https://api.notion.com/v1/blocks/{pid}/children?page_size=100" + (f"&start_cursor={cur}" if cur else "")
        d = _http("GET", url, h)
        for b in d.get("results") or []:
            t = b.get("type")
            if t not in _BLOCK_TEXT:
                continue
            txt = _rt((b.get(t) or {}).get("rich_text"))
            pre = {"bulleted_list_item": "- ", "numbered_list_item": "1. ", "heading_1": "# ", "heading_2": "## ", "heading_3": "### ", "quote": "> "}.get(t, "")
            if t == "to_do":
                pre = "- [x] " if (b.get(t) or {}).get("checked") else "- [ ] "
            if t == "code":
                txt = "```\n" + txt + "\n```"
            out.append("  " * depth + pre + txt)
            if b.get("has_children") and depth < 2 and t != "code":
                out += _blocks_text(w, h, b["id"], depth + 1)
        if not d.get("has_more"):
            break
        cur = d.get("next_cursor")
    return out


def notion_fetch(w: Path, pid: str) -> dict:
    c, h = _notion(w)
    pid = notion_id(pid)
    page = _http("GET", f"https://api.notion.com/v1/pages/{pid}", h)
    tprop = c["title_prop"] or notion_schema(w)["title"]
    row = _notion_row(c, page, tprop)
    labels = []
    for k, v in (page.get("properties") or {}).items():
        if v.get("type") == "multi_select":
            labels += [o.get("name", "") for o in v.get("multi_select") or []]
    return {**row, "body": "\n".join(_blocks_text(w, h, pid)), "labels": labels, "author": "", "priority": ""}


def _notion_status(w: Path, pid: str, target: str) -> str:
    c, h = _notion(w)
    sch = notion_schema(w)
    typ = sch["props"].get(c["status_prop"])
    if typ not in ("status", "select"):
        raise SourceError(f"the database has no status / select column “{c['status_prop']}”")
    names = sch["statuses"].get(c["status_prop"]) or []
    name = next((n for n in names if n.lower() == target.lower()), None)
    if name is None:
        raise SourceError(f"“{c['status_prop']}” has no option “{target}” (has: {', '.join(names) or 'none'})")
    _http("PATCH", f"https://api.notion.com/v1/pages/{notion_id(pid)}", h, {"properties": {c["status_prop"]: {typ: {"name": name}}}})
    return "moved"


def _notion_comment(w: Path, pid: str, text: str) -> None:
    c, h = _notion(w)
    _http("POST", "https://api.notion.com/v1/comments", h,
          {"parent": {"page_id": notion_id(pid)}, "rich_text": [{"text": {"content": text[:1900]}}]})


# ---------------- one layer ----------------
_ITEM = re.compile(r"^\s*(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)(.+)$")


from .backlog import looks_like_option as _opt


def acceptance(body: str, limit: int = 12) -> list[str]:
    """Checklist / bullet items from the body (the usual 'what done looks like'), skipping code blocks."""
    out, fence = [], False
    for ln in (body or "").splitlines():
        if ln.strip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        m = _ITEM.match(ln)
        if m:
            t = re.sub(r"\s+", " ", m.group(1)).strip()
            if 3 <= len(t) <= 300 and not _opt(t):   # v0.80: an outside bullet can't set ticket options
                out.append(t)
        if len(out) >= limit:
            break
    return out


def split_ref(ref: str) -> tuple[str, str]:
    src, _, ident = str(ref or "").partition(":")
    if src not in SOURCES or not ident:
        raise ValueError("an item is jira:KEY-1 or notion:<page id>")
    return src, ident


def search(w: Path, src: str, q: str = "", limit: int = 25) -> list[dict]:
    if src == "jira":
        return jira_search(w, q, limit)
    if src == "notion":
        return notion_search(w, q, limit)
    raise ValueError(f"unknown source {src!r}")


def fetch(w: Path, ref: str) -> dict:
    src, ident = split_ref(ref)
    return jira_fetch(w, ident) if src == "jira" else notion_fetch(w, ident)


def label(item: dict) -> str:
    return f"{'Jira' if item['source'] == 'jira' else 'Notion'} {item['key']}"


def draft(w: Path, item: dict) -> dict:
    """The ticket an item would become, with the quarantine's findings. Nothing is written."""
    from . import quarantine as Q
    title = " ".join(str(item.get("title") or "").split())[:160]
    body = str(item.get("body") or "")
    findings = Q.lint(title + "\n" + body, item["ref"])
    verdict = Q.verdict(findings)
    try:
        from . import ext as _ext
        body, pii = _ext.call("pii.mask_personal", w, body, default=(body, {}))
    except Exception:
        pii = {}
    items = acceptance(Q.strip_hidden(body))
    tl = " ".join([item.get("type") or ""] + list(item.get("labels") or [])).lower()
    kind = "bug" if "bug" in tl else "feature"
    detail = [f"source: {item['ref']}", f"issue: {item.get('url', '')}"]
    detail += items or ["the item gives no checklist: read it (fenced below) and write the acceptance criteria first"]
    return {"source": item["source"], "ref": item["ref"], "key": item["key"], "url": item.get("url", ""), "status": item.get("status", ""),
            "author": item.get("author", ""), "labels": list(item.get("labels") or []), "title": title, "kind": kind,
            "detail": detail, "items": items, "body": body[:20000], "number": item["key"],
            "fenced": Q.wrap(body[:8000], label(item)), "findings": findings[:12], "verdict": verdict, "startable": verdict != "hostile",
            "pii_masked": {k: v for k, v in (pii or {}).items() if v and k != "keys"}}


# ---------------- the record + status back ----------------
def _log(w: Path) -> Path:
    return Path(w) / LOG


def record(w: Path, row: dict) -> None:
    p = _log(w)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": time.time(), **row}) + "\n")


def rows(w: Path) -> list[dict]:
    try:
        return [json.loads(l) for l in _log(w).read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, ValueError):
        return []


def source_of(w: Path, ticket: str) -> dict | None:
    for r in reversed(rows(w)):
        if r.get("kind") == "imported" and r.get("ticket") == ticket:
            return r
    return None


def imported_refs(w: Path) -> dict:
    """ref → ticket, for the picker ("already a ticket")."""
    return {r["ref"]: r["ticket"] for r in rows(w) if r.get("kind") == "imported"}


def status_back(w: Path, ticket: str, phase: str, commit: str = "", cost: float | None = None) -> dict | None:
    """phase "started" → the in-progress status; "merged" → the done status + one comment. Once per ticket and phase."""
    src = source_of(w, ticket)
    if not src:
        return None
    if any(r.get("kind") == "status" and r.get("ticket") == ticket and r.get("phase") == phase and r.get("ok") for r in rows(w)):
        return None
    s, ident = split_ref(src["ref"])
    c = settings(w)[s]
    row = {"kind": "status", "ticket": ticket, "ref": src["ref"], "phase": phase, "ok": True, "did": []}
    try:
        if c["status_back"]:
            target = c["start_status"] if phase == "started" else c["done_status"]
            if target:
                r = _jira_status(w, ident, target) if s == "jira" else _notion_status(w, ident, target)
                row["did"].append(f"status → {target} ({r})")
        if phase == "merged" and c["comment"]:
            text = (f"Landed by AgenticKit as {ticket}" + (f" in {commit[:12]}" if commit else "")
                    + (f" · ${cost:.2f}" if cost else "") + ".")
            _jira_comment(w, ident, text) if s == "jira" else _notion_comment(w, ident, text)
            row["did"].append("comment")
    except Exception as e:
        row.update({"ok": False, "error": str(e)[:240]})
    if row["did"] or not row["ok"]:
        record(w, row)
    return row


def status_back_async(w: Path, ticket: str, phase: str, commit: str = "", cost: float | None = None) -> None:
    if not ticket or not source_of(w, ticket):
        return
    threading.Thread(target=status_back, args=(w, ticket, phase, commit, cost), daemon=True).start()


def overview(w: Path) -> dict:
    """Settings / the picker: each source's settings (no token), whether it is ready, and the last status-back results."""
    cfg = settings(w)
    out = {}
    for s in SOURCES:
        ok, why = ready(w, s, cfg)
        out[s] = {**cfg[s], "ready": ok, "why": why, "token_set": bool(_token(w, s))}
    last = [r for r in rows(w) if r.get("kind") == "status"][-8:]
    return {"sources": out, "recent": list(reversed(last)),
            "imported": sum(1 for r in rows(w) if r.get("kind") == "imported")}
