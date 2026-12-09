"""v0.51 dependency gate: a package an agent adds is checked before you merge it (no model, no cost).

Sources: the branch diff of package.json / requirements*.txt / pyproject.toml, and install commands the agent runs
(npm/pnpm/yarn add|install <pkg>, pip/uv/poetry add|install <pkg>). Each new npm / PyPI name is looked up on its
public registry:
  - not found            → the name may be invented by the model ("slopsquatting")
  - first published < 30 days ago
  - one edit away from a popular package (typosquat), e.g. reqeusts, lodahs
Offline or a registry error → no finding (fails open). Results are cached for a week in .agentickit/cache/deps.json.

`security.deps`: warn (default) | block | off. Warn tells the agent at the install command and shows an amber row at
the merge gate; block holds the merge.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

MODES = ("warn", "block", "off")
NEW_DAYS = 30
CACHE_DAYS = 7
TIMEOUT_S = 4
MAX_LOOKUPS = 8
POPULAR = {
    "npm": ["react", "react-dom", "lodash", "express", "axios", "chalk", "commander", "debug", "moment", "dayjs", "uuid",
            "typescript", "webpack", "vite", "eslint", "prettier", "jest", "vitest", "mocha", "next", "vue", "svelte",
            "dotenv", "cors", "body-parser", "jsonwebtoken", "bcrypt", "mongoose", "pg", "mysql2", "redis", "ws",
            "socket.io", "zod", "yup", "classnames", "tailwindcss", "postcss", "autoprefixer", "rxjs", "underscore",
            "request", "node-fetch", "cross-env", "nodemon", "rimraf", "glob", "minimist", "yargs", "semver", "fs-extra",
            "date-fns", "luxon", "sharp", "multer", "passport", "helmet", "morgan", "winston", "pino", "graphql",
            "prisma", "sequelize", "knex", "electron", "puppeteer", "playwright", "cheerio", "marked", "esbuild",
            "rollup", "babel-core", "core-js", "ramda", "immer", "redux", "mobx", "formik", "styled-components"],
    "pypi": ["requests", "numpy", "pandas", "flask", "django", "fastapi", "uvicorn", "pydantic", "sqlalchemy", "pytest",
             "boto3", "botocore", "urllib3", "certifi", "idna", "charset-normalizer", "six", "python-dateutil", "pyyaml",
             "setuptools", "wheel", "pip", "click", "jinja2", "markupsafe", "werkzeug", "attrs", "cryptography",
             "pillow", "matplotlib", "scipy", "scikit-learn", "tensorflow", "torch", "transformers", "httpx", "aiohttp",
             "beautifulsoup4", "lxml", "psycopg2", "pymysql", "redis", "celery", "rich", "typer", "tqdm", "colorama",
             "openai", "anthropic", "langchain", "selenium", "playwright", "psutil", "paramiko", "jsonschema", "toml",
             "tomli", "black", "ruff", "mypy", "flake8", "isort", "coverage", "tox", "virtualenv", "gunicorn", "pytz",
             "python-dotenv", "openpyxl", "xlrd", "pyjwt", "bcrypt", "passlib", "marshmallow", "arrow", "pendulum"],
}
_INSTALL_RE = re.compile(r"\b(npm|pnpm|yarn|bun)\s+(?:i|install|add)\b([^;&|\n]*)|\b(?:pip3?|uv\s+pip|python3?\s+-m\s+pip)\s+install\b([^;&|\n]*)"
                         r"|\b(uv|poetry|pdm)\s+add\b([^;&|\n]*)", re.I)


def settings(workdir: Path) -> str:
    try:
        from .config_file import load_config
        _v = (((load_config(workdir) or {}).get("security") or {}).get("deps"))
        m = "off" if _v is False else str(_v or "warn")
    except Exception:
        m = "warn"
    return m if m in MODES else "warn"


def _norm(eco: str, name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower() if eco == "pypi" else name.lower()


def _bare(eco: str, spec: str) -> str:
    spec = spec.strip().strip("'\"")
    if eco == "npm":
        if spec.startswith("@"):
            parts = spec.split("@")
            return "@" + parts[1] if len(parts) > 1 else spec
        return spec.split("@")[0]
    return re.split(r"[\s\[<>=!~;@]", spec, 1)[0]


def from_command(cmd: str) -> list[tuple[str, str]]:
    """[(eco, name)] for packages named on install commands (not `npm install` alone, not -r files or paths)."""
    out = []
    for m in _INSTALL_RE.finditer(cmd):
        if m.group(1):
            eco, rest = "npm", m.group(2)
        elif m.group(4):
            eco, rest = "pypi", m.group(5)
        else:
            eco, rest = "pypi", m.group(3)
        rest = rest or ""
        try:
            toks = shlex.split(rest)
        except ValueError:
            toks = rest.split()
        skip = False
        for t in toks:
            if skip:
                skip = False
                continue
            if t in ("-r", "--requirement", "-c", "--constraint", "-e", "--editable", "--index-url", "-i", "--extra-index-url", "--prefix", "-t", "--target"):
                skip = True
                continue
            if (t.startswith(("-", ".", "/", "~")) or "://" in t or (not t.startswith("@") and "/" in t)
                    or t.endswith((".whl", ".tgz", ".tar.gz", ".zip"))):
                continue
            n = _bare(eco, t)
            if n and re.match(r"^@?[A-Za-z0-9][\w.\-/]*$", n):
                out.append((eco, n))
    return out


def from_diff(target, from_ref: str) -> list[tuple[str, str]]:
    """New dependency names in the branch's manifests (added lines only)."""
    def git(*a):
        r = _bounded(["git", "-C", str(target), *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return r.stdout if r.returncode == 0 else ""
    diff = git("diff", "-U0", f"HEAD...{from_ref}", "--", "*package.json", "*requirements*.txt", "*pyproject.toml")
    out, gone, cur = [], set(), ""
    for line in diff.splitlines():
        if line.startswith("+++ "):
            cur = line[4:].strip()
            continue
        if line.startswith("--- ") or line[:1] not in "+-":
            continue
        dst = out if line[0] == "+" else None
        l = line[1:].strip()
        if dst is None:
            m = re.match(r'^"(@?[A-Za-z0-9][\w.\-/]*)"\s*:', l) or re.match(r'^"?([A-Za-z0-9][\w.\-]*)', l)
            if m:
                gone.add(_norm("npm" if cur.endswith("package.json") else "pypi", m.group(1)))
            continue
        if cur.endswith("package.json"):
            m = re.match(r'^"(@?[A-Za-z0-9][\w.\-/]*)"\s*:\s*"[\^~><=*\d.xX\-a-z:/#@ |]+"\s*,?$', l)
            if m and m.group(1) not in ("name", "version", "main", "type", "license", "description", "module", "types", "private"):
                out.append(("npm", m.group(1)))
        elif "requirements" in cur:
            if l and not l.startswith(("#", "-")):
                out.append(("pypi", _bare("pypi", l)))
        elif cur.endswith("pyproject.toml"):
            m = re.match(r'^"([A-Za-z0-9][\w.\-]*)\s*(?:[\[<>=!~;].*)?"\s*,?$', l)
            if m:
                out.append(("pypi", m.group(1)))
    seen, res = set(), []
    for e, n in out:
        if n and (e, n) not in seen and _norm(e, n) not in gone:
            seen.add((e, n)); res.append((e, n))
    return res


def _lev(a: str, b: str, cap: int = 2) -> int:
    """Edit distance with adjacent transpositions (reqeusts → requests is one edit)."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            c = a[i - 1] != b[j - 1]
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[-1][-1]


def typosquat(eco: str, name: str) -> str:
    n = _norm(eco, name)
    pop = [_norm(eco, p) for p in POPULAR.get(eco, [])]
    if n in pop or len(n) < 4:
        return ""
    for p in pop:
        if len(p) >= 4 and _lev(n, p, 1) == 1:
            return p
    return ""


def _cache_path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "cache" / "deps.json"


def _fetch(url: str) -> dict | None:
    """JSON, {} for 404, None when offline / any other error (fail open)."""
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "agentickit-depgate"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {} if e.code == 404 else None
    except Exception:
        return None


def registry(eco: str, name: str) -> dict | None:
    """{exists, created (epoch)} or None (unknown)."""
    if eco == "npm":
        j = _fetch("https://registry.npmjs.org/" + urllib.parse.quote(name, safe="@"))
        if j is None:
            return None
        if not j:
            return {"exists": False}
        created = (j.get("time") or {}).get("created")
        return {"exists": True, "created": _ts(created)}
    j = _fetch(f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json")
    if j is None:
        return None
    if not j:
        return {"exists": False}
    times = [_ts(f.get("upload_time_iso_8601") or f.get("upload_time")) for fs in (j.get("releases") or {}).values() for f in (fs or [])]
    times = [t for t in times if t]
    return {"exists": True, "created": min(times) if times else None}


def _ts(s) -> float | None:
    if not s:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def check(workdir: Path, pkgs: list[tuple[str, str]], lookup=registry, now: float | None = None) -> list[str]:
    """Findings, one short line per suspicious package."""
    now = now or time.time()
    cp = _cache_path(workdir)
    try:
        cache = json.loads(cp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    out, looked, dirty = [], 0, False
    for eco, name in pkgs[:40]:
        if eco not in ("npm", "pypi"):
            continue
        t = typosquat(eco, name)
        if t:
            out.append(f"{name} ({eco}) is one letter off `{t}` — typosquat?")
        key = f"{eco}:{_norm(eco, name)}"
        info = cache.get(key)
        if not info or now - float(info.get("t") or 0) > CACHE_DAYS * 86400:
            if lookup is None or looked >= MAX_LOOKUPS:
                continue
            looked += 1
            r = lookup(eco, name)
            if r is None:
                continue
            info = {**r, "t": now}
            cache[key] = info
            dirty = True
        if info.get("exists") is False:
            out.append(f"{name} ({eco}) is not on the registry — invented name?")
        elif info.get("created") and now - float(info["created"]) < NEW_DAYS * 86400:
            out.append(f"{name} ({eco}) was first published {int((now - float(info['created'])) / 86400)} day(s) ago")
    if dirty:
        try:
            cp.parent.mkdir(parents=True, exist_ok=True)
            cp.write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
    return out


_PENDING: set = set()


def prefetch(workdir: Path, pkgs: list[tuple[str, str]]) -> None:
    """Fill the registry cache in a background thread (the merge gate never waits on the network)."""
    k = (str(workdir), tuple(pkgs))
    if k in _PENDING:
        return
    _PENDING.add(k)
    import threading

    def go():
        try:
            check(workdir, pkgs)
        finally:
            _PENDING.discard(k)
    threading.Thread(target=go, daemon=True, name="afk-depgate").start()


def _uncached(workdir: Path, pkgs) -> bool:
    try:
        cache = json.loads(_cache_path(workdir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    now = time.time()
    return any(f"{e}:{_norm(e, n)}" not in cache or now - float(cache[f"{e}:{_norm(e, n)}"].get("t") or 0) > CACHE_DAYS * 86400
               for e, n in pkgs[:40] if e in ("npm", "pypi"))


def command_warning(workdir: Path, cmd: str) -> str:
    """Text for the agent when an install command names a suspicious package ('' otherwise)."""
    if settings(workdir) == "off":
        return ""
    pk = from_command(cmd)
    f = check(workdir, pk) if pk else []
    if not f:
        return ""
    return ("AgenticKit dependency check: " + "; ".join(f[:4]) + ". Confirm the exact package name and that it is the "
            "maintained one before relying on it; say so in your result block if you keep it.")


def gate_row(workdir: Path, target, from_ref: str) -> dict | None:
    mode = settings(workdir)
    if mode == "off" or not from_ref:
        return None
    try:
        pk = from_diff(target, from_ref)
        if pk and _uncached(workdir, pk):
            prefetch(workdir, pk)
        f = check(workdir, pk, lookup=None) if pk else []
    except Exception as e:
        return {"id": "deps", "ok": True, "warn": True, "detail": f"dependencies not read: {e}"[:160]}
    if not pk:
        return None
    if not f:
        return {"id": "deps", "ok": True, "detail": f"{len(pk)} new dependency(ies) look fine"}
    return {"id": "deps", "ok": mode != "block", "warn": True, "detail": "; ".join(f[:3]) + (f" (+{len(f) - 3})" if len(f) > 3 else "")}
