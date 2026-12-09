"""v0.24 `done_when`: the done-gate runs each acceptance item's own check before it trusts `passes: true`.

A slice task item carries `check` (written by the planner or the architect). The gate turns it into
one of:

  path_exists: <path>                         file or directory must exist in the worktree
  file_contains: <path> :: <regex>            file must match the regex
  <command>                                   run in the worktree; exit 0 = pass

Agent-written commands do not run blindly. A command runs only when it starts with one of the
project's own commands — the detected build / test / gate / package commands, the configured
pre-merge checks and smoke command, and `done_when.allow` from config. Anything else is reported as
"left to the reviewer" (never a block). Each command has a timeout; the gate spends at most
`done_when.budget_s` in total and runs each distinct command once.

Idea from Bernstein's janitor completion signals (Apache-2.0) — re-implemented, and run in the
WORKTREE before the merge (Bernstein's fast path merged first and verified in the main checkout).
"""
from __future__ import annotations

import re
import shlex
import subprocess
import time
from pathlib import Path

DEFAULTS = {"enabled": True, "budget_s": 240, "timeout_s": 180, "max_commands": 6, "allow": []}


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = load_config(workdir).get("done_when") or {}
    except Exception:
        c = {}
    return {**DEFAULTS, **{k: v for k, v in c.items() if k in DEFAULTS}}


def allowed_prefixes(workdir: Path, cfg: dict | None = None) -> list[str]:
    cfg = cfg or settings(workdir)
    out: list[str] = []
    try:
        from .skills import detect_stack
        st = detect_stack(workdir)
        out += [st[k] for k in ("build", "test", "gate", "package") if st.get(k)]
    except Exception:
        pass
    try:
        from .config_file import load_config
        ck = load_config(workdir).get("checks") or {}
        out += [str(c.get("cmd")) for c in (ck.get("pre_merge") or []) if isinstance(c, dict) and c.get("cmd")]
        sm = ck.get("smoke") or {}
        if isinstance(sm, dict) and sm.get("cmd"):
            out.append(str(sm["cmd"]))
    except Exception:
        pass
    out += [str(a) for a in (cfg.get("allow") or []) if str(a).strip()]
    # keep the program + first word of each (`python -m pytest -q` also allows `python -m pytest tests/x`)
    pref = set()
    for c in out:
        toks = c.strip().split()
        if not toks:
            continue
        pref.add(" ".join(toks[: 3 if toks[0] in ("python", "python3", "py", "uv", "npx", "pnpm", "yarn", "npm", "bun") else 2]))
    return sorted(pref, key=len, reverse=True)


_DANGER = re.compile(r"[;&|`$<>]|\brm\b|\bcurl\b|\bwget\b|\bgit\s+(push|reset|checkout|clean)\b")


def classify(check: str, prefixes: list[str]) -> tuple[str, str]:
    """('path'|'contains'|'cmd'|'manual', normalized)."""
    c = (check or "").strip().strip("`").strip()
    if not c:
        return "manual", ""
    m = re.match(r"^path_exists\s*:\s*(.+)$", c, re.I)
    if m:
        return "path", m.group(1).strip()
    m = re.match(r"^file_contains\s*:\s*(.+?)\s*::\s*(.+)$", c, re.I)
    if m:
        return "contains", f"{m.group(1).strip()}::{m.group(2).strip()}"
    if _DANGER.search(c):
        return "manual", c
    for p in prefixes:
        if c == p or c.startswith(p + " "):
            return "cmd", c
    return "manual", c


def _inside(worktree: Path, rel: str) -> Path | None:
    p = (worktree / rel).resolve()
    try:
        p.relative_to(worktree.resolve())
    except ValueError:
        return None
    return p


def verify(worktree: Path, items: list[dict], workdir: Path, cfg: dict | None = None, runner=None) -> dict:
    """Check every item that claims `passes: true`. Returns {ok, results:[{id, kind, ok, detail}], failed}."""
    cfg = cfg or settings(workdir)
    worktree = Path(worktree)
    prefixes = allowed_prefixes(workdir, cfg)
    deadline = time.time() + float(cfg["budget_s"])
    ran: dict[str, tuple[bool, str]] = {}
    results, failed = [], []
    run = runner or _run
    for it in items or []:
        if not it.get("passes"):
            continue
        kind, norm = classify(str(it.get("check") or ""), prefixes)
        iid = str(it.get("id") or "?")
        if kind == "path":
            p = _inside(worktree, norm)
            ok = bool(p and p.exists())
            r = {"id": iid, "kind": kind, "ok": ok, "detail": f"{norm} {'exists' if ok else 'is missing'}"}
        elif kind == "contains":
            rel, rx = norm.split("::", 1)
            p = _inside(worktree, rel)
            try:
                ok = bool(p and p.exists() and re.search(rx, p.read_text(encoding="utf-8", errors="replace"), re.M))
            except re.error:
                ok = None
            r = {"id": iid, "kind": kind, "ok": ok,
                 "detail": f"{rel} {'matches' if ok else 'does not match'} /{rx}/" if ok is not None else f"bad regex /{rx}/"}
        elif kind == "cmd":
            if norm in ran:
                ok, tail = ran[norm]
            elif len(ran) >= int(cfg["max_commands"]) or time.time() >= deadline:
                r = {"id": iid, "kind": kind, "ok": None, "detail": f"not run (gate budget used): {norm}"}
                results.append(r)
                continue
            else:
                ok, tail = run(norm, worktree, min(float(cfg["timeout_s"]), max(5.0, deadline - time.time())))
                ran[norm] = (ok, tail)
            r = {"id": iid, "kind": kind, "ok": ok, "detail": f"`{norm}` → {'pass' if ok else 'FAILED'}" + ("" if ok else f"\n{tail}")}
        else:
            r = {"id": iid, "kind": "manual", "ok": None,
                 "detail": f"left to the reviewer: {norm or '(no check)'}" + ("" if not norm else " (not one of the project's own commands)")}
        results.append(r)
        if r["ok"] is False:
            failed.append(r)
    return {"ok": not failed, "results": results, "failed": failed}


def _run(cmd: str, cwd: Path, timeout: float) -> tuple[bool, str]:
    import os
    try:
        argv = shlex.split(cmd, posix=(os.name != "nt"))
        import shutil as _sh
        exe = _sh.which(argv[0]) if argv else None    # Windows: npm/pnpm are .cmd shims
        if exe:
            argv[0] = exe
        cp = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout, shell=False)
        out = (cp.stdout or "") + (cp.stderr or "")
        tail = "\n".join([ln for ln in out.splitlines() if ln.strip()][-15:])
        return cp.returncode == 0, tail[-1500:]
    except subprocess.TimeoutExpired:
        return False, f"timed out after {int(timeout)} s"
    except FileNotFoundError as e:
        return False, f"command not found: {e}"
    except Exception as e:
        return False, str(e)[:300]
