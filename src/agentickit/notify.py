"""v0.30 notifications: the daemon tells you when something needs you, with or without a dashboard open.

Two channels, each switchable in Settings → Notifications:

  desktop   the daemon itself raises an OS notification (Windows toast through Windows PowerShell,
            macOS `osascript`, Linux `notify-send`). Works with every dashboard tab closed. No new
            dependencies; title and text reach the OS as arguments / environment, never as code.
  browser   an open dashboard / reactor / brain tab shows a browser notification and plays a cue
            (dashboard JS, reads /api/notify). When desktop pop-ups are on and the tab is on this
            machine, the tab only plays the cue, so you never get the same alert twice.

Events (`notify.events`): question (NEEDS HUMAN or a permission prompt), gate (a merge waits for
approval), stuck, failed, alert (fail-safe switch, kill switch), budget (plan window or run budget),
merged. The same (event, ticket) is sent at most once per `notify.dedupe_s` seconds.
"""
from __future__ import annotations

import asyncio
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

EVENTS = ("question", "gate", "stuck", "failed", "alert", "budget", "merged")
DEFAULTS = {"desktop": True, "browser": True, "events": list(EVENTS), "dedupe_s": 60}

# event type value -> notify kind
KINDS = {
    "needs_human.raised": "question", "hook.permission": "question",
    "handoff.requested": "gate", "merge.fallback": "gate",
    "run.stuck": "stuck", "task.failed": "failed", "queue.stalled": "stuck",
    "failsafe.switched": "alert", "killswitch.fired": "alert", "security.triggered": "alert",
    "budget.exceeded": "budget", "plan.alert": "budget",
    "merge.completed": "merged",
}


def settings(workdir: Path) -> dict:
    try:
        from .config_file import load_config
        c = dict((load_config(workdir) or {}).get("notify") or {})
    except Exception:
        c = {}
    out = dict(DEFAULTS); out.update({k: v for k, v in c.items() if v is not None})
    ev = out.get("events")
    if isinstance(ev, str):
        ev = [x.strip() for x in ev.split(",")]
    out["events"] = [x for x in (ev or []) if x in EVENTS]
    out["desktop"] = bool(out.get("desktop")); out["browser"] = bool(out.get("browser"))
    try:
        out["dedupe_s"] = max(0, int(out.get("dedupe_s") or 0))
    except (TypeError, ValueError):
        out["dedupe_s"] = 60
    return out


def _short(s, n: int = 160) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def message(etype: str, data: dict, task_id: str = "", title_of=None, full: bool = False) -> tuple[str, str, str, str] | None:
    """(kind, ticket, title, body) for an event worth telling you about, else None. v0.75.1: full=True (the alerts
    inbox) keeps the whole text; the desktop pop-up stays short."""
    def sh(x, n: int = 160) -> str:
        return " ".join(str(x or "").split())[:4000] if full and n > 40 else _short(x, n)
    kind = KINDS.get(etype)
    if not kind:
        return None
    d = data or {}
    if etype == "handoff.requested" and d.get("mode") != "gate":
        return None
    if etype == "plan.alert" and str(d.get("level", "")).lower() in ("resumed", "reset", "ok", ""):
        return None
    if etype == "run.stuck" and d.get("mode") == "warn":
        return None
    if etype == "merge.completed":   # v0.80.1: a merge that did not land is reported as failed, never as merged
        from .mergeinfo import merge_landed, merge_error
        if not merge_landed(d):
            kind = "failed"
            d = dict(d, error="the merge did not land" + (f": {merge_error(d)[:200]}" if merge_error(d) else ""))
    if etype == "security.triggered":   # v0.51: only the AI-CLI launch alarm pops up; the rest stays on the timeline
        if d.get("kind") != "launch":
            return None
        return "alert", "", "AgenticKit security alert", sh(d.get("text") or "an AI CLI started with its safety off")
    if etype == "queue.stalled":   # v0.80.15: one alert for a stopped queue — the cause in the title, the next step in the body
        mins = int(d.get("minutes") or 0)
        t = (f"{mins // 60} h {mins % 60} min" if mins >= 60 else f"{mins} min")
        body = " ".join(x for x in (str(d.get("text") or ""), "Next: " + str(d.get("next") or ""), " ".join(d.get("also") or [])) if x.strip())
        return "stuck", "", ("Still stopped" if d.get("reminder") else "Stopped") + f" {t}: {d.get('title') or 'nothing is running'}", sh(body, 400)
    ticket = str(d.get("ticket") or "")
    if not ticket and title_of and task_id and task_id not in ("gate", "plan", "queue", "failsafe", "killswitch", "needs-human"):
        try:
            ticket = sh(title_of(task_id) or "", 40)
        except Exception:
            ticket = ""
    who = ticket or "AgenticKit"
    if kind == "question":
        return kind, ticket, f"{who} needs you", sh(d.get("question") or d.get("detail") or d.get("tool") or "a run is waiting for your answer")
    if kind == "gate":
        return kind, ticket, f"{who}: merge waiting for approval", sh("checks done — approve or reject in the dashboard" if etype == "handoff.requested" else f"auto-merge fell back to you: {', '.join(map(str, d.get('reasons') or [])) or 'see the gate'}")
    if kind == "stuck":
        return kind, ticket, f"{who} is stuck", sh(d.get("reason") or "no progress")
    if kind == "failed":
        return kind, ticket, f"{who} failed", sh(d.get("error") or d.get("reason") or "the run ended with an error")
    if kind == "alert":
        return kind, ticket, "AgenticKit alert", sh(d.get("text") or d.get("reason") or ("kill switch fired" if etype == "killswitch.fired" else "fail-safe switched endpoints"))
    if kind == "budget":
        return kind, ticket, "AgenticKit budget", sh(d.get("text") or (f"{d.get('window', 'plan')} at {d.get('pct', '?')}%" if d.get("pct") is not None else "a budget limit was reached"))
    if kind == "merged":
        return kind, ticket, f"{who} merged", sh(d.get("message") or d.get("summary") or "landed on the integration branch")
    return None


