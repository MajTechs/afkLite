"""v0.61.2 `afk strip`: what a public build without some features would need, and (when clean) the build itself.

A feature is strippable when nothing in core imports its modules. Today most feature routes live in plugins/, but
core files still import feature modules (merges → journal, native → datatags, …). `afk strip --audit` lists every
such import per feature, so the couplings are a visible to-do; `afk strip --keep core,pro` refuses while any remain
for a feature it would drop. When the audit is clean for the dropped features, it deletes their plugin folders and
modules on a new branch and greps the tree for leftovers (module names, feature ids, route prefixes).
"""
from __future__ import annotations

import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

from . import features as F

PKG = Path(__file__).resolve().parent


def _modules(f: F.Feature) -> list[str]:
    return [x[:-3] for x in f.files if x.endswith(".py")]


RANK = {"core": 0, "pro": 1, "team": 2}


def audit(pkg: Path = PKG) -> dict:
    """{feature id: [{"file": rel, "line": n, "module": m}]} — files importing a feature's modules from a lower tier
    (core importing any feature; a pro feature or plugin importing a team one). A strip by tier drops the higher tier and
    leaves the importer broken. v0.62.3: plugin folders count as their feature's files."""
    out: dict[str, list] = {f.id: [] for f in F.FEATURES}
    mods = {m: f.id for f in F.FEATURES for m in _modules(f)}
    rx = re.compile(r"^\s*from \.+(\w+) import |^\s*from \.+ import ([\w, ]+)|^\s*import agentickit\.(\w+)", re.M)
    for p in sorted(pkg.rglob("*.py")):
        rel = p.relative_to(pkg).as_posix()
        if rel.startswith(("evals/",)) or "__pycache__" in rel:
            continue
        if rel.startswith("plugins/") and rel.count("/") >= 2:
            owner = rel.split("/")[1]
        else:
            owner = mods.get(rel[:-3])
        owner_rank = RANK[F.BY_ID[owner].tier] if owner in F.BY_ID else 0
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, ln in enumerate(txt.splitlines(), 1):
            m = rx.match(ln)
            if not m:
                continue
            names = [m.group(1)] if m.group(1) else [x.strip().split(" as ")[0] for x in (m.group(2) or m.group(3) or "").split(",")]
            for n in names:
                fid = mods.get(n)
                if fid and fid != owner and RANK[F.BY_ID[fid].tier] > owner_rank:
                    out[fid].append({"file": rel, "line": i, "module": n})
    return out


