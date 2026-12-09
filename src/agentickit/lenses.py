"""v0.28 language lenses: per-language review checklists and coder rules, used only where the language is touched.

A lens is a short markdown file (`## Review`, `## Coder rules`) per language — the kit ships 13 in
claude_templates/lenses/; a project can override one by putting its own at `.agentickit/lenses/<lang>.md`.

  review   the kit pipeline adds one review session per language present in the ticket's DIFF (most
           changed lines first, `pipeline.language_lenses` max) — it runs on the reviewer definition with the
           same cached brief + review pack as the other lenses, so it reads the prefix instead of re-writing it.
  coder    the coder's brief gets the rules of the repo's main languages (by tracked files), short.
Languages that aren't touched are never loaded; nothing is installed as an agent.
"""
from __future__ import annotations

import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from collections import Counter
from pathlib import Path

EXT = {".py": "python", ".pyi": "python", ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
       ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".go": "go", ".rs": "rust",
       ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".cs": "csharp", ".dart": "dart", ".c": "cpp", ".cc": "cpp",
       ".cpp": "cpp", ".cxx": "cpp", ".h": "cpp", ".hpp": "cpp", ".rb": "ruby", ".swift": "swift", ".php": "php"}


def _git(cwd: Path, *args) -> str:
    try:
        return _bounded(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=30).stdout
    except Exception:
        return ""


def lang_of(path: str) -> str:
    return EXT.get(Path(path).suffix.lower(), "")


def langs_in_diff(cwd: Path, base: str, head: str) -> list[str]:
    """Languages touched by `base..head`, most changed lines first (kit-owned paths ignored)."""
    c: Counter = Counter()
    for ln in _git(cwd, "diff", "--numstat", f"{base}..{head}").splitlines():
        parts = ln.split("\t")
        if len(parts) != 3 or parts[2].startswith((".brain/", ".agentickit")):
            continue
        lang = lang_of(parts[2])
        if lang:
            add = int(parts[0]) if parts[0].isdigit() else 1
            rem = int(parts[1]) if parts[1].isdigit() else 0
            c[lang] += add + rem
    return [k for k, _ in c.most_common()]


def repo_langs(cwd: Path, limit: int = 2) -> list[str]:
    """The repo's main languages by tracked file count (ignores languages under 10 % of the code files)."""
    c: Counter = Counter(lang_of(p) for p in _git(cwd, "ls-files").splitlines())
    c.pop("", None)
    total = sum(c.values()) or 1
    return [k for k, n in c.most_common(limit) if n / total >= 0.10]


def _path(workdir: Path, lang: str) -> Path | None:
    if not re.match(r"^[a-z]+$", lang or ""):
        return None
    own = Path(workdir) / ".agentickit" / "lenses" / f"{lang}.md"
    if own.exists():
        return own
    from .paths import templates_dir
    p = templates_dir() / "lenses" / f"{lang}.md"
    return p if p.exists() else None


def section(workdir: Path, lang: str, name: str) -> str:
    """The `## Review` or `## Coder rules` section of a language's lens ('' when there is none)."""
    p = _path(workdir, lang)
    if p is None:
        return ""
    text = p.read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"^## {re.escape(name)}\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return (m.group(1).strip() if m else "")[:2500]


def available(workdir: Path) -> list[str]:
    from .paths import templates_dir
    names = {p.stem for p in (templates_dir() / "lenses").glob("*.md")}
    names |= {p.stem for p in (Path(workdir) / ".agentickit" / "lenses").glob("*.md")}
    return sorted(names)