_PS = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$t = [Security.SecurityElement]::Escape($env:AFK_NT); $b = [Security.SecurityElement]::Escape($env:AFK_NB); $u = [Security.SecurityElement]::Escape($env:AFK_NU)
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml("<toast activationType='protocol' launch='$u'><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def desktop_argv(title: str, body: str, url: str = "", system: str | None = None, which=shutil.which) -> tuple[list[str], dict] | None:
    """The command (and extra env) that raises an OS notification on this platform, or None."""
    system = system or platform.system()
    if system == "Windows":
        exe = which("powershell") or which("powershell.exe")
        if not exe:
            return None
        return [exe, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _PS], {"AFK_NT": title, "AFK_NB": body, "AFK_NU": url or ""}
    if system == "Darwin":
        exe = which("osascript")
        if not exe:
            return None
        return [exe, "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run", title, body], {}
    exe = which("notify-send")
    if not exe:
        return None
    return [exe, "--app-name=AgenticKit", title, body], {}


def send_desktop(title: str, body: str, url: str = "") -> bool:
    got = desktop_argv(title, body, url)
    if not got:
        return False
    argv, extra = got
    env = dict(os.environ); env.update(extra)
    kw = {}
    if platform.system() == "Windows":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False, **kw)
        return True
    except Exception:
        return False


class Notifier:
    """Turns events into desktop notifications, honouring the settings and the dedupe window."""

    def __init__(self, workdir: Path, url: str = "", send=send_desktop, title_of=None, clock=time.monotonic):
        self.workdir = Path(workdir); self.url = url; self.send = send; self.title_of = title_of; self.clock = clock
        self._last: dict[tuple[str, str], float] = {}

    def handle(self, etype: str, data: dict, task_id: str = "") -> bool:
        s = settings(self.workdir)
        if not s["desktop"]:
            return False
        m = message(etype, data, task_id, self.title_of)
        if not m:
            return False
        kind, ticket, title, body = m
        if kind not in s["events"]:
            return False
        key, now = (kind, ticket or task_id), self.clock()
        if s["dedupe_s"] and now - self._last.get(key, -1e9) < s["dedupe_s"]:
            return False
        self._last[key] = now
        return bool(self.send(title, body, self.url))


async def notify_loop(log, workdir: Path, url: str = "") -> None:
    """Daemon task: subscribe to the event log and raise desktop notifications for the daemon's lifetime."""
    def title_of(tid):
        t = log.get_task(tid)
        return getattr(t, "title", "") if t else ""
    n = Notifier(workdir, url, title_of=title_of)
    while True:
        try:
            async for e in log.subscribe():
                try:   # v0.59: an event that settles alerts (a merge, a rejection, a run that ended) clears them
                    from . import alerts as _al
                    if e.type.value in _al.SETTLES:
                        await asyncio.to_thread(_al.settle_event, workdir, e.type.value, e.data or {}, e.task_id or "")
                except Exception as ex:
                    print(f"[alerts] settle skipped: {ex}")
                if e.type.value not in KINDS:
                    continue
                try:   # v0.57.1: every alert also goes to the inbox, whatever the notification settings
                    from . import alerts as _al
                    await asyncio.to_thread(_al.from_event, workdir, e.type.value, e.data or {}, e.task_id or "", title_of)
                except Exception as ex:
                    print(f"[alerts] not kept: {ex}")
                try:
                    await asyncio.to_thread(n.handle, e.type.value, e.data or {}, e.task_id or "")
                except Exception as ex:
                    print(f"[notify] skipped {e.type.value}: {ex}")
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            print(f"[notify] subscription error, re-subscribing: {ex}")
            await asyncio.sleep(1)
