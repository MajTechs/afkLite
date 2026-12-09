"""v0.80.57 can this ticket run without you? Checked before auto-continue starts it — a fresh ticket or a handoff's next step.

Seen on a live project: a third of a week's spend went on runs that could not finish on their own — the next step was
"after <the owner> marks 20–30 Shorts…", "once access to F:\\… is granted", "after 12:00, when the quota resets",
"with a Gemini key". Each run read the whole ticket, worked until it hit the wall, and handed off; one ticket took 8 runs.

Rules first, no model: a secret the text names that isn't set, a folder outside the project that isn't on this PC, a
time or quota to wait for, and (in a handoff's next step) a person who has to do something. Unclear text — a person
mentioned in a ticket, where it may just describe the app's users — goes to a small model (Haiku), once per text.
Not ready → the ticket is parked with a NEEDS YOU card saying what it waits for. Parked once per text version: when you
put it back in to do, it starts.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

_STATE = ".agentickit/readiness.json"

_SECRET = re.compile(r"\b([A-Z][A-Z0-9_]{2,}_(?:API_KEY|KEY|TOKEN|SECRET))\b")
_ABS_PATH = re.compile(r"(?<![\w/])([A-Za-z]:[\\/][^\s`'\"<>|*?,;)]+|/(?:Users|home|mnt|Volumes)/[^\s`'\"<>|*?,;)]+)")
# v0.83.0 a path only blocks when the text asks to use it. Seen on two real issues: a path in a pasted error message
# (`Could not read contents of '/home/user/.config/bat/config'`) and in a fenced test log parked the ticket as
# "never started". Code fences and quoted lines are what was printed, not what the ticket needs; elsewhere a missing path
# blocks only right after a word that asks to use it ("copy from", "in", "read", "needs"…), else a small model reads it.
_FENCE = re.compile(r"```.*?(?:```|$)|~~~.*?(?:~~~|$)", re.S)
_QUOTED = re.compile(r"^\s*>.*$", re.M)   # quoted lines (a pasted reply / log)
_EXAMPLE_HOME = re.compile(r"^/(?:home|users)/(?:user|username|you|me|name|someone|<[^>]*>|\$user|\{user\})(?:/|$)")
_ACCESS = re.compile(r"\b(?:access to|copy to|save to|write to|from|in|into|under|inside|at|access|read|reads|open|opens|copy|copies|load|loads|use|uses|using|"
                     r"needs?|requires?|mount|mounted|point(?:s|ed)? (?:to|at)|folder|directory|drive|path|files? in)\b\W*\S{0,3}$", re.I)


def _prose(t: str) -> str:
    """The text without code fences and quoted lines (blanked, offsets kept)."""
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))
    return _QUOTED.sub(blank, _FENCE.sub(blank, t.replace("\r\n", "\n")))


_WAIT_TIME = re.compile(r"\b(?:after|once|when|until|wait(?:ing)? (?:for|until))\b[^.\n]{0,50}?"
                        r"\b(\d{1,2}:\d{2}(?:\s*(?:am|pm|local|utc))?|tomorrow|midnight|(?:the )?quota|rate[- ]limit|"
                        r"(?:the )?limit resets?|resets?)\b", re.I)
_PERSON_VERB = (r"(?:mark|marks|marked|label|labels|labelled|labeled|review|reviews|approve|approves|grant|grants|granted|"
                r"give|gives|provide|provides|set|sets|add|adds|record|records|choose|chooses|decide|decides|upload|uploads|"
                r"confirm|confirms|log(?:s|ged)? ?in|sign(?:s|ed)? ?in|run|runs|play|plays|test|tests|answer|answers)")
_GRANTED = re.compile(r"\b(?:access|permission)\b[^.\n]{0,60}?\b(?:is|are|has been|have been|gets|get)?\s*(?:granted|given)\b", re.I)
_MAYBE = re.compile(r"\b(manual(?:ly)?|by hand|a human|the owner|the user|ask (?:you|the owner)|wait(?:ing)? for|"
                    r"api key|credentials?|sign(?:ed)? in|log(?:ged)? in|quota|background (?:process|job)|still running)\b", re.I)


def _names(w: Path) -> list[str]:
    """People whose action a step may wait for: readiness.names, plus the repo's git user (first name)."""
    out = []
    try:
        from .config_file import load_config
        out += [str(x).strip() for x in ((load_config(Path(w)).get("readiness") or {}).get("names") or []) if str(x).strip()]
    except Exception:
        pass
    try:
        from .proc import run as _bounded
        r = _bounded(["git", "-C", str(w), "config", "user.name"], capture_output=True, text=True, timeout=10)
        n = (r.stdout or "").strip().split()
        if n and len(n[0]) > 2:
            out.append(n[0])
    except Exception:
        pass
    return list(dict.fromkeys(out))


