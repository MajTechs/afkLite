"""v0.80.39 a secret written into .agentickit/config.yaml is said out loud — and never moved for you.

config.yaml is plain text that agents, logs and backups can read (and some projects commit). Secrets belong in
`.agentickit/secrets.env`, which the guard keeps agents out of. This check finds what looks like a secret in
config.yaml — a known token shape (secretscan), or a value under a key named like a secret (token, password,
api key, bearer, authorization…) — and raises one NEEDS YOU card per secret. It never shows the value, never edits
either file, and once you answer it doesn't ask again about that same value.

`claude_env` values may now be written as `${NAME}`: the kit fills them from secrets.env when it starts a run, so an
OTLP header or a gateway key can leave config.yaml.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

from . import secretscan

CARD_PREFIX = "kit-cfgsecret-"
_KEY = re.compile(r"(?i)(token|secret|password|passwd|api[_-]?key|apikey|bearer|authorization|private[_-]?key|client[_-]?secret)$")
_NOT_A_SECRET_KEY = re.compile(r"(?i)(_env|_file|_path|_name|_header_name|_var|_url|env)$")
_LINE = re.compile(r"^(\s*)(?:-\s+)?([A-Za-z0-9_.\-]+)\s*:\s*(.*?)\s*$")
_PLACEHOLDER = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
_INLINE_SECRET = re.compile(r"(?i)(?:bearer\s+|authorization=bearer\s*|(?:api[_-]?key|token|password)=)([A-Za-z0-9._~+/=\-]{12,})")
PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _strip(v: str) -> str:
    v = v.split(" #", 1)[0].strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    return v.strip()


def _looks_secret(key: str, value: str) -> str:
    """'' or why the value looks like a secret (never the value itself)."""
    if not value or value in ("~", "null", "''", '""', "{}", "[]") or _PLACEHOLDER.match(value):
        return ""
    kinds = secretscan.find(value)
    if kinds:
        return kinds[0]
    if _INLINE_SECRET.search(value):
        return "a bearer token or key in a header"
    if _KEY.search(key) and not _NOT_A_SECRET_KEY.search(key):
        if _ENV_NAME.match(value) or len(value) < 12 or " " in value or value.lower() in ("true", "false"):
            return ""   # names a variable, or is a word, not a secret
        return f"a value under `{key}`"
    return ""


def find(workdir: Path) -> list[dict]:
    """[{line, key, path, why, fp}] for config.yaml. `fp` is a short hash of key + value, so an answered card isn't
    raised again for the same secret and a changed secret asks again. Values are never returned."""
    p = Path(workdir) / ".agentickit" / "config.yaml"
    try:
        lines = p.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return []
    out, stack = [], []   # stack of (indent, key) for the dotted path
    for i, ln in enumerate(lines, start=1):
        if not ln.strip() or ln.lstrip().startswith("#") or secretscan.ALLOW in ln:
            continue
        m = _LINE.match(ln)
        if not m:
            continue
        ind, key, val = len(m.group(1)), m.group(2), _strip(m.group(3))
        while stack and stack[-1][0] >= ind:
            stack.pop()
        if not val:
            stack.append((ind, key))
            continue
        why = _looks_secret(key, val)
        if why:
            path = ".".join([k for _, k in stack] + [key])
            fp = hashlib.sha256((path + "\n" + val).encode("utf-8")).hexdigest()[:12]
            out.append({"line": i, "key": key, "path": path, "why": why, "fp": fp})
    return out


def committed(workdir: Path) -> bool:
    try:
        return _bounded(["git", "-C", str(workdir), "ls-files", "--error-unmatch", ".agentickit/config.yaml"],
                              capture_output=True, timeout=15).returncode == 0
    except Exception:
        return False


def card(workdir: Path, f: dict, is_committed: bool | None = None) -> dict:
    """The NEEDS YOU card (hook.permission data) for one finding. Answering it records your choice; nothing is moved."""
    c = committed(workdir) if is_committed is None else is_committed
    name = re.sub(r"[^A-Z0-9_]", "_", f["key"].upper()).strip("_") or "SECRET"
    in_env = f["path"].startswith("claude_env.")
    how = (f"put it in .agentickit/secrets.env as {name}=… and write `{f['key']}: ${{{name}}}` in config.yaml "
           "(the kit fills it in when it starts a run)") if in_env else \
          ("put it in .agentickit/secrets.env and point the setting at that name — settings that take a secret have an "
           "`…_env` field for it (for example `models.auth_token_env`)")
    q = (f"config.yaml line {f['line']} holds what looks like a secret ({f['why']}, at `{f['path']}`). "
         + ("config.yaml is COMMITTED to git, so it is in your history: rotate it. " if c else
            "It isn't committed, but agents, logs and backups can read config.yaml. ")
         + f"Move it: {how}. The kit won't move it for you.")
    return {"id": CARD_PREFIX + f["fp"], "ticket": "", "question": q, "source": "config", "options": ["I'll move it", "keep it here"],
            "file": ".agentickit/config.yaml", "found": f"line {f['line']} · {f['path']}"}


def _seen_path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "cfgsecrets-seen.json"


def new_findings(workdir: Path) -> list[dict]:
    """Findings not raised before (one card per secret, ever — until the value changes)."""
    try:
        seen = set(json.loads(_seen_path(workdir).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        seen = set()
    return [f for f in find(workdir) if f["fp"] not in seen]


def mark_raised(workdir: Path, fps: list[str]) -> None:
    p = _seen_path(workdir)
    try:
        seen = list(json.loads(p.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        seen = []
    seen = list(dict.fromkeys(seen + list(fps)))[-200:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(seen), encoding="utf-8")


def fill(value: str, secrets: dict) -> str:
    """`${NAME}` in a claude_env value → that secret from secrets.env ('' when it isn't there)."""
    return PLACEHOLDER.sub(lambda m: str(secrets.get(m.group(1), "")), str(value))
