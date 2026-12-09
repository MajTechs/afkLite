"""Failure classifier + flaky-test ledger (UPGRADES §56.7/§56.8).

classify(rc, stderr, tail) -> (cls, detail) with cls in limit/infra/flaky/code/agent.
Usage-limit stops (cls=limit) are paused, not failed; infra is retried once; a test that
fails-then-passes is recorded, and a repeat flaky becomes a NEEDS YOU card carrying a
pre-written P0 bug ticket for the user to approve.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

_LIMIT = re.compile(r"session limit|usage limit|rate[_ ]?limit|you've hit your|resets? (at|in)|\b429\b", re.I)
_INFRA = re.compile(r"connection (reset|refused|closed)|timed? ?out|ETIMEDOUT|ENOTFOUND|ECONNRESET|"
                    r"socket hang up|network (is )?unreachable|proxy|TLS|certificate|temporarily unavailable|"
                    r"\b50[234]\b", re.I)
_CODE = re.compile(r"tests? failed|FAILED|build (failed|error)|compilation (failed|error)|"
                   r"assertion|error:|undefined reference|cannot find", re.I)
# v0.80.54 a gateway that turns down a model id it lists (seen live: "[claude-code:unrecognized_model] {"model": …}") —
# an availability blip on that endpoint, not the agent's failure: wait and retry (or the model's fallback), no handoff
_MODEL = re.compile(r"unrecognized_model|model_not_found|issue with the selected model|unknown[_ ]model|invalid[_ ]model|"
                    r"model[_ ](is[_ ])?not[_ ](found|available|supported|allowed)|not_found_error[^\n]{0,120}model|"
                    r"model\W{1,3}[\w./:@-]+\W{1,3}(is not|isn't|was not) (found|supported|available|recognized|allowed)", re.I)
_MODEL_ID = re.compile(r"selected model \(([^)\s]+)\)|[\"']model[\"']\s*:\s*[\"']([^\"']+)[\"']|model[: ]+[`'\"]?([\w./:@-]+)[`'\"]?\s+(?:is not|isn't|was not)", re.I)
_RESET = re.compile(r"resets?\s+(?:at\s+)?([0-9]{1,2}:[0-9]{2}\s*(?:[ap]m)?|[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9:]+)", re.I)


def classify(rc: int, stderr: str, tail: str = "") -> tuple[str, str]:
    """Best-effort class from the exit code + stderr + a tail of the stream/log."""
    text = f"{stderr}\n{tail}"
    if _MODEL.search(text):
        return "model", "the endpoint rejected the model" + (f" {rejected_model(text)}" if rejected_model(text) else "")
    if _LIMIT.search(text):
        return "limit", "usage/session limit or 429"
    if _INFRA.search(text):
        return "infra", "network / infrastructure error"
    if rc != 0 and _CODE.search(text):
        return "code", "build or test failure"
    if rc != 0:
        return "agent", f"non-zero exit ({rc})"
    return "agent", "unclassified"


def session_errors(stream: str, n: int = 4000) -> str:
    """v0.80.43 the text a limit / infra verdict may read from a stream-json session: its error and result events and
    any line that isn't JSON — never tool output or the agent's own text. A ticket about retrying HTTP 429 put "429" in
    the stream's last 2,000 characters, and its crash was filed as a usage limit."""
    out = []
    for ln in (stream or "").splitlines()[-400:]:
        s = ln.strip()
        if not s:
            continue
        try:
            o = json.loads(s)
        except ValueError:
            out.append(s)
            continue
        if not isinstance(o, dict):
            continue
        t = o.get("type")
        if t == "result" and (o.get("is_error") or str(o.get("subtype") or "").startswith("error")):
            out.append(str(o.get("result") or o.get("subtype") or ""))
        elif t in ("error", "api_error") or (t == "system" and o.get("subtype") in ("api_error", "error")):
            e = o.get("error")
            out.append(json.dumps(e) if isinstance(e, (dict, list)) else str(e or o.get("message") or ""))
        elif t == "assistant" and (o.get("error") or (o.get("message") or {}).get("model") == "<synthetic>"):
            if isinstance(o.get("error"), str):   # v0.80.54 Claude Code's error code ("model_not_found", "rate_limit")
                out.append(o["error"])
            for b in ((o.get("message") or {}).get("content") or []):   # Claude Code's own "API Error: 429 …" line
                if isinstance(b, dict) and b.get("type") == "text":
                    out.append(str(b.get("text") or ""))
    return "\n".join(out)[-n:]