def _person_re(names: list[str]):
    who = r"you|the owner|the user|a human|a person|someone|" + "|".join(re.escape(n) for n in names) if names else \
        r"you|the owner|the user|a human|a person|someone"
    return re.compile(r"\b(?:after|once|when|until)\b[^.\n]{0,40}?\b(" + who + r")\b[^.\n]{0,30}?\b" + _PERSON_VERB + r"\b", re.I)


def _secret_set(w: Path, name: str) -> bool:
    if os.environ.get(name):
        return True
    try:
        from .config_file import load_secrets
        return bool(load_secrets(Path(w)).get(name))
    except Exception:
        return False


def rules(w: Path, text: str, next_step: bool = False) -> tuple[str, str]:
    """('wait', why) when the rules are sure it can't run; ('maybe', why) when a model should read it; ('ready', '')."""
    t = text or ""
    for m in _SECRET.finditer(t):
        if not _secret_set(w, m.group(1)):
            return "wait", f"it needs the secret {m.group(1)}, which isn't set (add it to .agentickit/secrets.env)"
    root = str(Path(w).resolve()).replace("\\", "/").lower()
    short = str(Path(w)).replace("\\", "/").lower()   # v0.85.4 a Windows 8.3 short form of the same folder
    prose = _prose(t)
    unsure = ""
    for m in _ABS_PATH.finditer(prose):
        p = m.group(1).rstrip(".:")
        norm = p.replace("\\", "/").lower()
        try:
            long_ = str(Path(p).resolve()).replace("\\", "/").lower()
        except OSError:
            long_ = norm
        if norm.startswith(root) or norm.startswith(short) or long_.startswith(root) or ".agentickit" in norm \
                or _EXAMPLE_HOME.search(norm):
            continue
        try:
            if Path(p).exists():
                continue
        except OSError:
            continue
        if _ACCESS.search(prose[max(0, m.start() - 60):m.start()]):
            return "wait", f"it needs {p}, which isn't on this PC (or the kit can't reach it)"
        unsure = unsure or f"it mentions {p}, which isn't on this PC"
    tm = _WAIT_TIME.search(t)
    if tm:
        return ("wait" if next_step else "maybe"), f"it waits for {tm.group(1)}"
    if _GRANTED.search(t):
        return ("wait" if next_step else "maybe"), "it waits for access to be granted"
    pm = _person_re(_names(w)).search(t)
    if pm:
        return ("wait" if next_step else "maybe"), f"it waits for {pm.group(1)} to do something first"
    if unsure:
        return "maybe", unsure
    if _MAYBE.search(t):
        return "maybe", "it may need a person or something from outside the project"
    return "ready", ""


ASK = ("You check whether an AI coding agent working alone in a git repository can do the step below now. It can't "
       "when a person must do something first (label, review, approve, give access, record, sign in), when a secret or "
       "account it needs isn't there, when it must wait for a time, a quota or a job outside its session, or when it "
       "needs files outside the repository. Text that only describes what the app's users do is fine (\"after the user "
       "clicks X, Y shows\").\n\nJudge ONLY from the step's text. You are not in that repository and can't see it: the "
       "folder you run in says nothing — assume the repository, its code, its earlier tickets' work and every file "
       "the text names inside the project are there.\n\nAnswer with one line: READY, or WAIT: <what it waits for, at "
       "most 15 words>.\n\nSTEP:\n")
