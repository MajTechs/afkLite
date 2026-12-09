"""v0.54 rules → checks: the "never do X" lines in your project docs, checked on every branch diff without a model.

Sources: CLAUDE.md, AGENTS.md, CONTRIBUTING.md, SECURITY.md (repo root, plus .claude/CLAUDE.md) and
.agentickit/rules.md. Two kinds of rule:
  explicit   `afk-check: forbid `TEXT` [in GLOB] — why`   (TEXT in /slashes/ is a regex)
  inferred   a bullet that starts with Never / Don't / Do not / No / Avoid / Must not and names code in backticks,
             e.g. "- Never call `eval(` in src/" → `eval(` may not appear in added lines under src/
Only ADDED lines of the branch diff are checked (old code is not blamed), test files are skipped unless the rule's
path names them. `checks.rules`: warn (default — an amber `rules` row at the merge gate) | block | off.
`GET /api/rules-checks` lists what was extracted, so a wrong inference is visible and can be reworded.
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

MODES = ("warn", "block", "off")
SOURCES = ("CLAUDE.md", "AGENTS.md", "CONTRIBUTING.md", "SECURITY.md", ".claude/CLAUDE.md", ".agentickit/rules.md")
EXPLICIT = re.compile(r"afk-check:\s*forbid\s+`([^`]+)`(?:\s+in\s+(\S+))?\s*(?:[—:-]+\s*(.*))?", re.I)
NEG = re.compile(r"^\s*(?:[-*•]|\d+\.)\s*(?:\*\*)?(never|don'?t|do not|no|avoid|must not|mustn'?t|shall not)\b", re.I)
TICK = re.compile(r"`([^`\n]{3,60})`")
IN_PATH = re.compile(r"\b(?:in|under|inside)\s+`?((?:[\w.-]+/)+[\w.*-]*|\*\*?/[\w./*-]+|[\w-]+/)`?", re.I)
_CODEISH = re.compile(r"[(.\[_:=<>]|^[a-z]+[A-Z]\w*$|^[A-Za-z_]\w*\s*\($")


def settings(workdir: Path) -> str:
    try:
        from .config_file import load_config
        _v = (((load_config(workdir) or {}).get("checks") or {}).get("rules"))
        m = "off" if _v is False else str(_v or "warn")
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def extract(text: str, source: str = "") -> list[dict]:
    """[{pattern, regex, glob, why, source, kind}] from one document."""
    out = []
    in_code = False
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = EXPLICIT.search(line)
        if m:
            pat = m.group(1)
            rx = pat.startswith("/") and pat.endswith("/") and len(pat) > 2
            out.append({"pattern": pat[1:-1] if rx else pat, "regex": rx, "glob": (m.group(2) or "").strip("`"),
                        "why": (m.group(3) or "").strip()[:160], "source": f"{source}:{n}", "kind": "explicit"})
            continue
        if not NEG.match(line):
            continue
        toks = [t for t in TICK.findall(line) if _CODEISH.search(t) and " " not in t.strip()[:3] and not t.endswith("/")]
        if not toks:
            continue
        pm = IN_PATH.search(line)
        glob = (pm.group(1) if pm else "").strip("`")
        for t in toks[:3]:
            out.append({"pattern": t, "regex": False, "glob": glob, "why": re.sub(r"\s+", " ", line.strip(" -*•"))[:160],
                        "source": f"{source}:{n}", "kind": "inferred"})
    return out


def rules(workdir: Path) -> list[dict]:
    w = Path(workdir)
    out = []
    for s in SOURCES:
        p = w / s
        try:
            if p.is_file() and p.stat().st_size < 400_000:
                out += extract(p.read_text(encoding="utf-8", errors="replace"), s)
        except OSError:
            pass
    seen, res = set(), []
    for r in out:
        k = (r["pattern"], r["glob"])
        if k not in seen:
            seen.add(k); res.append(r)
    return res


def _glob_ok(path: str, glob: str) -> bool:
    if not glob:
        return True
    g = glob.rstrip("/")
    if "*" not in g:
        return path == g or path.startswith(g + "/")
    return fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, g.rstrip("*") + "*")


def scan_diff(diff: str, rs: list[dict]) -> list[str]:
    from .testguard import TEST_PATH
    hits, cur, ln = [], "", 0
    compiled = []
    for r in rs:
        try:
            compiled.append((r, re.compile(r["pattern"]) if r["regex"] else None))
        except re.error:
            continue
    for line in diff.splitlines():
        if line.startswith("+++ "):
            p = line[4:].strip()
            cur = p[2:] if p.startswith("b/") else p
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            ln = int(m.group(1)) - 1 if m else 0
            continue
        if line.startswith("+") and cur and cur != "/dev/null":
            ln += 1
            body = line[1:]
            if cur.endswith(".md") or cur.startswith((".brain/", ".agentickit/")):
                continue
            for r, rx in compiled:
                if TEST_PATH.search(cur) and not ("test" in r["glob"].lower()):
                    continue
                if not _glob_ok(cur, r["glob"]):
                    continue
                if (rx.search(body) if rx else r["pattern"] in body):
                    hits.append(f"{cur}:{ln} uses `{r['pattern']}` ({r['source']})")
        elif not line.startswith("-"):
            ln += 1 if line.startswith(" ") else 0
    return hits


def check(workdir: Path, target, from_ref: str) -> list[str]:
    rs = rules(workdir)
    if not rs:
        return []
    r = _bounded(["git", "-C", str(target), "diff", "-U0", "--no-renames", f"HEAD...{from_ref}"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=60)
    return scan_diff(r.stdout if r.returncode == 0 else "", rs)


def gate_row(workdir: Path, target, from_ref: str) -> dict | None:
    mode = settings(workdir)
    if mode == "off" or not from_ref:
        return None
    try:
        rs = rules(workdir)
        if not rs:
            return None
        h = check(workdir, target, from_ref)
    except Exception as e:
        return {"id": "rules", "ok": True, "warn": True, "detail": f"rules not read: {e}"[:160]}
    if not h:
        return {"id": "rules", "ok": True, "detail": f"{len(rs)} project rule(s) kept"}
    return {"id": "rules", "ok": mode != "block", "warn": True, "detail": "; ".join(h[:3]) + (f" (+{len(h) - 3})" if len(h) > 3 else "")}
