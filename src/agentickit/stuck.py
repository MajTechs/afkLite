"""Stuck / no-progress detector (UPGRADES §46) — replaces the §18 loop guard.

Per run, fed by the stream handler (tool calls, results, assistant messages) plus a 60 s
watchdog (`AGENTICKIT_WATCHDOG_S`). Trips on degenerate repetition or a long stretch with no
real progress; `mode: handoff` (default) raises _StuckDetected so the run ends HANDOFF,
`mode: warn` emits one warning per reason and lets the run continue.

Progress (restarts the no-progress clock AND every repeat counter):
  - an Edit/Write/NotebookEdit tool call
  - a Bash/PowerShell command containing `git ... commit`
  - a change in parsed test status on a build/test command (report.build_regex)
  - a done-gate decision (§43)
An idle / thinking run (no tool call since the last progress) is never "stuck".
"""
from __future__ import annotations

import hashlib
import json
import re
import time

DEFAULTS = {
    "same_action_result": 4,
    "same_action_error": 3,
    "monologue_turns": 3,
    "alternation": 6,
    "no_progress_minutes": 45.0,
    "streak_max": 8,
    "total_max": {"Grep": 15, "Glob": 15, "Read": 40},
    "mode": "handoff",
}
DEFAULT_BUILD_REGEX = r"(cmake|ctest|ninja|make|msbuild|clang|gcc|g\+\+|pytest|npm|pnpm|yarn|cargo|go test|dotnet|gradle|xcodebuild)"
_TEST_STATUS_RE = re.compile(r"(\d+%\s+tests passed|\d+\s+tests? failed|\bFAILED\b|\bpassed\b)", re.I)


class _StuckDetected(Exception):
    """Raised in handoff mode when a pattern trips. Carries the reason."""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _sig(tool: str, tin) -> str:
    return tool + ":" + json.dumps(tin, sort_keys=True, default=str)


def _sha(text: str) -> str:
    return hashlib.sha1((text or "")[:2000].encode("utf-8", "replace")).hexdigest()


