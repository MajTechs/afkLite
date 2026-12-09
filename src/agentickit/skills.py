"""v0.24 project skills: pick by detected stack, fill in the project's commands, install, keep current.

`afk init` and `afk agents sync` (and `afk skills sync`) install into
`.claude/skills/<name>/`:
  - the kit's own skills (claude_templates/skills) — always, with {{PLACEHOLDERS}} filled from the
    detected stack (build/test/gate commands, wiki and task paths);
  - vendored third-party skills (claude_templates/skills_vendor, licences alongside) — only those
    whose `when` matches the project: always, or a detected stack (web, react, react-native,
    flutter, dart, mcp, perf).

A lock file (`.agentickit/skills.lock.json`) records what was installed and each file's hash. Re-
syncing replaces a file only when it is unchanged since install; a file you edited is kept and the
new version written beside it as `<file>.agentickit-new`. Nothing is deleted.

Updates (`check_updates`): for each vendored source, the latest upstream commit touching the skill is
compared with the pinned ref; changed SKILL.md files are fetched and returned as a unified diff.
`apply_update` writes the upstream version into the project (same edit rules) and records the new
ref in the lock — the kit's bundled copy is never modified. Network: GitHub only, read-only.
"""
from __future__ import annotations

from . import legacy as _L

import difflib
import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path

LOCK = ".agentickit/skills.lock.json"
NEW_SUFFIX = ".agentickit-new"


