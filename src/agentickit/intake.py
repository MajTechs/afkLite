"""v0.36 intake: a GitHub issue becomes a ticket — read through `gh`, quarantined, shown to you before it lands.

  afk intake gh#123            preview, then ask: backlog / start now / cancel
  afk intake 123 --start       straight in and started (still refused when the issue reads as hostile)
  dashboard: + new task → from GitHub issue

The issue's title and body are untrusted text (anyone can open an issue): they go through the quarantine lint
(`quarantine.lint`), are fenced as quoted data in the ticket, and — with `security.quarantine.summarise` on — a
model with no tools rewrites them into plain requirements first. An issue that reads as hostile can still be added
to the backlog for you to read, but it is never started from here.

When the ticket lands, the kit posts one comment on the issue (ticket, merge commit, cost) and leaves it open for
you to close (`intake.comment_on_merge`, default on). Nothing else is written to GitHub.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
from pathlib import Path

REF = re.compile(r"^(?:gh#|#)?(?:(?P<repo>[\w.-]+/[\w.-]+)#)?(?P<num>\d+)$")
URL = re.compile(r"github\.com/(?P<repo>[\w.-]+/[\w.-]+)/issues/(?P<num>\d+)")


def parse_ref(ref: str) -> tuple[str, int]:
    ref = (ref or "").strip()
    m = URL.search(ref) or REF.match(ref)
    if not m:
        raise ValueError("give an issue as 123, gh#123, owner/repo#123 or its GitHub URL")
    return (m.group("repo") or ""), int(m.group("num"))


def _gh() -> str:
    exe = shutil.which("gh")
    if not exe:
        raise RuntimeError("the GitHub CLI `gh` is not installed or not on PATH (https://cli.github.com), and it needs `gh auth login`")
    return exe


def fetch(workdir: Path, ref: str, runner=None) -> dict:
    repo, num = parse_ref(ref)
    cmd = [_gh() if runner is None else "gh", "issue", "view", str(num), "--json", "number,title,body,labels,url,author,state"]
    if repo:
        cmd += ["--repo", repo]
    if runner is not None:
        raw = runner(cmd)
    else:
        r = subprocess.run(cmd, cwd=str(workdir), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout).strip()[:300] or "gh issue view failed")
        raw = r.stdout
    d = json.loads(raw)
    d["repo"] = repo or _origin_repo(workdir)
    return d


def _origin_repo(workdir: Path) -> str:
    try:
        r = _bounded(["git", "-C", str(workdir), "remote", "get-url", "origin"], capture_output=True, text=True, timeout=10)
        m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?$", r.stdout.strip())
        return m.group(1) if m else ""
    except Exception:
        return ""


_ITEM = re.compile(r"^\s*(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)(.+)$")


from .backlog import looks_like_option as _opt


def acceptance(body: str, limit: int = 12) -> list[str]:
    """Checklist / bullet items from the issue body (the usual 'what done looks like'), skipping code blocks."""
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


def draft(workdir: Path, issue: dict) -> dict:
    """The ticket the issue would become, with the quarantine's findings. Nothing is written."""
    from . import quarantine as Q
    title = " ".join(str(issue.get("title") or "").split())[:160]
    body = str(issue.get("body") or "")
    findings = Q.lint(title + "\n" + body, f"gh#{issue.get('number')}")
    verdict = Q.verdict(findings)
    try:   # v0.58.3: personal data in an issue (a customer's email, phone, card …) never reaches an agent's brief
        from . import ext as _ext   # v0.62: from the data-guard plugin; absent → nothing masked here
        body, pii = _ext.call("pii.mask_personal", workdir, body, default=(body, {}))
    except Exception:
        pii = {}
    items = acceptance(Q.strip_hidden(body))
    labels = [l.get("name", "") for l in issue.get("labels") or [] if isinstance(l, dict)]
    kind = "bug" if any("bug" in l.lower() for l in labels) else "feature"
    detail = [f"source: gh#{issue.get('number')}" + (f" ({issue['repo']})" if issue.get("repo") else ""),
              f"issue: {issue.get('url', '')}"]
    detail += items or ["the issue gives no checklist: read it (fenced below) and write the acceptance criteria first"]
    return {"number": issue.get("number"), "repo": issue.get("repo", ""), "url": issue.get("url", ""), "state": issue.get("state", ""),
            "author": (issue.get("author") or {}).get("login", ""), "labels": labels, "title": title, "kind": kind,
            "detail": detail, "items": items, "body": body[:20000], "fenced": Q.wrap(body[:8000], f"GitHub issue #{issue.get('number')}"),
            "findings": findings[:12], "verdict": verdict, "startable": verdict != "hostile",
            "pii_masked": {k: v for k, v in (pii or {}).items() if v and k != "keys"}}


def ticket_detail(d: dict) -> str:
    """Detail lines for BACKLOG.md: source + acceptance; the issue body is referenced, not pasted (it stays untrusted)."""
    return "\n".join(d["detail"])


# ---------------- after the merge: one comment, issue left open ----------------
def _log(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "intake.jsonl"


def record(workdir: Path, row: dict) -> None:
    p = _log(workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": time.time(), **row}) + "\n")


def _rows(workdir: Path) -> list[dict]:
    try:
        return [json.loads(l) for l in _log(workdir).read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, ValueError):
        return []


def issue_for(workdir: Path, ticket: str) -> dict | None:
    for r in reversed(_rows(workdir)):
        if r.get("kind") == "imported" and r.get("ticket") == ticket:
            return r
    return None


def on_merged(workdir: Path, ticket: str, commit: str, cost: float | None = None, runner=None) -> dict | None:
    try:
        from .config_file import load_config
        on = bool(((load_config(workdir).get("intake") or {}).get("comment_on_merge", True)))
    except Exception:
        on = True
    src = issue_for(workdir, ticket)
    if not on or not src:
        return None
    if any(r.get("kind") == "commented" and r.get("ticket") == ticket and r.get("commit") == commit for r in _rows(workdir)):
        return None
    body = (f"Landed by AgenticKit as **{ticket}** in `{(commit or '')[:12]}`"
            + (f" · ${cost:.2f}" if cost else "") + ". Leaving this issue open for you to verify and close.")
    cmd = ["gh", "issue", "comment", str(src["number"]), "--body", body]
    if src.get("repo"):
        cmd += ["--repo", src["repo"]]
    try:
        if runner is not None:
            runner(cmd)
        else:
            cmd[0] = _gh()
            r = subprocess.run(cmd, cwd=str(workdir), capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip()[:200])
        row = {"kind": "commented", "ticket": ticket, "number": src["number"], "repo": src.get("repo", ""), "commit": commit}
    except Exception as e:
        row = {"kind": "comment_failed", "ticket": ticket, "number": src["number"], "error": str(e)[:200]}
    record(workdir, row)
    return row
