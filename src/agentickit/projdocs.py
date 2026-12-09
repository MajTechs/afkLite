"""v0.72 docs → plan (core): the project's own documents become a reviewed backlog.

1. Docs come in from `afk init`, `afk bootstrap --docs …` or the dashboard (a path or an upload). Each one is either
   used where it is (already in the repo), committed (copied into docs/) or kept private (copied into
   .agentickit/docs/, never committed). `.docx` / `.pptx` get a plain-text copy beside them (stdlib only), so an agent
   can read them; PDFs are read by Claude Code itself.
2. A draft is ONE Claude Code session that may write only inside .agentickit/bootstrap/ (enforced by its tool
   permissions, then checked): plan.json, report.md and the files it proposes. BACKLOG.md is not touched.
3. You read the report and untick what's wrong. Apply then adds the tickets (existing tickets are never changed;
   ids are renumbered past yours), writes the proposed files that don't exist yet, and commits those paths.
   Each question (up to 8) becomes a NEEDS YOU card; the tickets it holds up wait on it (`deps: ask-<id>`) and
   your answer is written into them, which frees them.

State: .agentickit/docs.json (the docs list) and .agentickit/bootstrap/ (state.json, plan.json, report.md, files/).
"""
from __future__ import annotations
from .sessions import kill_tree as _kill_tree
from .fsutil import replace as _fsreplace

import hashlib
import json
import os
import re
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import sys
import threading
import time
import zipfile
from pathlib import Path

DOC_EXT = {".md", ".markdown", ".txt", ".rst", ".adoc", ".pdf", ".docx", ".pptx", ".html", ".htm", ".json", ".yaml",
           ".yml", ".csv", ".org", ".tex"}
TEXT_EXT = {".docx", ".pptx"}            # get a plain-text copy
MAX_FILE = 25 * 1024 * 1024
MAX_FILES = 60
MAX_CARDS = 8
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".agentickit", ".brain",
             ".claude", "target", "vendor"}
AUTO = ("CLAUDE.md", "docs/BRD.md", "docs/TRD.md", "docs/PRD.md", "docs/SPEC.md", "docs/spec.md")
_LOCK = threading.Lock()
_JOBS: dict = {}


# ---------------------------------------------------------------- the docs list

def _af(w) -> Path:
    return Path(w) / ".agentickit"


def _store(w) -> Path:
    return _af(w) / "docs.json"


def _load(w) -> list[dict]:
    try:
        d = json.loads(_store(w).read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _save(w, items: list[dict]) -> None:
    _af(w).mkdir(parents=True, exist_ok=True)
    tmp = _store(w).with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    _fsreplace(tmp, _store(w))


def _sha(p: Path) -> str:
    h = hashlib.sha1()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]


def _inside(w, p: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(w).resolve())
        return True
    except ValueError:
        return False


def _rel(w, p: Path) -> str:
    return Path(p).resolve().relative_to(Path(w).resolve()).as_posix()


def is_doc(p: Path) -> bool:
    return p.suffix.lower() in DOC_EXT


def expand(paths) -> tuple[list[Path], list[str]]:
    """Files and folders → the document files in them (folders recursively, build and vendor dirs skipped).
    Returns (files, problems)."""
    out, bad, seen = [], [], set()
    for raw in paths:
        s = str(raw or "").strip().strip('"').strip("'")
        if not s:
            continue
        p = Path(os.path.expandvars(os.path.expanduser(s)))
        if not p.exists():
            bad.append(f"{s}: not found")
            continue
        cands = [p] if p.is_file() else [Path(r) / f for r, ds, fs in os.walk(p) for f in fs
                                          if not any(part in SKIP_DIRS for part in Path(r).relative_to(p).parts)]
        for f in sorted(cands):
            if not is_doc(f):
                if p.is_file():
                    bad.append(f"{f.name}: not a document type ({', '.join(sorted(DOC_EXT))})")
                continue
            try:
                if f.stat().st_size > MAX_FILE:
                    bad.append(f"{f.name}: over 25 MB")
                    continue
            except OSError:
                continue
            k = str(f.resolve())
            if k not in seen:
                seen.add(k)
                out.append(f)
    if len(out) > MAX_FILES:
        bad.append(f"{len(out)} documents found — only the first {MAX_FILES} are used")
        out = out[:MAX_FILES]
    return out, bad


def _text_copy(w, src: Path, name: str) -> str:
    """Plain text of a .docx / .pptx (stdlib zip + xml) → .agentickit/docs/text/<name>.md. '' when it can't."""
    ext = src.suffix.lower()
    try:
        with zipfile.ZipFile(src) as z:
            if ext == ".docx":
                parts = ["word/document.xml"] + sorted(n for n in z.namelist() if re.match(r"word/(header|footer|footnotes)\d*\.xml$", n))
            else:
                parts = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                               key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
            chunks = []
            for i, n in enumerate(parts):
                if n not in z.namelist():
                    continue
                x = z.read(n).decode("utf-8", "replace")
                x = re.sub(r"</w:p>|</a:p>", "\n", x)
                x = re.sub(r"<w:tab/>", "\t", x)
                x = re.sub(r"<[^>]+>", "", x)
                x = re.sub(r"&lt;", "<", re.sub(r"&gt;", ">", re.sub(r"&quot;", '"', re.sub(r"&apos;", "'", x)))).replace("&amp;", "&")
                x = re.sub(r"\n{3,}", "\n\n", x).strip()
                if x:
                    chunks.append((f"## Slide {i + 1}\n\n" if ext == ".pptx" else "") + x)
    except Exception:
        return ""
    if not chunks:
        return ""
    d = _af(w) / "docs" / "text"
    d.mkdir(parents=True, exist_ok=True)
    out = d / (re.sub(r"[^\w.-]+", "_", name) + ".md")
    out.write_text(f"<!-- plain-text copy of {name}, made by AgenticKit for agents to read -->\n\n" + "\n\n".join(chunks) + "\n",
                   encoding="utf-8")
    return _rel(w, out)