def is_limit_stop(stderr: str, tail: str = "") -> bool:
    return bool(_LIMIT.search(f"{stderr}\n{tail}"))


def is_model_rejected(text: str) -> bool:
    """v0.80.54 the endpoint turned the model down (unrecognized / not found / not available)."""
    return bool(_MODEL.search(text or ""))


def rejected_model(text: str) -> str:
    """The model id the endpoint turned down, when the error names it ('' otherwise)."""
    for m in _MODEL_ID.finditer(text or ""):
        v = next((g for g in m.groups() if g), "").strip()
        if v and v.lower() not in ("model", "the"):
            return v
    return ""


def parse_reset(text: str) -> str:
    m = _RESET.search(text or "")
    return m.group(1) if m else ""


# --- flaky ledger ---
_FLAKY = ".agentickit/flaky.jsonl"


def record_flaky(workdir: Path, test: str, ticket: str = "") -> int:
    """Record a fail-then-pass test; return how many times it has now flaked."""
    p = Path(workdir) / _FLAKY
    seen = 0
    try:
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                if r.get("test") == test:
                    seen = max(seen, r.get("count", 1))
    except Exception:
        pass
    count = seen + 1
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"test": test, "ticket": ticket, "count": count,
                                 "at": datetime.now().isoformat(timespec="seconds")}) + "\n")
    except Exception:
        pass
    return count


def flaky_history(workdir: Path) -> dict:
    p = Path(workdir) / _FLAKY
    out: dict[str, int] = {}
    try:
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                out[r.get("test", "?")] = max(out.get(r.get("test", "?"), 0), r.get("count", 1))
    except Exception:
        pass
    return out


def flk_id(test: str) -> str:
    """v0.80.58 a stable id for a test's fix ticket. It was `hash(test)`, which Python randomises per process: every
    card proposed a new FLK ticket for the same test."""
    import hashlib
    return f"FLK-{int(hashlib.sha1(test.encode('utf-8')).hexdigest()[:8], 16) % 10000:04d}"


_CARDS = ".agentickit/flaky_cards.json"
RECARD_DAYS = 7


def flaky_card_due(workdir: Path, test: str, count: int, now: float | None = None) -> tuple[bool, str]:
    """v0.80.58 one open [FLAKY] card per test (seen: 41 cards in 7 days on 3 checks, one per ticket that met the flake).
    (due, why): a card is due the first time a test repeats; then not again while its fix ticket is on the board and not
    done, nor within RECARD_DAYS of the last card; again once the fix ticket is done and it still flakes."""
    import time as _t
    now = _t.time() if now is None else now
    w = Path(workdir)
    fid = flk_id(test)
    status = ""
    try:
        from .backlog import load_backlog
        t = load_backlog(w / "BACKLOG.md").get(fid)
        status = (t.status if t else "") or ""
    except Exception:
        pass
    try:
        cards = json.loads((w / _CARDS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cards = {}
    last = cards.get(test) or {}
    if status and status != "done":
        due, why = False, f"{fid} is on the board ({status})"
    elif status == "done":
        due = not last.get("after_done")
        why = f"it flaked again after {fid} was done"
    elif last and now - float(last.get("at") or 0) < RECARD_DAYS * 86400:
        due, why = False, "a card for it is already open"
    else:
        due, why = True, ""
    if due:
        cards[test] = {"at": now, "count": count, "after_done": status == "done"}
    else:
        cards.setdefault(test, {}).update({"count": count, "last_flake": now})
    try:
        from .fsutil import write_text_atomic
        (w / _CARDS).parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(w / _CARDS, json.dumps(cards, indent=1))
    except Exception:
        pass
    return due, why


def bug_ticket_for_flaky(test: str, ticket: str = "", count: int = 0, again: str = "") -> str:
    """A pre-written P0 bug ticket the user can approve for a repeat-flaky test (§56.8). One card per test
    (flaky_card_due); its id is stable, so approving it once covers every later flake of the test."""
    fid = flk_id(test)
    return (f"NEEDS HUMAN: [FLAKY] test `{test}` failed-then-passed again"
            + (f" (during {ticket})" if ticket else "")
            + (f" — {count} times so far" if count else "")
            + (f"; {again}" if again else "")
            + " — approve this P0 bug ticket? (one card per test: later flakes are counted, not carded)\n"
            + f"    - {fid} | todo | P0 | Fix flaky test {test} | deps: -\n"
            + "      kind: bug\n"
            + f"      module: <set me>\n"
            + f"      Investigate why {test} is load-dependent; write a deterministic regression "
            + "test first, then fix. Do not quarantine.")