# ---------------------------------------------------------------- stack detection
def _read(p: Path, limit: int = 400_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def detect_stack(workdir: Path) -> dict:
    """{stacks: [...], build, test, gate, package, test_globs, notes} from the files at the repo root
    (and one level down for monorepos). Best effort: anything unknown stays empty."""
    w = Path(workdir)
    stacks: set[str] = set()
    cmds = {"build": "", "test": "", "gate": "", "package": ""}
    globs: list[str] = []
    notes: list[str] = []

    pkg_files = [w / "package.json"] + sorted(w.glob("*/package.json"))[:8]
    for pj in pkg_files:
        if not pj.exists():
            continue
        try:
            data = json.loads(_read(pj))
        except ValueError:
            continue
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        names = set(deps)
        if names & {"react", "react-dom", "next", "preact"}:
            stacks |= {"react", "web"}
        if names & {"vue", "svelte", "@sveltejs/kit", "@angular/core", "solid-js", "astro", "vite"}:
            stacks.add("web")
        if names & {"react-native", "expo"}:
            stacks |= {"react-native", "react"}
        if any(n.startswith("@modelcontextprotocol/") for n in names):
            stacks.add("mcp")
        stacks.add("node")
        if pj.parent == w:
            pm = "pnpm" if (w / "pnpm-lock.yaml").exists() else "yarn" if (w / "yarn.lock").exists() \
                else "bun" if (w / "bun.lockb").exists() or (w / "bun.lock").exists() else "npm"
            run = {"npm": "npm run", "pnpm": "pnpm", "yarn": "yarn", "bun": "bun run"}[pm]
            scripts = data.get("scripts") or {}
            if "build" in scripts:
                cmds["build"] = f"{run} build"
            if "test" in scripts and "no test specified" not in str(scripts["test"]):
                cmds["test"] = f"{pm} test" if pm != "bun" else "bun run test"
            for k in ("lint", "typecheck", "check"):
                if k in scripts:
                    cmds["gate"] = f"{run} {k}"
                    break
            if "bench" in scripts or "benchmark" in scripts:
                stacks.add("perf")
            globs += ["**/*.test.*", "**/*.spec.*", "**/__tests__/**"]
    if (w / "index.html").exists() or (w / "public" / "index.html").exists():
        stacks.add("web")

    pub = w / "pubspec.yaml"
    if pub.exists():
        txt = _read(pub)
        stacks.add("dart")
        if re.search(r"^\s*flutter\s*:", txt, re.M):
            stacks.add("flutter")
            cmds["test"] = cmds["test"] or "flutter test"
            cmds["gate"] = cmds["gate"] or "flutter analyze"
            cmds["build"] = cmds["build"] or "flutter build apk --debug"
        else:
            cmds["test"] = cmds["test"] or "dart test"
            cmds["gate"] = cmds["gate"] or "dart analyze"
        globs += ["test/**/*_test.dart", "integration_test/**"]

    py = w / "pyproject.toml"
    req = w / "requirements.txt"
    if py.exists() or req.exists() or (w / "setup.py").exists():
        stacks.add("python")
        txt = _read(py) + _read(req)
        if re.search(r"\bmcp\b|fastmcp", txt):
            stacks.add("mcp")
        if "pytest" in txt or (w / "tests").is_dir() or (w / "pytest.ini").exists():
            cmds["test"] = cmds["test"] or "python -m pytest -q"
        if "ruff" in txt:
            cmds["gate"] = cmds["gate"] or "ruff check ."
        elif "mypy" in txt:
            cmds["gate"] = cmds["gate"] or "mypy ."
        if "[build-system]" in txt:
            cmds["package"] = cmds["package"] or "python -m build"
        if "pytest-benchmark" in txt or (w / "benchmarks").is_dir():
            stacks.add("perf")
        globs += ["tests/**/test_*.py", "**/*_test.py"]

    if (w / "Cargo.toml").exists():
        stacks.add("rust")
        cmds["build"] = cmds["build"] or "cargo build"
        cmds["test"] = cmds["test"] or "cargo test"
        cmds["gate"] = cmds["gate"] or "cargo clippy -- -D warnings"
        if (w / "benches").is_dir():
            stacks.add("perf")
        globs += ["tests/**/*.rs"]
    if (w / "go.mod").exists():
        stacks.add("go")
        cmds["build"] = cmds["build"] or "go build ./..."
        cmds["test"] = cmds["test"] or "go test ./..."
        cmds["gate"] = cmds["gate"] or "go vet ./..."
        globs += ["**/*_test.go"]
    mk = _read(w / "Makefile")
    if mk:
        for tgt, key in (("build", "build"), ("test", "test"), ("lint", "gate")):
            if not cmds[key] and re.search(rf"^{tgt}\s*:", mk, re.M):
                cmds[key] = f"make {tgt}"
    if not cmds["test"]:
        notes.append("no test command detected — fill build-test by hand or add one")
    return {"stacks": sorted(stacks), **cmds, "test_globs": ", ".join(dict.fromkeys(globs)) or "", "notes": notes}


# ---------------------------------------------------------------- catalog + selection
def _templates() -> Path:
    from .paths import templates_dir
    return templates_dir()


def load_catalog(templates: Path | None = None) -> dict:
    t = templates or _templates()
    try:
        return json.loads((t / "skills_vendor" / "catalog.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # older layout: only the kit's own skills
        return {"sources": {}, "skills": [{"name": d.name, "source": "agentickit", "path": f"skills/{d.name}", "when": {"always": True}}
                                          for d in sorted((t / "skills").iterdir()) if d.is_dir()] if (t / "skills").is_dir() else []}


def select(catalog: dict, stack: dict, extra: list[str] | None = None, exclude: list[str] | None = None) -> list[dict]:
    st = set(stack.get("stacks") or [])
    out = []
    for e in catalog.get("skills") or []:
        w = e.get("when") or {}
        if e["name"] in (exclude or []):
            continue
        if w.get("always") or (st & set(w.get("stacks") or [])) or e["name"] in (extra or []):
            out.append(e)
    return out


def placeholders(workdir: Path, stack: dict) -> dict:
    from .config_file import slices_settings
    try:
        sc = slices_settings(workdir)
    except Exception:
        sc = {}
    tj = str(sc.get("task_json") or ".brain/wiki/epics/{epic}/{ticket}.task.json")
    fu = str(sc.get("followups") or ".brain/wiki/epics/{epic}/followups.md")
    none = "(none detected — set it in .claude/skills/build-test/SKILL.md)"
    return {"BUILD_CMD": stack.get("build") or none, "TEST_CMD": stack.get("test") or none,
            "GATE_CMD": stack.get("gate") or "(none)", "PACKAGE_CMD": stack.get("package") or "(none)",
            "TEST_GLOBS": stack.get("test_globs") or "(the project's test files)",
            "ADR_DIR": "docs/adr/", "WIKI": ".brain/wiki", "PERF_TARGET": "(see the project's perf budget, if any)",
            "FOLLOWUPS_PATH": fu, "TASK_JSON_DIR": tj.rsplit("/", 1)[0]}


def _fill(text: str, ph: dict) -> str:
    out = text
    for k, v in ph.items():
        out = out.replace("{{" + k + "}}", v)
    out = out.replace(" Fill the {{PLACEHOLDERS}} once per project.", "").replace(" (TEMPLATE)", "")
    return out


# ---------------------------------------------------------------- install / sync
def digest(data: bytes) -> str:
    return hashlib.sha1(data.replace(b"\r\n", b"\n")).hexdigest()[:16]


def _lock(workdir: Path) -> dict:
    try:
        return json.loads((Path(workdir) / LOCK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"skills": {}}


def _save_lock(workdir: Path, lock: dict) -> None:
    p = Path(workdir) / LOCK
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _render(src_dir: Path, ph: dict, fill: bool) -> dict[str, bytes]:
    files = {}
    for f in sorted(src_dir.rglob("*")):
        if not f.is_file() or f.name.endswith(".zip") or "__pycache__" in f.parts:
            continue
        rel = f.relative_to(src_dir).as_posix()
        data = f.read_bytes()
        if fill and f.suffix == ".md":
            data = _fill(data.decode("utf-8", "replace"), ph).encode("utf-8")
        files[rel] = data
    return files


def _write_files(dst: Path, files: dict[str, bytes], locked: dict, dry: bool) -> tuple[str, dict, list]:
    """Write one skill's files. Returns (action, new_hashes, kept_files)."""
    exists = dst.exists()
    new_hashes, kept, changed = {}, [], False
    for rel, data in files.items():
        tgt = dst / rel
        h_new = digest(data)
        new_hashes[rel] = h_new
        if tgt.exists():
            h_cur = digest(tgt.read_bytes())
            if h_cur == h_new:
                continue
            if locked.get(rel) and locked[rel] != h_cur:     # edited by the user since install
                kept.append(rel)
                if not dry:
                    side = tgt.with_name(tgt.name + NEW_SUFFIX)
                    side.write_bytes(data)
                new_hashes[rel] = locked[rel]                # keep tracking the version we installed
                continue
            if not locked.get(rel) and exists:               # pre-existing file we never installed
                kept.append(rel)
                if not dry:
                    tgt.with_name(tgt.name + NEW_SUFFIX).write_bytes(data)
                new_hashes.pop(rel, None)
                continue
        changed = True
        if not dry:
            tgt.parent.mkdir(parents=True, exist_ok=True)
            tgt.write_bytes(data)
    if not exists:
        return "add", new_hashes, kept
    if kept and not changed:
        return "customized", new_hashes, kept
    return ("update" if changed else "current"), new_hashes, kept


def sync(workdir: Path, dry_run: bool = False, templates: Path | None = None) -> dict:
    """Install / update the selected skills. Returns {stack, rows:[{name, source, action, kept}], skipped}."""
    from .config_file import load_config
    w = Path(workdir)
    t = templates or _templates()
    cfg = (load_config(w).get("skills") or {}) if (w / ".agentickit").exists() else {}
    if cfg.get("auto_install") is False:
        return {"stack": detect_stack(w), "rows": [], "skipped": "skills.auto_install is off"}
    stack = detect_stack(w)
    cat = load_catalog(t)
    chosen = select(cat, stack, list(cfg.get("extra") or []), list(cfg.get("exclude") or []))
    ph = placeholders(w, stack)
    lock = _lock(w)
    rows = []
    for e in chosen:
        src = t / e["path"]
        if not src.is_dir():
            continue
        files = _render(src, ph, fill=(e["source"] in ("agentickit", _L.OLD_SOURCE)))
        entry = lock["skills"].get(e["name"]) or {}
        action, hashes, kept = _write_files(w / ".claude" / "skills" / e["name"], files, entry.get("files") or {}, dry_run)
        rows.append({"name": e["name"], "source": e["source"], "action": action, "kept": kept})
        if not dry_run:
            ref = (cat.get("sources") or {}).get(e["source"], {}).get("ref", "")
            lock["skills"][e["name"]] = {"source": e["source"], "ref": entry.get("ref") or ref, "files": hashes,
                                         "upstream": e.get("upstream", ""), "upstream_file": e.get("upstream_file", ""),
                                         "at": int(time.time())}
    if not dry_run:
        lock["stack"] = stack
        _save_lock(w, lock)
    return {"stack": stack, "rows": rows}


def installed(workdir: Path) -> list[dict]:
    lock = _lock(workdir)
    return [{"name": n, **{k: v for k, v in e.items() if k != "files"}} for n, e in sorted((lock.get("skills") or {}).items())]


# ---------------------------------------------------------------- upstream updates
def _gh_json(url: str, timeout: float = 10):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "AgenticKit-skills"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _gh_raw(repo: str, ref: str, path: str, timeout: float = 10) -> str | None:
    url = f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "AgenticKit-skills"}), timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


def check_updates(workdir: Path, templates: Path | None = None, fetch=None) -> dict:
    """For each installed vendored skill: is there a newer upstream commit touching it? Returns
    {checked_at, updates:[{name, source, from, to, date, diff}], errors}. `fetch` is for tests."""
    t = templates or _templates()
    cat = load_catalog(t)
    srcs = cat.get("sources") or {}
    lock = _lock(workdir)
    updates, errors = [], []
    gh = fetch or {"json": _gh_json, "raw": _gh_raw}
    adapted = {e["name"]: e.get("adapted", "") for e in cat.get("skills") or []}
    for name, e in sorted((lock.get("skills") or {}).items()):
        src = srcs.get(e.get("source"))
        if not src or not e.get("upstream"):
            continue
        upath = e.get("upstream_file") or f"{e['upstream']}/SKILL.md"
        try:
            commits = gh["json"](f"https://api.github.com/repos/{src['repo']}/commits?path={e.get('upstream_file') or e['upstream']}&per_page=1")
        except Exception as ex:
            errors.append(f"{name}: {str(ex)[:120]}")
            continue
        if not commits:
            continue
        head = commits[0].get("sha", "")
        if not head or head == e.get("ref"):
            continue
        old = gh["raw"](src["repo"], e.get("ref") or src["ref"], upath) or ""
        new = gh["raw"](src["repo"], head, upath)
        if new is None:
            errors.append(f"{name}: could not fetch {head[:7]}")
            continue
        if old == new:
            continue      # a commit touched other files of the skill; SKILL.md unchanged
        diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                            f"{name}@{(e.get('ref') or '')[:7]}", f"{name}@{head[:7]}", n=2))
        updates.append({"name": name, "source": e["source"], "from": (e.get("ref") or "")[:12], "to": head,
                        "date": ((commits[0].get("commit") or {}).get("committer") or {}).get("date", ""),
                        "diff": diff[:20000], "adapted": adapted.get(name, "")})
    lock["update_check"] = {"at": int(time.time()), "updates": [u["name"] for u in updates], "errors": errors}
    _save_lock(workdir, lock)
    return {"checked_at": lock["update_check"]["at"], "updates": updates, "errors": errors}