def _free_name(d: Path, name: str, sha: str) -> Path:
    t = d / name
    if not t.exists():
        return t
    try:
        if _sha(t) == sha:
            return t
    except OSError:
        pass
    stem, suf = Path(name).stem, Path(name).suffix
    n = 2
    while (d / f"{stem}-{n}{suf}").exists():
        n += 1
    return d / f"{stem}-{n}{suf}"


def _entry(w, path: Path, where: str, origin: str) -> dict:
    e = {"name": path.name, "path": _rel(w, path), "where": where, "origin": origin, "size": path.stat().st_size,
         "sha": _sha(path), "kind": path.suffix.lower().lstrip("."), "added_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if path.suffix.lower() in TEXT_EXT:
        e["text"] = _text_copy(w, path, path.name)
    return e


def _put(w, e: dict) -> dict:
    with _LOCK:
        items = [x for x in _load(w) if x.get("path") != e["path"]]
        items.append(e)
        _save(w, items)
    return e


def add_file(w, src, where: str = "docs") -> dict:
    """One document. In the repo already → used in place. Else where='docs' copies it into docs/ (committed),
    where='private' into .agentickit/docs/ (never committed)."""
    w, src = Path(w), Path(src)
    if not src.is_file() or not is_doc(src):
        raise ValueError(f"{src.name}: not a document file")
    if src.stat().st_size > MAX_FILE:
        raise ValueError(f"{src.name}: over 25 MB")
    if _inside(w, src) and not _inside(_af(w), src):
        return _put(w, _entry(w, src, "repo", "in the repo"))
    if where not in ("docs", "private"):
        raise ValueError("where must be docs or private")
    d = (w / "docs") if where == "docs" else (_af(w) / "docs")
    d.mkdir(parents=True, exist_ok=True)
    t = _free_name(d, src.name, _sha(src))
    if not t.exists():
        shutil.copy2(src, t)
    return _put(w, _entry(w, t, where, str(src)))


def add_bytes(w, name: str, data: bytes, where: str = "docs") -> dict:
    """An upload from the dashboard."""
    w = Path(w)
    name = Path(str(name or "").replace("\\", "/")).name.strip()
    if not name or name.startswith(".") or not is_doc(Path(name)):
        raise ValueError(f"{name or 'file'}: not a document type ({', '.join(sorted(DOC_EXT))})")
    if len(data) > MAX_FILE:
        raise ValueError(f"{name}: over 25 MB")
    if where not in ("docs", "private"):
        raise ValueError("where must be docs or private")
    d = (w / "docs") if where == "docs" else (_af(w) / "docs")
    d.mkdir(parents=True, exist_ok=True)
    t = _free_name(d, name, hashlib.sha1(data).hexdigest()[:16])
    if not t.exists():
        t.write_bytes(data)
    return _put(w, _entry(w, t, where, "upload"))


def move(w, path: str, where: str) -> dict:
    """Switch a copied document between docs/ (committed) and .agentickit/docs/ (private)."""
    if where not in ("docs", "private"):
        raise ValueError("where must be docs or private")
    w = Path(w)
    with _LOCK:
        items = _load(w)
    e = next((x for x in items if x.get("path") == path), None)
    if not e:
        raise ValueError("not on the list")
    if e.get("where") == "repo":
        raise ValueError("it is in the repo already — used where it is")
    if e.get("where") == where:
        return e
    src = w / e["path"]
    d = (w / "docs") if where == "docs" else (_af(w) / "docs")
    d.mkdir(parents=True, exist_ok=True)
    t = _free_name(d, src.name, e.get("sha") or "")
    shutil.move(str(src), str(t))
    if e.get("text"):
        try:
            (w / e["text"]).unlink()
        except OSError:
            pass
    ne = _entry(w, t, where, e.get("origin") or "")
    with _LOCK:
        items = [x for x in _load(w) if x.get("path") != path] + [ne]
        _save(w, items)
    return ne


def remove(w, path: str) -> bool:
    """Drop a document from the list (a private copy is deleted; files in the repo stay)."""
    with _LOCK:
        items = _load(w)
        keep = [x for x in items if x.get("path") != path]
        gone = [x for x in items if x.get("path") == path]
        _save(w, keep)
    for x in gone:
        if x.get("where") == "private":
            for p in (x.get("path"), x.get("text")):
                if p:
                    try:
                        (Path(w) / p).unlink()
                    except OSError:
                        pass
    return bool(gone)


def found(w) -> list[dict]:
    """Docs at the usual places that aren't on the list yet (shown as suggestions)."""
    have = {x.get("path") for x in _load(w)}
    out = []
    for a in AUTO:
        p = Path(w) / a
        if p.is_file() and a not in have:
            out.append({"name": p.name, "path": a, "where": "repo", "origin": "found in the repo", "size": p.stat().st_size,
                        "kind": p.suffix.lower().lstrip("."), "suggested": True})
    return out


def listing(w) -> dict:
    items = [x for x in _load(w) if (Path(w) / str(x.get("path") or "")).is_file()]
    return {"docs": items, "found": found(w), "types": sorted(DOC_EXT), "max_mb": MAX_FILE // (1024 * 1024)}


def inputs(w) -> list[dict]:
    """What a draft reads: the list, plus the usual-place docs when the list is empty."""
    items = listing(w)["docs"]
    return items or found(w)


# ---------------------------------------------------------------- drafts

def _bs(w) -> Path:
    return _af(w) / "bootstrap"


def _st_path(w) -> Path:
    return _bs(w) / "state.json"


def _read_state(w) -> dict:
    for i in range(20):                       # Windows: the file can be mid-replace for a moment
        try:
            return json.loads(_st_path(w).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"state": "idle"}
        except (PermissionError, ValueError):
            time.sleep(0.05)
        except Exception:
            break
    return {"state": "idle"}


def state(w) -> dict:
    st = _read_state(w)
    j = _JOBS.get(str(Path(w).resolve()))
    if st.get("state") == "drafting" and not (j and j.get("thread") and j["thread"].is_alive()):
        if time.time() - float(st.get("beat") or st.get("started_at") or 0) > 900:   # another process (afk bootstrap) beats while it works
            st.update(state="failed", error="the draft stopped without finishing (its process ended)")
    if st.get("state") == "ready":
        st["plan"] = plan(w)
        try:
            st["report"] = (_bs(w) / "report.md").read_text(encoding="utf-8")
        except OSError:
            st["report"] = ""
    st["docs"] = len(inputs(w))
    st["backlog_tickets"] = _backlog_count(w)
    return st


_ST_LOCK = threading.Lock()


def _write_state(w, **kw) -> dict:
    """Read-modify-write state.json under a lock. On Windows a replace fails while another thread or the dashboard's
    poll has the file open (WinError 5 / 32): retried for up to ~2 s (v0.72.8 — it killed drafts on Windows)."""
    _bs(w).mkdir(parents=True, exist_ok=True)
    with _ST_LOCK:
        try:
            st = json.loads(_st_path(w).read_text(encoding="utf-8"))
        except Exception:
            st = {}
        st.update(kw)
        tmp = _st_path(w).with_name(f"state.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False), encoding="utf-8")
        for i in range(40):
            try:
                _fsreplace(tmp, _st_path(w))
                break
            except PermissionError:
                if i == 39:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    raise
                time.sleep(0.05)
    return st


def _backlog_count(w) -> int:
    try:
        from .backlog import load_backlog
        p = Path(w) / "BACKLOG.md"
        return len(load_backlog(p).tickets) if p.exists() else 0
    except Exception:
        return 0


def _mode(w) -> str:
    return "append" if _backlog_count(w) else "fresh"


def settings(w) -> dict:
    try:
        from .config_file import load_config
        c = (load_config(Path(w)) or {}).get("setup") or {}
    except Exception:
        c = {}
    return {"model": str(c.get("model") or ""), "max_minutes": max(3, min(int(c.get("max_minutes") or 25), 120))}


def prompt(w, feedback: str = "") -> str:
    from .paths import templates_dir
    tpl = (templates_dir() / "BOOTSTRAP.md").read_text(encoding="utf-8")
    lines = []
    for x in inputs(w):
        s = f"- `{x['path']}` ({x.get('kind') or 'file'}, {x.get('where')})"
        if x.get("text"):
            s += f" — read its text copy `{x['text']}`"
        lines.append(s)
    mode = ("\nThe repo has no tickets yet: plan the whole backlog.\n" if _mode(w) == "fresh" else
            f"\nBACKLOG.md already has {_backlog_count(w)} tickets. Read it. Plan only work that is missing from it "
            "(compare the docs with its tickets AND the code). Use ids E1, E2… in plan.json anyway — the kit renumbers "
            "them past the existing ones.\n")
    fb = ""
    if feedback.strip():
        prev = ""
        try:
            prev = (_bs(w) / "plan.json").read_text(encoding="utf-8")[:60000]
        except OSError:
            pass
        fb = ("\n## The human's note on your last draft (revise the plan accordingly)\n\n" + feedback.strip()[:4000] + "\n"
              + (f"\nYour last plan.json, for reference:\n\n```json\n{prev}\n```\n" if prev else ""))
    tpl = tpl.replace("{{ROOT}}", str(Path(w).resolve()))
    return tpl.replace("{{DOCS}}", "\n".join(lines) or "- (none listed — use CLAUDE.md and the code)").replace(
        "{{MODE}}", mode).replace("{{FEEDBACK}}", fb)


def _snapshot(w) -> dict:
    """Files outside .agentickit/ with their mtimes (to check the draft wrote nowhere else)."""
    snap = {}
    root = Path(w)
    for r, ds, fs in os.walk(root):
        ds[:] = [d for d in ds if d not in {".git", "node_modules", ".agentickit", ".venv", "venv", "__pycache__"}]
        for f in fs:
            p = Path(r) / f
            try:
                snap[p.relative_to(root).as_posix()] = p.stat().st_mtime_ns
            except OSError:
                pass
        if len(snap) > 50000:
            break
    return snap


def _claude_cmd(w, text: str) -> list[str]:
    """The session runs IN .agentickit/bootstrap/ with edits auto-accepted there only (acceptEdits covers the working
    folder; an edit anywhere else needs a permission nobody gives in a headless session). It may read the repo. No shell,
    no web. (v0.72.0 used Edit(path/**) rules instead; they didn't match on Windows and blocked every write.)"""
    from .claudebin import claude_exe
    exe = claude_exe()                       # the real claude.exe on Windows, not the npm .cmd shim
    # the prompt goes in on stdin: on Windows `claude` is a .cmd shim, and cmd.exe cuts a multi-line argument at its first
    # newline (the rest of the prompt AND every flag after it were lost)
    # --strict-mcp-config with no config: none of your MCP servers (a file-writing one would walk around the folder rule)
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits", "--strict-mcp-config",
           "--allowedTools", "Read", "Glob", "Grep", "LS",
           "--disallowedTools", "Bash", "PowerShell", "WebFetch", "WebSearch", "Task", "NotebookEdit"]
    m = settings(w)["model"]
    if m:
        cmd += ["--model", m]
    return cmd


def _fake_draft(w, on_line) -> dict:
    """AGENTICKIT_FAKE_RUNNER: a canned plan from the docs' names (tests, demos)."""
    names = [x["name"] for x in inputs(w)] or ["CLAUDE.md"]
    for n in names:
        on_line(f"read {n}")
        time.sleep(float(os.environ.get("AGENTICKIT_FAKE_PACE") or 0) / 10)
    d = _bs(w)
    p = {"project": "A demo shop (fake draft)", "stack": "", "test_command": "pytest -q", "built": [],
         "assumptions": ["phase 1 = P0"], "conflicts": [],
         "questions": [{"id": "Q1", "text": "Refunds: 7 or 14 days?", "options": ["7 days", "14 days"], "tickets": ["E1-T2"],
                        "source": names[0]}],
         "epics": [{"id": "E1", "name": "Checkout", "source": names[0]}, {"id": "E2", "name": "Accounts", "source": names[-1]}],
         "tickets": [
             {"id": "E1-T1", "epic": "E1", "title": "Cart with quantities", "pri": "P0", "status": "todo", "deps": [],
              "tier": "standard", "kind": "feature", "criteria": ["quantities update the total"], "source": names[0] + " §1"},
             {"id": "E1-T2", "epic": "E1", "title": "Refunds", "pri": "P1", "status": "todo", "deps": ["E1-T1"],
              "tier": "standard", "kind": "feature", "criteria": ["a refund within the window"], "source": names[0] + " §2"},
             {"id": "E2-T1", "epic": "E2", "title": "Sign-in with email", "pri": "P0", "status": "todo", "deps": [],
              "tier": "standard", "kind": "feature", "criteria": ["magic link"], "source": names[-1] + " §1"}],
         "files": [{"path": ".brain/CONVENTIONS.md", "why": "conventions"}]}
    (d / "plan.json").write_text(json.dumps(p, indent=2), encoding="utf-8")
    (d / "report.md").write_text("# Plan from your docs\n\nA demo shop (fake draft).\n", encoding="utf-8")
    (d / "files" / ".brain").mkdir(parents=True, exist_ok=True)
    (d / "files" / ".brain" / "CONVENTIONS.md").write_text("# Conventions\n\n- tests: pytest -q\n", encoding="utf-8")
    return {"cost": 0.0}


def draft(w, feedback: str = "", on_line=None, runner=None) -> dict:
    """Run the draft session (blocking). on_line(text) gets progress lines. Returns the final state."""
    w = Path(w)
    say = on_line or (lambda s: None)
    d = _bs(w)
    for f in ("plan.json", "report.md"):
        if feedback.strip() and f == "plan.json":
            continue                                   # a revision sees its last plan (in the prompt), then rewrites it
        try:
            (d / f).unlink()
        except OSError:
            pass
    shutil.rmtree(d / "files", ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    _write_state(w, state="drafting", started_at=t0, beat=t0, progress=[], cost=0.0, error="", feedback=feedback[:4000],
                 docs_used=[x["path"] for x in inputs(w)], mode=_mode(w))
    prog: list[str] = []

    def line(s):
        prog.append(s[:200])
        try:
            _write_state(w, progress=prog[-40:], beat=time.time())
        except OSError:
            pass                                   # a progress line is never worth failing the draft over
        say(s)

    before = _snapshot(w)
    cost, err = 0.0, ""
    try:
        if runner is not None:
            cost = float((runner(w, line) or {}).get("cost") or 0)
        elif os.environ.get("AGENTICKIT_FAKE_RUNNER"):
            cost = float(_fake_draft(w, line).get("cost") or 0)
        else:
            from .cliagents import claude_free as _cf
            _free = _cf(w)
            if _free:   # v0.79.4 no Claude here: the project's agent tool drafts it (same folder rule, same check after)
                cost = _run_tool(w, _free, prompt(w, feedback), line)
            else:
                if not shutil.which("claude"):
                    raise RuntimeError("the `claude` CLI isn't installed — the draft needs Claude Code, or an agent tool "
                                       "(Settings → Providers → Without Claude)")
                cost = _run_claude(w, prompt(w, feedback), line)
    except Exception as ex:
        err = str(ex)[:400]
    changed = sorted(k for k, v in _snapshot(w).items() if before.get(k) != v)
    pl = plan(w)
    if not err and not pl:
        err = "the session ended without writing .agentickit/bootstrap/plan.json"
    if not err:
        bad = validate(pl)
        if bad:
            err = "plan.json is not usable: " + "; ".join(bad[:4])
    st = _write_state(w, state="failed" if err else "ready", error=err, cost=round(cost, 4), finished_at=time.time(),
                      outside_changes=changed[:50], tickets=len(pl.get("tickets") or []) if pl else 0,
                      questions=len(pl.get("questions") or []) if pl else 0)
    return st


def _run_tool(w, free: dict, text: str, line) -> float:
    """v0.79.4 the draft on another agent tool, in .agentickit/bootstrap/ (writes outside it are caught after, as for Claude)."""
    from . import cliagents as _cla
    verb = {"Read": "read", "Write": "wrote", "Edit": "edited", "Glob": "looked for", "Grep": "searched", "LS": "listed", "Bash": "ran"}

    def ev(e):
        if e.get("type") == "assistant":
            for b in (e.get("message") or {}).get("content") or []:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    inp = b.get("input") or {}
                    tgt = str(inp.get("file_path") or inp.get("path") or inp.get("pattern") or inp.get("command") or "")
                    line(f"{verb.get(b.get('name'), str(b.get('name', '')).lower())} {tgt.replace(str(w), '').lstrip(chr(92) + '/')}"[:200].strip())
    _twhy = _cla.stage_refusal(w, "", "the planner", free["tool"])   # v0.80.1 sovereign project / tagged data / allow-list hold
    if _twhy:
        raise RuntimeError(_twhy)
    _bs(w).mkdir(parents=True, exist_ok=True)
    line(f"drafting on {_cla.PROFILES[free['tool']]['label']}")
    r = _cla.run_once(w, free["tool"], free.get("model") or "", text, _bs(w),
                      timeout_s=settings(w)["max_minutes"] * 60, on_event=ev)
    if r["error"]:
        raise RuntimeError(r["error"])
    return 0.0


def _run_claude(w, text: str, line) -> float:
    s = settings(w)
    from .config_file import side_env as _sev
    env = _sev(w)   # v0.80.68 the project's endpoint and quiet env
    for k in ("AGENTICKIT_TASK_ID", "AGENTICKIT_TICKET", "AGENTICKIT_ROLE"):
        env.pop(k, None)                      # not a run: the project's hooks stay no-ops
    env["AGENTICKIT_URL"] = "http://127.0.0.1:9"   # and reach no daemon (another project's may be on 7777)
    _bs(w).mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen(_claude_cmd(w, text), cwd=str(_bs(w)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", env=env, bufsize=1,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _JOBS.setdefault(str(Path(w).resolve()), {})["proc"] = p
    try:
        p.stdin.write(text)
        p.stdin.close()
    except OSError:
        pass
    deadline = time.time() + s["max_minutes"] * 60
    cost = 0.0
    for raw in p.stdout:
        if time.time() > deadline:
            _kill_tree(p)
            raise RuntimeError(f"stopped after {s['max_minutes']} minutes (setup.max_minutes)")
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            for b in (ev.get("message") or {}).get("content") or []:
                if b.get("type") == "tool_use":
                    inp = b.get("input") or {}
                    tgt = inp.get("file_path") or inp.get("path") or inp.get("pattern") or ""
                    if tgt:
                        tgt = str(tgt).replace(str(w), "").lstrip("\\/")
                    verb = {"Read": "read", "Write": "wrote", "Edit": "edited", "Glob": "looked for", "Grep": "searched",
                            "LS": "listed"}.get(b.get("name"), b.get("name", "").lower())
                    line(f"{verb} {tgt}".strip())
        elif ev.get("type") == "result":
            cost = float(ev.get("total_cost_usd") or ev.get("cost_usd") or 0)
            if ev.get("is_error") or ev.get("subtype") not in (None, "success"):
                raise RuntimeError(str(ev.get("result") or ev.get("subtype") or "the session failed")[:300])
    p.wait()
    if p.returncode not in (0, None) and not plan(w):
        raise RuntimeError(f"claude exited with {p.returncode}")
    return cost


def start_draft(w, feedback: str = "") -> dict:
    """Background draft (dashboard). Refuses while one runs."""
    k = str(Path(w).resolve())
    j = _JOBS.get(k) or {}
    if j.get("thread") and j["thread"].is_alive():
        raise RuntimeError("a draft is already running")
    if not inputs(w):
        raise ValueError("add a document first")
    fake = (lambda ww, line: _fake_draft(ww, line)) if os.environ.get("AGENTICKIT_FAKE_RUNNER") else None   # decided now, not later
    t = threading.Thread(target=draft, args=(Path(w), feedback), kwargs={"runner": fake}, daemon=True, name="afk-setup-draft")
    _JOBS[k] = {"thread": t}
    _write_state(w, state="drafting", started_at=time.time(), beat=time.time(), progress=["starting…"], error="")
    t.start()
    return {"ok": True}


def stop(w) -> bool:
    j = _JOBS.get(str(Path(w).resolve())) or {}
    p = j.get("proc")
    if p and p.poll() is None:
        _kill_tree(p)
        _write_state(w, state="failed", error="stopped by you")
        return True
    return False


def plan(w) -> dict:
    try:
        d = json.loads((_bs(w) / "plan.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


_TID = re.compile(r"^E\d+-T\d+$")


def validate(p: dict) -> list[str]:
    bad = []
    eps = {e.get("id") for e in p.get("epics") or [] if isinstance(e, dict)}
    ids = set()
    for t in p.get("tickets") or []:
        if not isinstance(t, dict):
            bad.append("a ticket is not an object")
            continue
        tid = str(t.get("id") or "")
        if not _TID.match(tid):
            bad.append(f"ticket id {tid!r} is not E<n>-T<m>")
        if tid in ids:
            bad.append(f"{tid} twice")
        ids.add(tid)
        if not str(t.get("title") or "").strip():
            bad.append(f"{tid} has no title")
        if t.get("epic") not in eps:
            bad.append(f"{tid}: epic {t.get('epic')!r} is not in epics")
    if not ids:
        bad.append("no tickets")
    return bad


def discard(w) -> None:
    shutil.rmtree(_bs(w), ignore_errors=True)


# ---------------------------------------------------------------- apply

def _clean(s, n=200) -> str:
    return re.sub(r"\s+", " ", str(s or "")).replace("|", "/").strip()[:n]


def _renumber(p: dict, existing_epics: set[int]) -> dict:
    """Plan epic numbers past the ones BACKLOG.md uses: {old id: new id} for epics and tickets."""
    nxt = (max(existing_epics) + 1) if existing_epics else 1
    em = {}
    for e in p.get("epics") or []:
        if existing_epics:
            em[e["id"]] = f"E{nxt}"
            nxt += 1
        else:
            em[e["id"]] = e["id"]
    tm = {}
    for t in p.get("tickets") or []:
        ep, num = t["id"].split("-T", 1)
        tm[t["id"]] = f"{em.get(ep, ep)}-T{num}"
    return {"epics": em, "tickets": tm}


def apply(w, exclude=(), commit: bool = True, by: str = "", queue: bool = False) -> dict:
    """Add the reviewed plan: tickets (minus `exclude`), proposed files that don't exist yet, question cards.
    queue=True (v0.73): also put the new todo tickets in auto-continue's main lane, in plan order (only if you ask)."""
    from .backlog import load_backlog
    w = Path(w)
    st = state(w)
    if st.get("state") != "ready":
        raise RuntimeError("no plan ready to add")
    p = plan(w)
    bad = validate(p)
    if bad:
        raise ValueError("; ".join(bad[:4]))
    skip = set(exclude or ())
    bl_path = w / "BACKLOG.md"
    existing = load_backlog(bl_path).tickets if bl_path.exists() else []
    ex_ids = {t.id for t in existing}
    ex_epics = {int(m.group(1)) for t in existing for m in [re.match(r"^E(\d+)-", t.id)] if m}
    if bl_path.exists():
        for ln in bl_path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^##\s+E(\d+)\b", ln)
            if m:
                ex_epics.add(int(m.group(1)))
    mp = _renumber(p, ex_epics)
    key = hashlib.sha1(json.dumps(p, sort_keys=True).encode()).hexdigest()[:4]
    qs = [q for q in (p.get("questions") or []) if isinstance(q, dict) and str(q.get("text") or "").strip()]
    carded = qs[:MAX_CARDS]
    hold: dict[str, list[str]] = {}          # new ticket id → dep tokens of the questions it waits on
    by_epic: dict[str, list[str]] = {}
    for t in p["tickets"]:
        by_epic.setdefault(t.get("epic"), []).append(t["id"])
    for q in qs:   # a question may name a whole epic: it holds up every ticket in it
        q["tickets"] = list(dict.fromkeys(x for r in (q.get("tickets") or []) for x in (by_epic.get(r) or [r])))
    for q in carded:
        tok = f"ask-{key}-{str(q.get('id') or 'q').lower()}"
        q["_token"] = tok
        for tid in q.get("tickets") or []:
            if tid in mp["tickets"] and tid not in skip:
                hold.setdefault(mp["tickets"][tid], []).append(tok)
    open_q = {}
    for q in qs[MAX_CARDS:]:
        for tid in q.get("tickets") or []:
            open_q.setdefault(tid, []).append(_clean(q.get("text"), 240))
    kept = [t for t in p["tickets"] if t["id"] not in skip]
    kept_ids = {mp["tickets"][t["id"]] for t in kept}
    used = st.get("docs_used") or []
    pub = [u for u in used if not u.startswith(".agentickit/")]
    npriv = len(used) - len(pub)                       # private docs are counted, never named, in a committed file
    out = ["", f"<!-- added by AgenticKit from your docs ({', '.join(pub) or 'CLAUDE.md'}"
               f"{f' + {npriv} private' if npriv else ''}) on {time.strftime('%Y-%m-%d')}{' by ' + by if by else ''} -->"]
    n_todo = n_done = 0
    lanes_by_id: dict[str, str] = {}
    for e in p.get("epics") or []:
        ts = [t for t in kept if t.get("epic") == e["id"]]
        if not ts:
            continue
        out += ["", f"## {mp['epics'][e['id']]} — {_clean(e.get('name'), 80)}"]
        for t in ts:
            nid = mp["tickets"][t["id"]]
            if nid in ex_ids:
                continue
            status = "done" if str(t.get("status")).lower() == "done" else "todo"
            n_done += status == "done"
            n_todo += status == "todo"
            pri = t.get("pri") if re.match(r"^P[0-3]$", str(t.get("pri") or "")) else "P1"
            deps = [mp["tickets"][d] for d in t.get("deps") or [] if d in mp["tickets"] and mp["tickets"][d] in kept_ids]
            deps += [d for d in t.get("deps") or [] if d in ex_ids and d not in deps]
            deps += hold.get(nid, []) if status == "todo" else []
            from .backlog import split_title   # v0.73.7: short title; a long one's rest goes to its detail lines
            _title, _more = split_title(_clean(t.get('title'), 400))
            out.append(f"- {nid} | {status} | {pri} | {_title} | deps: {', '.join(deps) or '-'}")
            out += [f"  {_clean(x, 400)}" for x in _more]
            if t.get("module"):
                out.append(f"  module: {_clean(t['module'], 40).lower()}")
            out.append(f"  tier: {t.get('tier') if t.get('tier') in ('light', 'standard', 'full') else 'standard'}")
            if t.get("kind"):
                out.append(f"  kind: {_clean(t['kind'], 20).lower()}")
            if status == "todo":   # v0.73.1: its auto-continue lane, decided now (light / docs / chore with no open deps → small)
                from .backlog import decide_lane
                done_ids = {mp["tickets"][x["id"]] for x in kept if str(x.get("status")).lower() == "done"}
                done_ids |= {x.id for x in existing if x.status == "done"}
                lane = decide_lane(str(t.get("tier") or ""), str(t.get("kind") or ""), [d for d in deps if d not in done_ids])
                lanes_by_id[nid] = lane
                out.append(f"  lane: {lane}")
            if t.get("source"):
                out.append(f"  source: {_clean(t['source'], 160)}")
            for c in (t.get("criteria") or [])[:6]:
                out.append(f"  - {_clean(c, 240)}")
            for qq in open_q.get(t["id"], []):
                out.append(f"  - open question: {qq}")
    if not (n_todo or n_done):
        raise ValueError("nothing left to add (every ticket unticked)")
    from .backlog import _file_lock   # v0.77.6 the same lock every BACKLOG.md writer takes
    with _file_lock(bl_path):
        text = bl_path.read_text(encoding="utf-8") if bl_path.exists() else f"# Backlog — {w.name}\n"
        bl_path.write_text(text.rstrip("\n") + "\n" + "\n".join(out) + "\n", encoding="utf-8")
    load_backlog(bl_path)                                 # parses (raises on a broken file)
    # proposed files — only ones that don't exist; CLAUDE.md gets the kit section appended once
    wrote, skipped = [], []
    fdir = _bs(w) / "files"
    allowed = (".brain/", ".agentickit/modules.yaml")
    for f in sorted(fdir.rglob("*")) if fdir.exists() else []:
        if not f.is_file():
            continue
        rel = f.relative_to(fdir).as_posix()
        if not rel.startswith(allowed) or ".." in rel:
            skipped.append(f"{rel} (not a setup file)")
            continue
        tgt = w / rel
        if tgt.exists():
            skipped.append(f"{rel} (exists — kept yours)")
            continue
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, tgt)
        wrote.append(rel)
    cm = w / "CLAUDE.md"
    sect = ("\n## AgenticKit\n\n- Tickets live in BACKLOG.md: `- <ID> | <status> | <P0-P2> | <title> | deps: <ids or ->`. The title is one line of "
            "80 characters or less; put the spec (why, rules with real values, 2-5 checkable acceptance lines, how to check) in "
            "2-space-indented lines under it — the `ticket-writing` skill has the full guide.\n"
            "- Read `.brain/CONVENTIONS.md` before coding.\n"
            "- Flow per ticket: architect → coder → qa → reviewer → merge (merges are gated).\n")
    docs_c = [x["path"] for x in listing(w)["docs"] if x.get("where") in ("docs", "repo")]
    if docs_c:
        sect += "- Project docs: " + ", ".join(f"`{d}`" for d in docs_c[:20]) + ".\n"
    cur = cm.read_text(encoding="utf-8") if cm.exists() else ""
    if "## AgenticKit" not in cur:
        cm.write_text((cur.rstrip("\n") + "\n" if cur else f"# {w.name}\n") + sect, encoding="utf-8")
        wrote.append("CLAUDE.md (AgenticKit section)")
    if p.get("test_command") and not _has_checks(w):
        _write_state(w, suggested_test=str(p["test_command"])[:200])
    # questions → cards (the daemon raises them; see pending_cards)
    cards = [{"id": f"setup-{key}-{str(q.get('id') or 'q').lower()}", "token": q["_token"], "question": _clean(q.get("text"), 400),
              "options": [_clean(o, 60) for o in (q.get("options") or [])[:4] if str(o).strip()],
              "source": _clean(q.get("source"), 120),
              "tickets": [mp["tickets"][t] for t in q.get("tickets") or [] if t in mp["tickets"] and mp["tickets"][t] in kept_ids],
              "raised": False} for q in carded]
    _save_cards(w, _load_cards(w) + cards)
    committed = _commit(w, wrote) if commit else ""
    res = {"added": n_todo + n_done, "todo": n_todo, "done": n_done, "excluded": len(skip & {t["id"] for t in p["tickets"]}),
           "files": wrote, "skipped": skipped, "questions": len(cards), "open_questions": max(0, len(qs) - len(carded)),
           "commit": committed, "ids": sorted(kept_ids)}
    from .config_file import auto_continue_settings
    if queue or auto_continue_settings(w).get("queue_new"):
        res["queued"] = _queue(w, lanes_by_id)
    _write_state(w, state="applied", applied_at=time.time(), applied=res)
    return res


def _queue(w, lanes_by_id: dict) -> list[str]:
    """Put new tickets in their auto-continue lanes, in plan order (skipping ones already in a lane)."""
    from .backlog import queue_ticket
    return [tid for tid, lane in lanes_by_id.items() if queue_ticket(w, tid, lane)]


def _has_checks(w) -> bool:
    try:
        from .config_file import load_config
        return bool(((load_config(Path(w)) or {}).get("checks") or {}).get("pre_merge"))
    except Exception:
        return False


def _commit(w, wrote: list[str]) -> str:
    """Commit BACKLOG.md, the written setup files and committed docs (a dirty checkout blocks kit merges)."""
    if not (Path(w) / ".git").exists():
        return ""
    paths = ["BACKLOG.md"] + [x.split(" ")[0] for x in wrote]
    paths += [x["path"] for x in listing(w)["docs"] if x.get("where") == "docs"]
    g = lambda *a: _bounded(["git", "-C", str(w), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)  # noqa: E731
    have = [p for p in dict.fromkeys(paths) if (Path(w) / p).exists()]
    if not have:
        return ""
    g("add", "--", *have)
    if not g("diff", "--cached", "--quiet").returncode:
        return ""
    r = g("commit", "-q", "-m", "setup: plan from the project docs (AgenticKit)", "--", *have)
    if r.returncode:
        return ""
    return g("rev-parse", "--short", "HEAD").stdout.strip()


# ---------------------------------------------------------------- question cards

def _cards_path(w) -> Path:
    return _af(w) / "setup-questions.json"


def _load_cards(w) -> list[dict]:
    try:
        d = json.loads(_cards_path(w).read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _save_cards(w, cards: list[dict]) -> None:
    _af(w).mkdir(parents=True, exist_ok=True)
    _cards_path(w).write_text(json.dumps(cards, indent=2, ensure_ascii=False), encoding="utf-8")


def pending_cards(w) -> list[dict]:
    """Cards not raised yet; the caller raises them, then calls mark_raised."""
    return [c for c in _load_cards(w) if not c.get("raised") and not c.get("answered")]


def mark_raised(w, cid: str) -> None:
    cs = _load_cards(w)
    for c in cs:
        if c["id"] == cid:
            c["raised"] = True
    _save_cards(w, cs)


def card_text(c: dict) -> str:
    t = ", ".join(c.get("tickets") or [])
    return f"Setup question from your docs{' (' + c['source'] + ')' if c.get('source') else ''}: {c['question']}" + (
        f" — {t} wait{'s' if len(c.get('tickets') or []) == 1 else ''} on your answer" if t else "")


def answer(w, cid: str, ans: str, me: str = "") -> dict | None:
    """A setup card answered: the answer goes into each ticket it held up, and the wait is removed."""
    if not cid.startswith("setup-"):
        return None
    cs = _load_cards(w)
    c = next((x for x in cs if x["id"] == cid), None)
    if not c or c.get("answered"):
        return None
    ans = _clean(ans, 400)
    bl = Path(w) / "BACKLOG.md"
    freed = []
    if bl.exists() and ans:
        lines = bl.read_text(encoding="utf-8").splitlines()
        out = []
        i = 0
        while i < len(lines):
            ln = lines[i]
            m = re.match(r"^(- (\S+) \|.*\| deps: )(.*)$", ln)
            if m and c["token"] in [d.strip() for d in m.group(3).split(",")]:
                deps = [d.strip() for d in m.group(3).split(",") if d.strip() and d.strip() not in (c["token"], "-")]
                out.append(m.group(1) + (", ".join(deps) or "-"))
                out.append(f"  - decided{' by ' + me if me else ''}: {c['question'][:200]} → {ans}")
                freed.append(m.group(2))
                i += 1
                continue
            out.append(ln)
            i += 1
        bl.write_text("\n".join(out) + "\n", encoding="utf-8")
        if freed and (Path(w) / ".git").exists():
            _bounded(["git", "-C", str(w), "commit", "-q", "-m", f"setup: answer to {cid} ({', '.join(freed)})", "--", "BACKLOG.md"],
                     capture_output=True, timeout=120)
    c["answered"] = True
    c["answer"] = ans
    _save_cards(w, cs)
    return {"setup_freed": freed}