# v0.80.73 seen live on two projects: the model judged the temp folder it runs in ("this directory is not a git repo",
# "the repo with <files> is not in this directory") and a ticket that could run was held. Such a reason is no reason.
_OWN_FOLDER = re.compile(r"\b(?:this|the current|current|working)\s+(?:directory|folder|dir)\b|not (?:in|inside) (?:this|the) "
                         r"(?:directory|folder)|not a git repo|no git repo|isn't a git repo|is not a git repository", re.I)


def _ask_model(w: Path, text: str, ticket: str) -> tuple[bool, str] | None:
    try:
        from . import ext
        if not ext.call("providers.hosted_ok", w, ticket, default=True):
            return None
        from .summaries import once
        out = (once(w, ASK + text[:2500], model=settings(w)["model"], effort="low", timeout=60) or "").strip()
    except Exception:
        return None
    line = out.splitlines()[0].strip() if out else ""
    if line.upper().startswith("WAIT"):
        why = line.split(":", 1)[1].strip() if ":" in line else "it needs something from you first"
        if _OWN_FOLDER.search(why):
            parts = [p.strip() for p in re.split(r";|\band\b(?= (?:this|the current))", why) if p.strip() and not _OWN_FOLDER.search(p)]
            if not parts:
                return True, ""              # the only reason was the folder the model itself ran in
            why = "; ".join(parts)
        return False, why
    if line.upper().startswith("READY"):
        return True, ""
    return None


def settings(w: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(Path(w)).get("readiness") or {}
    except Exception:
        c = {}
    return {"model": str(c.get("model") or "haiku"), "use_model": c.get("use_model", True) is not False}


def _load(w: Path) -> dict:
    try:
        return json.loads((Path(w) / _STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(w: Path, d: dict) -> None:
    try:
        from .fsutil import write_text_atomic
        p = Path(w) / _STATE
        p.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(p, json.dumps(d, indent=1))
    except Exception:
        pass


def check(w: Path, ticket: str, text: str, next_step: str = "") -> dict:
    """{ready, why, how: rules|model|override|cached}. `text` = the ticket; `next_step` = a handoff's next step (stricter)."""
    w = Path(w)
    body = (next_step.strip() + "\n\n" + text) if next_step.strip() else text
    h = hashlib.sha1(body.encode("utf-8", "replace")).hexdigest()[:16]
    st = _load(w)
    rec = st.get(ticket) or {}
    held = list(rec.get("parked_all") or ([rec["parked"]] if rec.get("parked") else []))
    if h in held:                                  # parked for this very text, and you put it back: it runs
        return {"ready": True, "why": "", "how": "override"}
    if rec.get("hash") == h and rec.get("ready") is not None:
        return {"ready": bool(rec["ready"]), "why": rec.get("why", ""), "how": "cached"}
    verdict, why, how = "ready", "", "rules"
    asked = body
    if next_step.strip():
        # v0.80.71 a handed-off ticket has already run with this text (it was ready, or you put it back after a hold):
        # only its next step is judged. Seen live: a ticket put back after a hold ran, asked its question, got the answer
        # — and was held again for the same ticket text, because the handoff's next step made it look like a new text.
        verdict, why = rules(w, next_step, next_step=True)
        asked = next_step.strip()
    else:
        verdict, why = rules(w, text)
    if verdict == "maybe":
        r = _ask_model(w, asked, ticket) if settings(w)["use_model"] else None
        if r is None:
            verdict, why = "ready", ""             # unsure and no model: run it, as before
        else:
            verdict, why, how = ("ready" if r[0] else "wait"), r[1], "model"
    ready = verdict != "wait"
    # v0.80.71 what you already put back stays remembered (a new verdict used to overwrite it: the ticket was held again)
    st[ticket] = {"hash": h, "ready": ready, "why": why, "how": how, "at": time.time(), "parked_all": held[-20:]}
    _save(w, st)
    return {"ready": ready, "why": why, "how": how}


def mark_parked(w: Path, ticket: str) -> None:
    st = _load(Path(w))
    rec = st.get(ticket) or {}
    rec["parked"] = rec.get("hash")
    rec["parked_all"] = ([x for x in (rec.get("parked_all") or []) if x != rec.get("hash")] + [rec.get("hash")])[-20:]
    st[ticket] = rec
    _save(Path(w), st)