class StuckDetector:
    def __init__(self, settings: dict | None = None, build_regex: str | None = None):
        s = {**DEFAULTS, **(settings or {})}
        self.cfg = s
        self.mode = s.get("mode", "handoff")
        self.build_re = re.compile(build_regex or DEFAULT_BUILD_REGEX, re.I)
        # repeat state
        self.last_sig: str | None = None
        self.streak = 0
        self.counts: dict[str, int] = {}
        self.last_result_sha: dict[str, str] = {}   # sig -> last result sha
        self.same_result_n: dict[str, int] = {}
        self.same_error_n: dict[str, int] = {}
        self.recent_sigs: list[str] = []            # last 12 call signatures (alternation)
        self.monologue = 0
        self._seen_msgs: set[str] = set()
        # progress / clock
        self.started = time.time()
        self.last_progress = time.time()
        self.tools_since_progress = 0
        self.last_test_status: str | None = None
        self.finishing = False
        self.warned: set[str] = set()   # reasons already warned (warn mode)

    # --- config helpers ---
    def _on(self, key: str) -> bool:
        return bool(self.cfg.get(key))

    # --- feed ---

    def note_progress(self, _kind: str = "") -> None:
        """Reset the clock and every repeat counter."""
        self.last_progress = time.time()
        self.tools_since_progress = 0
        self.last_sig = None
        self.streak = 0
        self.counts.clear()
        self.last_result_sha.clear()
        self.same_result_n.clear()
        self.same_error_n.clear()
        self.recent_sigs.clear()

    def set_finishing(self, on: bool) -> None:
        """The clock/patterns go quiet once a RESULT block or the result envelope arrived,
        so the Stop hook / smoke check never gets the run killed under it (§46 determinism)."""
        self.finishing = on

    def on_assistant_message(self, mid: str, has_tool_use: bool) -> str | None:
        """A text-only assistant message is one monologue turn (counted once per id).
        A message that also carries a tool_use resets the counter."""
        if has_tool_use:
            self.monologue = 0
            return None
        if mid in self._seen_msgs:
            return None
        self._seen_msgs.add(mid)
        self.monologue += 1
        cap = self.cfg.get("monologue_turns", 0)
        if cap and self.monologue >= cap and not self.finishing:
            return self._trip(f"monologue {self.monologue} turns without acting", "monologue")
        return None

    def on_tool_use(self, tool: str, tin: dict) -> str | None:
        """streak_max / total_max / alternation; also marks progress for edits & commits."""
        self.finishing = False
        self.monologue = 0
        self.tools_since_progress += 1
        # progress: edit tools, or a git commit
        if tool in ("Edit", "Write", "NotebookEdit"):
            self.note_progress("edit")
            return None
        if tool in ("Bash", "PowerShell"):
            cmd = str((tin or {}).get("command") or "")
            if re.search(r"\bgit\b.*\bcommit\b", cmd):
                self.note_progress("commit")
                return None
        sig = _sig(tool, tin)
        self.streak = self.streak + 1 if sig == self.last_sig else 1
        self.last_sig = sig
        n = self.counts[sig] = self.counts.get(sig, 0) + 1
        self.recent_sigs.append(sig)
        if len(self.recent_sigs) > 12:
            self.recent_sigs = self.recent_sigs[-12:]
        if self.finishing:
            return None
        sm = self.cfg.get("streak_max", 0)
        if sm and self.streak >= sm:
            return self._trip(f"{tool} repeated {self.streak}x in a row: {_short(tin)}", "streak")
        cap = (self.cfg.get("total_max") or {}).get(tool)
        if cap and n >= cap:
            return self._trip(f"{tool} issued {n}x with identical input: {_short(tin)}", "total")
        a = self._alternation()
        if a:
            return a
        return None

    def on_tool_result(self, tool: str, tin: dict, content: str, is_error: bool) -> str | None:
        """same_action_result / same_action_error; test-status change = progress."""
        sig = _sig(tool, tin)
        if is_error and benign_error(tool, tin, content):   # v0.80.43 not an error: count it as an ordinary result
            is_error = False
            content = _CWD_GHOST.sub("", content or "")
        if is_error:
            if self.cfg.get("same_action_result"):  # reset the no-error counter path
                pass
            n = self.same_error_n[sig] = self.same_error_n.get(sig, 0) + 1
            cap = self.cfg.get("same_action_error", 0)
            if cap and n >= cap and not self.finishing:
                return self._trip(f"same action and error {n}x: {tool} {_short(tin)}", "same_error")
            return None
        sha = _sha(content)
        prev = self.last_result_sha.get(sig)
        if prev == sha:
            n = self.same_result_n[sig] = self.same_result_n.get(sig, 0) + 1
        else:
            self.same_result_n[sig] = n = 1
        self.last_result_sha[sig] = sha
        cap = self.cfg.get("same_action_result", 0)
        if cap and n >= cap and not self.finishing:
            return self._trip(f"same action and result {n}x: {tool} {_short(tin)}", "same_result")
        # progress: a change in parsed test status on a build/test command
        if tool in ("Bash", "PowerShell"):
            cmd = str((tin or {}).get("command") or "") + " " + str((tin or {}).get("description") or "")
            if self.build_re.search(cmd):
                m = _TEST_STATUS_RE.search(content or "")
                if m:
                    status = m.group(1).lower()
                    if status != self.last_test_status:
                        self.last_test_status = status
                        self.note_progress("test-status")
        return None

    def watchdog(self) -> str | None:
        """Called ~every 60 s. no_progress_minutes while tools ran and not finishing."""
        if self.finishing:
            return None
        mins = float(self.cfg.get("no_progress_minutes") or 0)
        if not mins:
            return None
        if self.tools_since_progress <= 0:
            return None   # idle/thinking run is never stuck
        idle = (time.time() - self.last_progress) / 60.0
        if idle >= mins:
            return self._trip(
                f"no progress for {int(mins)} min (no commit, edit or test-status change "
                f"while {self.tools_since_progress} tool calls ran)", "no_progress")
        return None

    # --- internals ---

    def _alternation(self) -> str | None:
        cap = self.cfg.get("alternation", 0)
        if not cap or len(self.recent_sigs) < cap * 2:
            return None
        window = self.recent_sigs[-min(12, cap * 2):]
        distinct = set(window)
        if len(distinct) != 2:
            return None
        # strictly alternating: window[i] != window[i+1] everywhere
        if all(window[i] != window[i + 1] for i in range(len(window) - 1)):
            a, b = list(distinct)
            at = a.split(":", 1)[0]
            bt = b.split(":", 1)[0]
            return self._trip(f"A/B alternation {cap}x: {at} <-> {bt}", "alternation")
        return None

    def _trip(self, reason: str, cls: str = "") -> str | None:
        """In handoff mode raise; in warn mode return the reason the first time per class."""
        key = cls or reason
        if self.mode == "warn":
            if key in self.warned:
                return None
            self.warned.add(key)
            return reason
        raise _StuckDetected(reason)


