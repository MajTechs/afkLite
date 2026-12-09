"""Regenerate the generated tail of CONFIG.md from settings_schema.FIELDS + config_file.DEFAULTS.

    python tools/gen_config_ref.py            # rewrites CONFIG.md in place
    python tools/gen_config_ref.py --check    # exit 1 when CONFIG.md is stale (CI)

Everything above the marker line is hand-written and kept; everything below is replaced.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agentickit import __version__                      # noqa: E402
from agentickit.settings_schema import FIELDS, TABS     # noqa: E402

MARK = "<!-- generated: every knob, from settings_schema.py — edit the schema, then run tools/gen_config_ref.py -->"


def render() -> str:
    out = [MARK, "", "## Every knob (generated)", "",
           "Path = the key in `.agentickit/config.yaml` (dotted). All of these are editable live in the dashboard "
           "⚙ Settings; most apply on the next run without a daemon restart.", ""]
    for tab_id, title, intro in TABS:
        rows = [f for f in FIELDS if f.get("tab") == tab_id]
        if not rows:
            continue
        out += [f"### {title}", "", f"_{intro}_", "", "| path | type | default | what it does |", "|---|---|---|---|"]
        for f in rows:
            kind = f.get("kind", "str")
            if kind == "select":
                kind = "one of " + " / ".join(f"`{c}`" for c in f.get("choices", []))
            d = f.get("default")
            d = "—" if d in (None, "", [], {}) else f"`{d}`"
            hint = (f.get("hint") or "").replace("|", "\\|").replace("\n", " ")
            out.append(f"| `{f['path']}` | {kind} | {d} | **{f.get('label', '')}** — {hint} |")
        out.append("")
    return "\n".join(out) + "\n"


def main() -> int:
    p = ROOT / "CONFIG.md"
    text = p.read_text(encoding="utf-8")
    head = text.split(MARK)[0].rstrip("\n") + "\n\n"
    # keep the title's version current
    lines = head.splitlines()
    if lines and lines[0].startswith("# AgenticKit — configuration reference"):
        lines[0] = f"# AgenticKit — configuration reference (v{__version__})"
        head = "\n".join(lines) + "\n\n"
    new = head + render()
    if "--check" in sys.argv:
        if new != text:
            print("CONFIG.md is stale — run: python tools/gen_config_ref.py")
            return 1
        print("CONFIG.md up to date")
        return 0
    p.write_text(new, encoding="utf-8")
    print(f"wrote {p} ({len(FIELDS)} knobs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