def apply_update(workdir: Path, name: str, to_ref: str, templates: Path | None = None, fetch=None) -> dict:
    """Write upstream SKILL.md at `to_ref` into the project's copy (edit rules apply) and record the ref."""
    t = templates or _templates()
    srcs = load_catalog(t).get("sources") or {}
    lock = _lock(workdir)
    e = (lock.get("skills") or {}).get(name)
    if not e or e.get("source") not in srcs:
        return {"ok": False, "error": "not a vendored skill installed in this project"}
    gh = fetch or {"raw": _gh_raw}
    repo = srcs[e["source"]]["repo"]
    if e.get("upstream_file"):
        return {"ok": False, "error": f"{name} is extracted from a larger upstream file — review the diff and edit it by hand"}
    new = gh["raw"](repo, to_ref, f"{e['upstream']}/SKILL.md")
    if new is None:
        return {"ok": False, "error": f"could not fetch {name} at {to_ref}"}
    action, hashes, kept = _write_files(Path(workdir) / ".claude" / "skills" / name, {"SKILL.md": new.encode("utf-8")},
                                        e.get("files") or {}, False)
    e["files"] = {**(e.get("files") or {}), **hashes}
    e["ref"] = to_ref
    _save_lock(workdir, lock)
    return {"ok": True, "action": action, "kept": kept}