# v0.80.43 tool "errors" that aren't (seen live: 500+ in 4 days on Windows, every one counted as run trouble):
# Claude Code's Bash wrapper failing to read back its cwd file after the command itself worked, and the exit 1 of a
# read-only search that found nothing / a diff that found changes — with output, they are results.
_CWD_GHOST = re.compile(r"^.*claude-[0-9a-f]+-cwd: No such file or directory\s*$", re.M | re.I)
_SEARCH = re.compile(r"^\s*(?:git\s+(?:-C\s+\S+\s+)?(?:diff|grep|log|show|ls-files)|grep|egrep|fgrep|rg|ag|findstr|"
                     r"Select-String|head|tail|cat|ls|find|test|\[)\b", re.I)


CWD_NOTE = ("Ignore the `claude-…-cwd: No such file or directory` line and its exit code 1: Claude Code's Bash could not "
            "read back its working-directory file on Windows after the command had run. The output above is the command's "
            "real result — don't run it again because of that line.")


def strip_cwd_ghost(tr):
    """v0.80.58 the Bash result without Claude Code's cwd-file line (and the "Exit code 1" it causes) — None when there's
    nothing to strip or nothing would be left. Seen on a tester's install: ~12 % of all Bash results in a week; agents
    re-ran commands (long builds too) because of the exit code."""
    def clean(t: str) -> str:
        if not _CWD_GHOST.search(t or ""):
            return t
        t = _CWD_GHOST.sub("", t)
        return re.sub(r"^\s*Exit code 1\s*$", "", t, count=1, flags=re.M).strip("\n")
    if isinstance(tr, dict):
        txt = "\n".join(str(tr.get(k) or "") for k in ("stdout", "stderr"))
        if not _CWD_GHOST.search(txt):
            return None
        out = {**tr, "stdout": clean(str(tr.get("stdout") or "")), "stderr": clean(str(tr.get("stderr") or ""))}
        return out if (out["stdout"] or out["stderr"]).strip() else None
    if isinstance(tr, str) and _CWD_GHOST.search(tr):
        c = clean(tr)
        return c if c.strip() else None
    return None


def benign_error(tool: str, tin: dict, content: str) -> bool:
    if tool not in ("Bash", "PowerShell"):
        return False
    text = content or ""
    if _CWD_GHOST.search(text):
        rest = _CWD_GHOST.sub("", text).replace("Exit code 1", "").strip()
        return bool(rest)
    cmd = str((tin or {}).get("command") or "")
    first = re.split(r"\s*(?:\||&&|;)\s*", cmd.strip())[0]
    return bool(_SEARCH.match(first)) and re.search(r"exit code 1\b", text, re.I) is not None and \
        not re.search(r"exit code (?!1\b)\d+", text, re.I)


def _short(x, limit: int = 120) -> str:
    s = x if isinstance(x, str) else json.dumps(x, default=str)
    return s if len(s) <= limit else s[:limit] + "…"
