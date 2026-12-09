"""Ticket-import services (see ext.py)."""
from __future__ import annotations

FEATURE = "intake"


def _merged(w, ticket, commit, cost):
    from ...intake import on_merged
    return on_merged(w, ticket, commit, cost)


def _cli(main):
    import sys
    import click
    import httpx
    from rich.console import Console
    from ...cli import DEFAULT_URL
    console = Console()

    @main.command(name="intake")
    @click.argument("ref")
    @click.option("--start", "start_now", is_flag=True, help="add and start now (no prompt)")
    @click.option("--backlog", "to_backlog", is_flag=True, help="add to the backlog (no prompt)")
    @click.option("--url", default=DEFAULT_URL)
    def intake_cmd(ref: str, start_now: bool, to_backlog: bool, url: str) -> None:
        """A GitHub issue (123, gh#123, owner/repo#123 or its URL) becomes a ticket: preview, then backlog or start now."""
        from ... import ext as _ext
        from pathlib import Path as _P
        _ext.require(_P.cwd(), FEATURE)
        try:
            r = httpx.post(f"{url}/api/intake/preview", json={"ref": ref}, timeout=90.0)
        except httpx.HTTPError:
            console.print("[red]the daemon is not running here — start it with `afk up`[/]"); sys.exit(1)
        if r.status_code != 200:
            console.print(f"[red]{r.json().get('detail', r.text)}[/]"); sys.exit(1)
        d = r.json()
        console.print(f"[bold]#{d['number']}[/] {d['title']}  [dim]{d['url']} · {d['state']} · by {d['author']}[/]")
        for ln in d["detail"]:
            console.print(f"  {ln}")
        if d["findings"]:
            console.print(f"[yellow]quarantine: {d['verdict']}[/] — " + ", ".join(sorted({f['rule'] for f in d['findings']})))
        choice = "s" if start_now else "b" if to_backlog else ""
        if not choice:
            choice = click.prompt("add to [b]acklog, [s]tart now, or [c]ancel", type=click.Choice(["b", "s", "c"]), default="b")
        if choice == "c":
            return
        r = httpx.post(f"{url}/api/intake/create", json={"ref": ref, "start": choice == "s"}, timeout=90.0)
        if r.status_code != 200:
            console.print(f"[red]{r.json().get('detail', r.text)}[/]"); sys.exit(1)
        o = r.json()
        console.print(f"[green]{o['id']}[/] added" + (" and started" if o.get("task") else "")
                      + (f" — [yellow]{o['start_error']}[/]" if o.get("start_error") else ""))


def _mcp_tools():
    from ...mcp_server import _obj, S, B

    def t_import(a, c):
        r = c.api("POST", "/api/intake/create", json={"ref": a["ref"], "start": bool(a.get("start"))})
        if isinstance(r, dict) and r.get("task"):
            c.notes["task_id"] = r["task"].get("id")
        return r

    return {
        "import_issue": (t_import, "Turn a GitHub issue (123, owner/repo#123 or URL) into a ticket; start=true starts it (paid). Hostile-looking issues are never started.",
                         _obj({"ref": S, "start": B}, ["ref"]), {"paid?start"}),
    }


SERVICES = {"issues.merged": _merged}
CLI = [_cli]
MCP = [_mcp_tools]


# Settings → fields this feature owns: (the core field it follows, the field)
SETTINGS = [
    ("qa.video",
     dict(path="intake.comment_on_merge", tab="checks", kind="bool", default=True, label="Comment on the GitHub issue when its ticket lands",
          hint="One comment (ticket, merge commit, cost); the issue stays open for you to close.")),
]

# config.yaml defaults this feature owns (config_file merges them)
DEFAULTS = {
    "intake": {
        # v0.36 GitHub issue intake (`afk intake gh#123`, + new task → from GitHub issue)
        "comment_on_merge": True,         # one comment on the issue when its ticket lands; the issue is left open
    },
}