def _profiles() -> dict:
    """v0.84.1 named builds, from tools/share/profile.json in the kit's checkout (left out of the copies they build)."""
    import json
    try:
        return json.loads((PKG.parents[1] / "tools" / "share" / "profile.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


PROFILES = _profiles()


def private_hits(root: Path, words) -> list[str]:
    """`file:line: text` for every blocked word (case-insensitive) left in the copy's text files."""
    rx = re.compile("|".join(re.escape(w) for w in words), re.I)
    out = []
    for p in sorted(Path(root).rglob("*")):
        if not p.is_file() or ".git" in p.parts or p.suffix in (".png", ".jpg", ".woff2", ".ico", ".zip", ".db"):
            continue
        try:
            for i, ln in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if rx.search(ln):
                    out.append(f"{p.relative_to(root).as_posix()}:{i}: {ln.strip()[:140]}")
        except (UnicodeDecodeError, OSError):
            continue
    return out


def _share_scrub(out: Path, pr: dict, version: str) -> list[str]:
    """Remove the excluded files, swap the example ids, start a fresh changelog. Returns what it removed."""
    import shutil
    gone = []
    for rel in pr.get("exclude", ()):
        p = out / rel
        if p.is_dir():
            shutil.rmtree(p); gone.append(rel)
        elif p.is_file():
            p.unlink(); gone.append(rel)
    for p in sorted(out.rglob("*")):
        if not p.is_file() or (p.suffix not in (".py", ".md", ".html", ".js", ".css", ".yaml", ".yml", ".toml", ".json", ".txt")
                               and p.name != "LICENSE"):
            continue
        try:
            t = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        n = t
        for a, b in pr.get("replace", ()):
            n = n.replace(a, b)
        if n != t:
            p.write_text(n, encoding="utf-8")
    for src, dst in (pr.get("copy") or {}).items():   # e.g. the shared README, its screenshots, the PR template
        sp, dp = PKG.parents[1] / src, out / dst
        if sp.is_file():
            dp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sp, dp)
        elif sp.is_dir():   # v0.85.1 a folder (the share build's own screenshots)
            if dp.exists():
                shutil.rmtree(dp)
            shutil.copytree(sp, dp)
    (out / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## v{version} — first shared build\n"
        "Builder modes standard (default) and strong, the kit's checks before every merge, the focus view, the project "
        "brain, NEEDS YOU with grouped questions, learnings, ticket import, the PC-wide coordinator and other AI tools.\n",
        encoding="utf-8")
    _rename(out, pr.get("rename") or {})
    return gone


def _rename(out: Path, rn: dict) -> int:
    """v0.85.1 the product name people see (dashboard, CLI messages, docs), only in the listed paths: agent templates,
    hooks and tests keep the kit's own name, so their digests and markers stay valid. Phrases in `keep` (names other
    programs know, such as a git trailer or a hook's registered name) are left as they are. Returns files changed."""
    a, b = rn.get("from"), rn.get("to")
    if not a or not b:
        return 0
    keep = list(rn.get("keep") or ())
    files: set = set()
    for pat in rn.get("paths") or ():
        for p in out.glob(pat):
            files |= {p} if p.is_file() else {q for q in p.rglob("*") if q.is_file()}
    n = 0
    for p in sorted(files):
        if p.suffix not in (".py", ".md", ".html", ".js", ".css", ".toml", ".txt", ".yml", ".yaml", "") or p.name.startswith("."):
            continue
        try:
            t = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        hold = {k: f"\x00{i}\x00" for i, k in enumerate(keep)}
        m = t
        for k, v in hold.items():
            m = m.replace(k, v)
        m = m.replace(a, b)
        for k, v in hold.items():
            m = m.replace(v, k)
        if m != t:
            p.write_text(m, encoding="utf-8"); n += 1
    return n


def profile_ids(name: str) -> set:
    pr = PROFILES[name]
    ids = {f.id for f in F.FEATURES if f.tier in pr["keep_tiers"]} - set(pr["drop"])
    return ids | set(pr["add"])


def audit_ids(keep_ids: set, pkg: Path = PKG) -> dict:
    """{dropped feature id: [{"file", "line", "module"}]} — kept files (core or a kept feature) that import a dropped
    feature's modules. The tier audit above only looks up the tiers; a named build keeps some higher-tier features."""
    drop = {f.id for f in F.FEATURES} - set(keep_ids)
    out: dict[str, list] = {fid: [] for fid in drop}
    mods = {m: f.id for f in F.FEATURES for m in _modules(f)}
    rx = re.compile(r"^\s*from \.+(\w+) import |^\s*from \.+ import ([\w, ]+)|^\s*import agentickit\.(\w+)", re.M)
    for p in sorted(pkg.rglob("*.py")):
        rel = p.relative_to(pkg).as_posix()
        if rel.startswith(("evals/",)) or "__pycache__" in rel:
            continue
        owner = rel.split("/")[1] if rel.startswith("plugins/") and rel.count("/") >= 2 else mods.get(rel[:-3])
        if owner in drop:
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, ln in enumerate(txt.splitlines(), 1):
            m = rx.match(ln)
            if not m:
                continue
            names = [m.group(1)] if m.group(1) else [x.strip().split(" as ")[0] for x in (m.group(2) or m.group(3) or "").split(",")]
            for n in names:
                fid = mods.get(n)
                if fid in drop:
                    out[fid].append({"file": rel, "line": i, "module": n})
    return out


def plan(keep: list[str], pkg: Path = PKG, keep_ids: set | None = None) -> dict:
    keep_t = set(keep)
    if keep_ids is not None:
        drop = [f for f in F.FEATURES if f.id not in keep_ids]
        au = audit_ids(keep_ids, pkg)
    else:
        drop = [f for f in F.FEATURES if f.tier not in keep_t]
        au = audit(pkg)
    return {"keep": sorted(keep_ids if keep_ids is not None else keep_t), "drop": [f.id for f in drop],
            "blocked": {f.id: au[f.id] for f in drop if au.get(f.id)},
            "folders": [f"plugins/{f.id}" for f in drop if (pkg / "plugins" / f.id).is_dir()],
            "modules": [m for f in drop for m in f.files]}


def kit_root() -> Path:
    """The kit's source checkout (an editable install); a wheel install has no tree to strip."""
    r = PKG.parents[1]
    if not (r / "pyproject.toml").is_file():
        raise ValueError("afk strip needs the kit's source checkout (pyproject.toml next to src/)")
    return r


SKIP_COPY = {".git", "__pycache__", ".agentickit", ".pytest_cache", "node_modules", "dist", "build"}


def _refs(drop: list[F.Feature]) -> list[re.Pattern]:
    """What counts as a trace of a dropped feature: an import of one of its modules, its plugin package, a route."""
    out = []
    for f in drop:
        for m in _modules(f):
            out.append(re.compile(rf"(from \.+{m} import|from \.+ import [\w, ]*\b{m}\b|agentickit[./]{m}\b|\b{m}\.py\b)"))
        out.append(re.compile(rf"plugins[./]{f.id}\b"))
        out += [re.compile(re.escape(r) + r"(?![\w-])") for r in f.routes]
    return out


def leftovers(root: Path, drop: list[F.Feature]) -> list[str]:
    """`file:line: text` anywhere in the tree (src, tests, tools) that still points at a dropped feature."""
    pats = _refs(drop)
    if not pats:
        return []
    out = []
    for base in ("src", "tests", "tools"):
        for p in sorted((Path(root) / base).rglob("*")):
            if not p.is_file() or p.suffix not in (".py", ".html", ".js", ".css", ".md", ".json", ".yaml", ".toml") \
                    or any(x in SKIP_COPY for x in p.parts):
                continue
            rel = p.relative_to(root).as_posix()
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for i, ln in enumerate(lines, 1):
                if any(rx.search(ln) for rx in pats):
                    out.append(f"{rel}:{i}: {ln.strip()[:160]}")
    return out


def _prune_registry(fp: Path, drop_ids: set) -> None:
    """Remove the dropped features' entries from features.py (a stripped build does not list them)."""
    import ast
    src = fp.read_text(encoding="utf-8")
    tree = ast.parse(src)
    cut = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Feature" and node.args \
                and isinstance(node.args[0], ast.Constant) and node.args[0].value in drop_ids:
            cut.append((node.lineno, node.end_lineno))
    lines = src.splitlines(keepends=True)
    for a, b in sorted(cut, reverse=True):
        del lines[a - 1:b]
    fp.write_text("".join(lines), encoding="utf-8")


def build(root: Path, keep: list[str], out: Path, profile: str = "", source: str = "", tracker: str = "") -> dict:
    """Copy the kit at `root` to `out` without the features outside `keep` (tiers) — or outside a named `profile` —
    refuses while the audit blocks. Returns {"drop", "removed", "tests_removed", "leftovers"}; `root` is never touched."""
    import shutil
    root, out = Path(root).resolve(), Path(out).resolve()
    keep_ids = profile_ids(profile) if profile else None
    pl = plan(keep, root / "src" / "agentickit", keep_ids)
    if pl["blocked"]:
        raise ValueError("core still imports: " + ", ".join(sorted(pl["blocked"])))
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    if out == root or root in out.parents:
        raise ValueError("the build folder must be outside the kit")
    # the kit's own files: tracked plus new, never ignored ones (runtime state, secrets, caches)
    r = _bounded(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=str(root), capture_output=True, timeout=120)
    rels = [x for x in r.stdout.decode("utf-8", "replace").split("\0") if x] if r.returncode == 0 else []
    if not rels:
        raise ValueError("afk strip needs the kit's git checkout (git ls-files found nothing)")
    out.mkdir(parents=True, exist_ok=True)
    for rel in rels:
        src = root / rel
        if src.is_file() and not any(x in SKIP_COPY - {".agentickit"} for x in Path(rel).parts):
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out / rel)
    pkg = out / "src" / "agentickit"
    drop = [F.BY_ID[i] for i in pl["drop"]]
    removed = []
    for rel in pl["folders"] + pl["modules"]:
        p = pkg / rel
        if p.is_dir():
            shutil.rmtree(p); removed.append(rel)
        elif p.is_file():
            p.unlink(); removed.append(rel)
    _prune_registry(pkg / "features.py", set(pl["drop"]))
    private = []
    if profile:   # v0.84.1 the copy knows what it is, and where its own updates and issues live
        ed = pkg / "edition.py"
        t = ed.read_text(encoding="utf-8")
        t = re.sub(r'^NAME = .*$', f'NAME = "{PROFILES[profile]["edition"]}"', t, flags=re.M)
        if source:
            t = re.sub(r'^UPDATE_SOURCE = .*$', f'UPDATE_SOURCE = "{source}"', t, flags=re.M)
        if tracker:
            t = re.sub(r'^TRACKER = .*$', f'TRACKER = "{tracker}"', t, flags=re.M)
        ed.write_text(t, encoding="utf-8")
        try:
            from . import __version__ as _v
        except Exception:
            _v = "0"
        removed += _share_scrub(out, PROFILES[profile], _v)
        repo = tracker or (source[:-4] if source.endswith(".git") else source) or "the repository you installed it from"
        for f in sorted(out.rglob("*")):   # the shared repo's own address and version in its docs
            if f.is_file() and (f.suffix in (".md", ".html", ".py", ".toml", ".txt") or f.name == "LICENSE"):
                t = f.read_text(encoding="utf-8", errors="strict") if f.stat().st_size < 4_000_000 else ""
                if "https://github.com/MajTechs/afkLite" in t or "0.85.5" in t:
                    f.write_text(t.replace("https://github.com/MajTechs/afkLite", repo).replace("0.85.5", _v), encoding="utf-8")
    # the release hashes: gone with the integrity check, else rebuilt for exactly these files
    if "integrity" in pl["drop"]:
        for rel in ("src/agentickit/kit-manifest.json", "tools/mkmanifest.py"):
            if (out / rel).is_file():
                (out / rel).unlink(); removed.append(rel)
    elif (out / "tools" / "mkmanifest.py").is_file():
        import sys
        subprocess.run([sys.executable, "tools/mkmanifest.py"], cwd=str(out), capture_output=True, timeout=120,
                       env={**__import__("os").environ, "PYTHONPATH": str(out / "src")})
    if (out / "tools" / "gen_config_ref.py").is_file():   # v0.84.1 CONFIG.md without the dropped features' settings
        import sys
        subprocess.run([sys.executable, "tools/gen_config_ref.py"], cwd=str(out), capture_output=True, timeout=120,
                       env={**__import__("os").environ, "PYTHONPATH": str(out / "src")})
    mods = {m for f in drop for m in _modules(f)}
    rx = re.compile(r"agentickit(?:\.|\s+import\s+[\w, ]*?\b)(" + "|".join(sorted(mods) + [f"plugins\\.{f.id}" for f in drop]) + r")\b") if mods else None
    tests_removed, tests_mixed = [], []
    plug = tuple(f"test_plug_{f.id}_" for f in drop)   # v0.62.1: a feature's tests live in tests/unit/plugins/
    for p in sorted((out / "tests").rglob("test_*.py")) if (out / "tests").is_dir() else []:
        rel = p.relative_to(out).as_posix()
        if p.name.startswith(plug):
            p.unlink(); tests_removed.append(rel)
        elif rx and rx.search(p.read_text(encoding="utf-8", errors="replace")):
            p.unlink(); tests_removed.append(rel); tests_mixed.append(rel)   # core tests lost with it: split this file
    if profile:
        private = private_hits(out, PROFILES[profile].get("blocked", ()))
    return {"drop": pl["drop"], "removed": removed, "tests_removed": tests_removed, "tests_mixed": tests_mixed,
            "leftovers": leftovers(out, drop), "private": private}
