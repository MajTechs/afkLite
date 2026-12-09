#!/usr/bin/env python3
"""AgenticKit post-edit check hook (UPGRADES §56.9) — PostToolUse for Edit / Write / NotebookEdit.

No-op without AGENTICKIT_TASK_ID. When the edited path matches a configured glob, runs that
glob's fast command(s) (e.g. a syntax-only compile with warnings-as-errors) and, on failure,
returns the errors to the model as context (exit 2). Everything else passes (exit 0).

Config `.agentickit/config.yaml`:
  post_edit:
    - glob: 'include/mw/**'
      cmd: 'clang --syntax-only -xc++ -Werror {file}'
Generic: a glob -> command map, `{file}` substituted. Keep commands fast (seconds).
"""
import json
import os
import subprocess
import sys
import fnmatch


def _load_post_edit(root):
    try:
        import yaml
        cfg = yaml.safe_load(open(os.path.join(root, ".agentickit", "config.yaml"), encoding="utf-8")) or {}
        pe = cfg.get("post_edit") or []
        return pe if isinstance(pe, list) else []
    except Exception:
        return []


def _glob_match(path, glob):
    p = path.replace("\\", "/")
    g = glob.replace("\\", "/")
    # ** crosses directories; fall back to fnmatch for the simple cases
    if "**" in g:
        import re
        rx = "^" + re.escape(g).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*") + "$"
        return re.search(rx, p) is not None
    return fnmatch.fnmatch(p, g) or fnmatch.fnmatch(os.path.basename(p), g)


def main() -> int:
    if not os.environ.get("AGENTICKIT_TASK_ID"):
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    root = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
    ti = payload.get("tool_input") or {}
    path = ti.get("file_path") or ti.get("notebook_path") or ""
    if not path:
        return 0
    entries = _load_post_edit(root)
    problems = []
    for e in entries:
        if not isinstance(e, dict) or not e.get("glob") or not e.get("cmd"):
            continue
        if not _glob_match(path, e["glob"]):
            continue
        cmd = e["cmd"].replace("{file}", path)
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)
        except Exception as ex:
            continue  # a broken check never blocks the edit
        if r.returncode != 0:
            tail = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()[-20:]
            problems.append(f"[{e['glob']}] {cmd}\n" + "\n".join(tail))
    if problems:
        sys.stderr.write("post-edit check found problems in " + path + ":\n" + "\n\n".join(problems) + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
