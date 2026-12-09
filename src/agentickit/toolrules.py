"""v0.80.47 (BUGS-T12) the kit-wide tool rules every run's brief carries (manager, pipeline stages, other tools).

The 18 Nov scan of four projects' logs found the same tool mistakes everywhere, each project learning them on its own:
heredoc file writes failing on Windows shells (24 tickets), kill-by-name refused then retried (20), Bash calls killed at
the 10-minute timeout by loops of short sleeps (13). Kept short: it is in every brief.
"""
from __future__ import annotations

TEXT = """## Tool rules (every stage)
- Write files with the Write / Edit tools — not a heredoc or `echo >` (they break on Windows shells).
- Stop only a process you started, by its PID (`cmd > out.log 2>&1 & pid=$!` … `kill $pid`). Never by name (`taskkill /IM`, `pkill`): that can kill the kit.
- Long jobs: run in the background with output to a file, then wait in one call: `"$AGENTICKIT_PY" -m agentickit wait --file <log> --until 'DONE|Error'` (up to 9 min; exit 3 = still running). Never poll with `sleep`.
- Look at a screenshot once and note what you see.
- Scratch output and screenshots go in `.agentickit-scratch/` in your worktree."""


def text() -> str:
    return TEXT
