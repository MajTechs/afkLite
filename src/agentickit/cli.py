"""afkLite CLI."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import os
import sys
import time
from importlib import resources
from pathlib import Path

import click

from . import legacy as _L
import httpx
from rich.console import Console
from rich.table import Table

from . import daemon

def _utf8_console() -> None:
    """Windows consoles default to cp1252 / cp437; the CLI prints ✓ ✗ → and the daemon logs carry the
    agents' own text. Make stdout/stderr UTF-8 (replacing what still can't be shown) so a status glyph
    never crashes `afk doctor` on a fresh machine. v0.75.1: and switch a Windows console itself to UTF-8 (code page
    65001) — UTF-8 written to a cp1252 / cp437 console showed as garbled characters (â€" for —)."""
    if os.name == "nt":
        try:
            import ctypes
            if sys.stdout and sys.stdout.isatty():
                ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and (stream.encoding or "").lower().replace("-", "") != "utf8" and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass



_HOOK_RUNPY = ('-c "import os,runpy;runpy.run_path(os.path.join(os.environ.get(\'CLAUDE_PROJECT_DIR\') or \'.\','
               '\'.claude\',\'hooks\',\'{name}\'),run_name=\'__main__\')"')


def hook_command(exe: str, name: str) -> str:
    """v0.80.27 one hook command every shell reads the same way. The script's folder comes from the CLAUDE_PROJECT_DIR
    environment variable, read by Python itself: `"$CLAUDE_PROJECT_DIR/…"` is a shell variable in bash but an (empty)
    PowerShell variable when another tool (Cursor) runs Claude Code's hooks through PowerShell — every hook then pointed
    at the drive root. The interpreter path is left unquoted when it has no spaces (a quoted path isn't a command in
    PowerShell)."""
    exe = exe if " " not in exe else f'"{exe}"'
    return f"{exe} " + _HOOK_RUNPY.format(name=name)


_KIT_HOOK_RE = re.compile(r"""\.claude[\\/]hooks[\\/]|'\.claude',\s*'hooks',\s*'""")


def _kit_hook_name(cmd: str) -> str:
    """The kit's own hook script a command runs (afk_gate.py …), '' for anything else (your own hooks)."""
    names = "|".join(("afk", _L.OLD_HOOK.rstrip("_")))
    m = re.search(r"(?:[\\/]|')((?:" + names + r")_\w+\.py)", cmd)
    if not m or not _KIT_HOOK_RE.search(cmd):
        return ""
    if not re.match(r'^\s*(?:python3?|"[^"]*python[^"]*"|\S*python(?:3|\.exe)?)\s', cmd):
        return ""
    return m.group(1)


def pin_hook_interpreter(settings_path: Path) -> int:
    """v0.22: the hook commands in .claude/settings.json said `python …`. There is no `python` on stock
    macOS or Ubuntu, the command exits 127, Claude Code treats that as a non-blocking hook error, and the
    merge gate / hygiene / done-gate silently never run. Point afkLite's own hook commands (only those)
    at this interpreter — v0.80.27 in the shell-neutral form (`hook_command`). Returns how many were rewritten."""
    try:
        txt = settings_path.read_text(encoding="utf-8")
        data = json.loads(txt)
    except Exception:
        return 0
    exe = Path(sys.executable).as_posix()
    n = 0
    for groups in (data.get("hooks") or {}).values():
        for g in groups or []:
            for h in g.get("hooks") or []:
                cmd = h.get("command") or ""
                name = _kit_hook_name(cmd)
                if name:
                    new = hook_command(exe, name)
                    if new != cmd:
                        h["command"] = new; n += 1
    if n:
        settings_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return n


_utf8_console()
console = Console()
def _project_url() -> str:
    """v0.80.5: the daemon of the project you are standing in. `afk status` in a project on port 7790 used to talk to
    7777 — another project. Order: $AGENTICKIT_URL, the live daemon whose folder is this one (or a parent), 7777."""
    env = os.environ.get("AGENTICKIT_URL", "").strip()
    if env:
        return env.rstrip("/")
    try:
        from . import registry as _rg
        here = Path.cwd().resolve()
        best = None
        for e in _rg.list_live(_rg.registry_path()):
            try:
                wd = Path(str(e.get("workdir") or "")).resolve()
            except OSError:
                continue
            if wd == here or wd in here.parents:
                if best is None or len(str(wd)) > len(str(best[0])):
                    best = (wd, int(e["port"]))
        if best:
            return f"http://127.0.0.1:{best[1]}"
    except Exception:
        pass
    return "http://127.0.0.1:7777"


DEFAULT_URL = _project_url()


class _SafeGroup(click.Group):
    """v0.75.1: a dashboard that is slow or not running gives one line, not a Python traceback."""
    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as e:
            what = "didn't answer in time" if isinstance(e, httpx.TimeoutException) else "isn't reachable"
            raise click.ClickException(f"the afkLite dashboard {what} ({type(e).__name__}) — is `afk up` running for this "
                                       "project? A long job may still be working: check the dashboard, then try again.")


@click.group(cls=_SafeGroup)
@click.version_option(__import__('agentickit').__version__, '--version', '-V', prog_name='afk', message='%(prog)s %(version)s')
@click.pass_context
def main(ctx) -> None:
    """afkLite - local multi-agent orchestrator."""
    from .localnet import direct_loopback as _dl
    _dl()   # v0.80.54 calls to this PC's dashboards never go through a proxy
    # v0.26: a project set up before the rename must be migrated before anything writes to it
    if ctx.invoked_subcommand not in (None, "migrate", "agents", "doctor", "daemons") and _L.needs_migration(Path.cwd()):
        what = f"the pre-afkLite folder {_L.OLD_DIR}/" if (Path.cwd() / _L.OLD_DIR).is_dir() else "hooks from an earlier afkLite build"
        raise click.ClickException(f"this project still uses {what}. "
                                   "Stop its daemon, then run `afk migrate` (or `afk agents sync`).")


@main.command()
@click.option("--dry-run", is_flag=True, help="Say what would change, change nothing.")
def migrate(dry_run: bool) -> None:
    """Move a project set up before the afkLite rename onto the new folder, hook and env names."""
    from .migrate import migrate as _mig
    r = _mig(Path.cwd(), dry_run=dry_run)
    for st in r["steps"]:
        console.print(f"[green]·[/] {st}")
    if not r["ok"]:
        raise click.ClickException(r["error"])
    if not dry_run and r["steps"] != ["nothing to migrate"]:
        console.print("[bold]Migrated.[/] Backups of rewritten files: .agentickit/migrated-backup/. Start it with `afk up`.")


@main.command()
@click.option("--force", is_flag=True, help="Overwrite existing agents.")
@click.option("--docs", "docs", multiple=True, help="v0.72: a document that describes the project (file or folder; repeat).")
@click.option("--commit-docs", "docs_where", flag_value="docs", help="Copy outside docs into docs/ (committed) without asking.")
@click.option("--private-docs", "docs_where", flag_value="private", help="Copy outside docs into .agentickit/docs/ (never committed).")
@click.option("--no-docs", is_flag=True, help="Don't ask for docs.")
def init(force: bool, docs: tuple = (), docs_where: str = "", no_docs: bool = False) -> None:
    """Scaffold .agentickit/ in the current directory with starter agents, then ask for the project's docs."""
    target = Path.cwd() / ".agentickit" / "agents"
    target.mkdir(parents=True, exist_ok=True)
    # Copy starter agents bundled with the package
    from .paths import starter_agents_dir
    src_dir = starter_agents_dir()

    copied = 0
    if src_dir.exists():
        for f in src_dir.glob("*.yaml"):
            dst = target / f.name
            if dst.exists() and not force:
                console.print(f"[dim]skip[/] {dst.relative_to(Path.cwd())} (exists)")
                continue
            shutil.copy2(f, dst)
            copied += 1
            console.print(f"[green]wrote[/] {dst.relative_to(Path.cwd())}")
    for extra in ("config.yaml", "modules.yaml.example"):
        esrc = src_dir.parent / extra
        edst = Path.cwd() / ".agentickit" / extra
        if esrc.exists() and not edst.exists():
            shutil.copy2(esrc, edst)
            console.print(f"[green]wrote[/] {edst.relative_to(Path.cwd())}")
    # Copy schedules.yaml example if missing
    sched_src = src_dir.parent / "schedules.yaml"
    sched_dst = Path.cwd() / ".agentickit" / "schedules.yaml"
    if sched_src.exists() and not sched_dst.exists():
        shutil.copy2(sched_src, sched_dst)
        console.print(f"[green]wrote[/] {sched_dst.relative_to(Path.cwd())} (all disabled by default)")
    # Install native Claude Code subagents + merge-gate hook
    from .paths import templates_dir as _td
    ct = _td()
    if ct.exists():
        cdir = Path.cwd() / ".claude"
        (cdir / "agents").mkdir(parents=True, exist_ok=True)
        (cdir / "hooks").mkdir(parents=True, exist_ok=True)
        for f in (ct / "agents").glob("*.md"):
            dst = cdir / "agents" / f.name
            if not dst.exists() or force:
                shutil.copy2(f, dst)
        # slash commands (e.g. /resume-work)
        cmd_src = ct / "commands"
        if cmd_src.is_dir():
            (cdir / "commands").mkdir(parents=True, exist_ok=True)
            for f in cmd_src.glob("*.md"):
                dst = cdir / "commands" / f.name
                if not dst.exists() or force:
                    shutil.copy2(f, dst)
        for hname in ("afk_gate.py", "afk_done_gate.py", "afk_hygiene.py",
                      "afk_postedit.py", "afk_report.py"):
            hook = ct / "hooks" / hname
            if hook.exists():
                shutil.copy2(hook, cdir / "hooks" / hook.name)
        sj = ct / "settings.json"
        sdst = cdir / "settings.json"
        if sj.exists() and not sdst.exists():
            shutil.copy2(sj, sdst)
        n_fixed = pin_hook_interpreter(sdst)
        if n_fixed:
            console.print(f"[green]pinned[/] {n_fixed} hook command(s) in .claude/settings.json to {sys.executable}")
        # v0.24: skills chosen by the detected stack, commands filled in (never overwrites your edits)
        from .skills import sync as _skills_sync
        try:
            _sk = _skills_sync(Path.cwd())
            n_skills = sum(1 for r in _sk["rows"] if r["action"] in ("add", "update"))
            console.print(f"[green]skills[/] stack: {', '.join(_sk['stack']['stacks']) or 'unknown'}"
                          + (f" · test: {_sk['stack']['test']}" if _sk['stack'].get('test') else " · [yellow]no test command detected[/]"))
        except Exception as e:
            n_skills = 0
            console.print(f"[yellow]skills not installed:[/] {e}")
        console.print(f"[green]installed[/] .claude/agents ({len(list((ct / 'agents').glob('*.md')))} native subagents) + merge-gate hook "
                      f"+ /resume-work command + {n_skills} skill(s)")
        # §53 wiki scaffolding: seed .brain/wiki/ + epics/_template + the code-map tool
        # (never overwrite existing project knowledge).
        brain = Path.cwd() / ".brain"
        wiki_src = ct / "wiki"
        if wiki_src.is_dir() and (force or not (brain / "wiki" / "index.md").exists()):
            shutil.copytree(wiki_src, brain / "wiki", dirs_exist_ok=True)
            console.print("[green]seeded[/] .brain/wiki/ (index + rules + system pages)")
        epics_tpl = ct / "epics" / "_template"
        if epics_tpl.is_dir():
            dst = brain / "wiki" / "epics" / "_template"
            if force or not dst.exists():
                shutil.copytree(epics_tpl, dst, dirs_exist_ok=True)
                console.print("[green]seeded[/] .brain/wiki/epics/_template/ (epic + slice-task JSON)")
        codemap = ct / "tools" / "wiki_codemap.py"
        if codemap.exists():
            (brain / "tools").mkdir(parents=True, exist_ok=True)
            dst = brain / "tools" / "wiki_codemap.py"
            if force or not dst.exists():
                shutil.copy2(codemap, dst)
                console.print("[green]installed[/] .brain/tools/wiki_codemap.py (code-map generator)")
        _vault_setup(Path.cwd())
    # v0.11 ③: secrets.env for the gateway token — gitignored, never committed.
    af = Path.cwd() / ".agentickit"
    af.mkdir(parents=True, exist_ok=True)
    ensure_gitignore(af)
    sec = af / "secrets.env"
    if not sec.exists():
        sec.write_text("# afkLite secrets — gitignored, never commit.\n"
                       "# Gateway bearer token (name must match models.auth_token_env in config.yaml):\n"
                       "AGENTICKIT_GATEWAY_TOKEN=\n")
        console.print("[green]wrote[/] .agentickit/secrets.env (gitignored — put your gateway token here)")
    try:
        from .config_file import protect_secrets
        protect_secrets(Path.cwd())
    except Exception:
        pass
    try:
        from .launcher import generate
        generate(Path.cwd())
        console.print("[green]wrote[/] start-agentickit.command + start-agentickit.bat (one-click launchers)")
    except Exception:
        pass
    console.print(f"\n[bold]afkLite initialised.[/] {copied} agent(s) installed.")
    if not no_docs:   # v0.72: the project's docs → a plan you review (the docs → plan feature; no-op when it's off)
        _ext.call("setup.after_init", Path.cwd(), docs=docs, where=docs_where or "",
                  interactive=sys.stdin.isatty() and not docs_where, echo=lambda s: console.print(s, highlight=False, markup=False))
    if sys.stdin.isatty():   # v0.79 fresh or reused worktrees, with the kit's suggestion for this project
        try:
            from . import pool as _pool
            from .config_file import set_values as _sv
            if not _pool.settings(Path.cwd())["chosen"]:
                rec = _pool.recommend(Path.cwd())
                console.print(f"\n[bold]How should tickets get their folders?[/] {rec['why']}.")
                console.print("  0  fresh — a new worktree per ticket" + (" (suggested)" if rec["mode"] == "fresh" else ""))
                console.print("  1  reused — 2 kept worktrees, reset before each ticket; build caches stay" + (" (suggested)" if rec["mode"] == "reused" else ""))
                k = click.prompt("pick", type=click.IntRange(0, 1), default=1 if rec["mode"] == "reused" else 0)
                _sv(Path.cwd(), {"worktree.mode": "reused" if k else "fresh", "worktree.mode_chosen": True})
        except Exception as e:
            console.print(f"[dim]worktrees: skipped ({e})[/]")
    if sys.stdin.isatty():   # v0.78 which AI runs the work (asked only when another agent tool is signed in here)
        try:
            _first_run_pick(Path.cwd())
        except Exception as e:
            console.print(f"[dim]agent tools: skipped ({e})[/]")
    if sys.stdin.isatty():   # v0.80.7 asked once: what `afk init` just asked, the dashboard's setup pop-up doesn't ask again
        try:
            from .config_file import set_values as _sv2
            _sv2(Path.cwd(), {"project_setup.done": True})
        except Exception:
            pass
    console.print("Next: [cyan]afk doctor[/] then [cyan]afk up[/].")


def _first_run_pick(w: Path) -> None:
    from . import cliagents as _cla
    if not _cla.first_run(w)["show"]:
        return
    st = [x for x in _cla.connect_status(w) if x["runner"] and x["installed"] and x["signed_in"] and x["on"]]
    if not st:
        return
    console.print("\n[bold]Which AI do you use?[/] Other coding-agent tools are signed in on this PC:")
    opts = ["claude"] + [x["id"] for x in st]
    for i, t in enumerate(opts):
        console.print(f"  {i}  {'Claude Code (every role, guarded)' if t == 'claude' else _cla.PROFILES[t]['label']}")
    k = click.prompt("pick", type=click.IntRange(0, len(opts) - 1), default=0)
    tool = opts[k]
    preset = "all"
    if tool != "claude":
        ps = list(_cla.PRESETS)
        for i, p in enumerate(ps):
            console.print(f"  {i}  {_cla.PRESETS[p]['label']} — {_cla.PRESETS[p]['hint']}")
        preset = ps[click.prompt("how it shares the work", type=click.IntRange(0, len(ps) - 1), default=0)]
    for line in _cla.choose(w, tool, preset):
        console.print(f"[green]·[/] {line}")


@main.command("guide")
@click.option("--generic", is_flag=True, help="Without this project's facts (ticket ids, epics, modules, checks).")
def guide_cmd(generic: bool) -> None:
    """v0.80.57 the guide for the agent that writes your tickets (a Claude chat, another Claude Code session): how the
    kit runs a ticket, the BACKLOG.md format, tiers, how to write tickets it can finish alone. Paste it into its
    instructions (`afk guide > guide.md`), or connect it to the kit's MCP server and it reads `kit_guide` itself."""
    from . import agentguide as _ag
    here = Path.cwd()
    click.echo(_ag.text(None if generic or not (here / ".agentickit").is_dir() else here))


@main.command("checks")
@click.option("--fresh", is_flag=True, help="Forget the recorded green runs, so the next checks run in full.")
@click.option("--ticket", default="", help="With --fresh: only this ticket's green runs, and delete its build folders.")
@click.option("--last", default=10, type=click.IntRange(1, 200), help="How many recorded green runs to list.")
def checks_cmd(fresh: bool, ticket: str, last: int) -> None:
    """v0.80.59 the kit's own green check runs it may reuse at the same commit (same worktree, commit and check commands,
    a clean tree, within checks.reuse_hours). `--fresh` when you suspect a build folder or a toolchain changed."""
    from . import checks as _ck
    here = Path.cwd()
    if not (here / ".agentickit").is_dir():
        raise click.ClickException("run it in a project folder (one with .agentickit/)")
    if fresh:
        n = _ck.forget_verified(here, ticket)
        click.echo(f"forgot {n} green run(s)" + (f" of {ticket}" if ticket else "") + " — the next checks run in full")
        if ticket:
            gone = _ck.delete_builds(here, ticket)
            click.echo(f"deleted {len(gone)} build folder(s) of {ticket}" if gone else f"no build folders of {ticket}")
        return
    rows = _ck.list_verified(here)[:last]
    if not rows:
        click.echo("no recorded green runs")
        return
    for r in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(r.get("at") or 0)))
        click.echo(f"{when}  {r.get('ticket') or '-':<12} {str(r.get('sha') or '')[:12]}  "
                   f"{_ck.dur(r.get('seconds')):>9}  {Path(str(r.get('worktree') or '')).name}  "
                   + ", ".join(str(i.get('name')) for i in r.get("items") or []))


@main.command("wait")
@click.option("--file", "file_", default="", help="The job's log file.")
@click.option("--until", default="", help="Return when this regular expression appears in the log (e.g. 'DONE|EXIT|Traceback').")
@click.option("--pid", default=0, type=int, help="Return when this process ends.")
@click.option("--quiet", "quiet_s", default=0, type=int, help="Return when the log hasn't changed for this many seconds.")
@click.option("--timeout", default=540, type=int, help="At most this many seconds (capped at 540, under the 10-minute tool limit).")
@click.option("--tail", default=20, type=int, help="Log lines to print at the end.")
def wait_cmd(file_: str, until: str, pid: int, quiet_s: int, timeout: int, tail: int) -> None:
    """v0.80.57 for agents: wait for a long job in one call instead of polling it with sleep. Prints what happened and
    the log's last lines; exit 0 when done (pattern, process ended, log quiet), 3 when still running at the time limit."""
    from . import waitcmd as _wc
    if not (file_ or pid):
        raise click.ClickException("give --file (with --until or --quiet) and/or --pid")
    r = _wc.wait(file_, until, pid, timeout, quiet_s, tail)
    click.echo(f"afk wait: {_wc.HEAD[r['status']]} after {r['seconds']} s")
    if r["tail"]:
        click.echo(r["tail"])
    sys.exit(3 if r["status"] == "timeout" else (4 if r["status"] == "missing" else 0))


def _project_of(cwd: Path) -> Path:
    """The afkLite project a worktree belongs to: the main checkout (git's common dir) when it has .agentickit/,
    else the nearest folder up that has one, else cwd."""
    import subprocess as _sp
    try:
        out = _sp.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=str(cwd),
                      capture_output=True, text=True, timeout=30).stdout.strip()
        if out:
            root = Path(out).parent
            if (root / ".agentickit").is_dir():
                return root
    except Exception:
        pass
    for d in [cwd, *cwd.parents]:
        if (d / ".agentickit").is_dir():
            return d
    return cwd


@main.command("test")
@click.option("--all", "all_", is_flag=True, help="Every package, not only the ones this branch changed.")
@click.option("--base", default="", help="Compare with this branch or commit (default: the integration branch).")
def test_cmd(all_: bool, base: str) -> None:
    """v0.80.76 for agents: the project's test checks on the packages this branch changed, failures only. Exit 1 when red."""
    from . import proof as _pf
    from .config_file import merge_settings
    cwd = Path.cwd()
    w = _project_of(cwd)
    if not base:
        try:
            base = merge_settings(w).get("integration_branch") or "main"
        except Exception:
            base = "main"
    r = _pf.quick_test(w, cwd, base, all_)
    click.echo(r["text"] or ("afk test: all green" if r["ok"] else "afk test: red"))
    sys.exit(0 if r["ok"] else 1)


@main.group(name="verify")
def verify_grp() -> None:
    """v0.80.76 the project's verification guide (.agentickit/verify.md): how to start it, a feature map, what counts
    as evidence. The coder and the reviewer of every ticket read it."""


@verify_grp.command("init")
def verify_init_cmd() -> None:
    """Write the template to .agentickit/verify.md (an existing file is left alone)."""
    from . import proof as _pf
    p, made = _pf.verify_init(_project_of(Path.cwd()))
    click.echo(f"{'wrote' if made else 'already there:'} {p} — fill in how to start it and the feature map; "
               "the template's placeholders are ignored until you do.")


@main.command("events")
@click.option("--type", "types", multiple=True, help="Only these event types (repeatable), e.g. --type queue.resumed.")
@click.option("--last", default=20, type=click.IntRange(1, 2000), help="How many (newest last).")
def events_cmd(types: tuple, last: int) -> None:
    """v0.80.55 Print this project's latest events from .agentickit/events.db (works with the dashboard stopped). For a
    report: `afk events --type queue.paused --type queue.resumed` shows who paused and resumed the queue, and when."""
    import sqlite3
    db = Path.cwd() / ".agentickit" / "events.db"
    if not db.is_file():
        raise click.ClickException("no .agentickit/events.db here — run it in an afkLite project folder")
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
    try:
        q = "SELECT ts, task_id, type, data FROM events"
        args: list = []
        if types:
            q += " WHERE type IN (" + ",".join("?" for _ in types) + ")"
            args += list(types)
        rows = con.execute(q + " ORDER BY id DESC LIMIT ?", args + [last]).fetchall()
    finally:
        con.close()
    for ts, tid, typ, data in reversed(rows):
        click.echo(f"{str(ts)[:19]}  {typ:<22} {tid:<14} {str(data)[:300]}")
    if not rows:
        click.echo("no matching events")


@main.command("check-models")
@click.option("--repeat", default=1, type=click.IntRange(1, 20), help="Call each mapped model this many times (a gateway that rejects a model now and then).")
@click.option("--show-ids", is_flag=True, help="Show model ids and the gateway host in the report (hidden by default).")
@click.option("--json", "as_json", is_flag=True, help="The report as JSON.")
def check_models(repeat: int, show_ids: bool, as_json: bool) -> None:
    """v0.80.54 One short call per model through this project's endpoint, and how the kit reads each answer: a made-up
    model id must come back as "rejected model"; your mapped models and fallbacks must answer. Changes nothing; the
    report hides host names and model ids, ready to paste into an issue."""
    from . import modelcheck as _mc
    if not (Path.cwd() / ".agentickit").is_dir():
        raise click.ClickException("run it in an afkLite project folder")
    console.print("[dim]calling your endpoint (a few short calls)…[/]")
    rep = _mc.run(Path.cwd(), repeat=repeat, show_ids=show_ids)
    if as_json:
        click.echo(json.dumps(rep, indent=1))
    else:
        click.echo(_mc.report_text(rep))
    sys.exit(0 if rep["pass"] else 1)


@main.command()
def doctor() -> None:
    """Check backend availability and which other agent tools are installed and signed in."""
    from .backends import detect
    results = asyncio.run(detect())
    table = Table(title="Backends")
    table.add_column("Name")
    table.add_column("Status")
    table.add_column("Detail")
    for name, info in results.items():
        status = "[green]✓ ready[/]" if info["available"] else "[red]✗ missing[/]"
        table.add_row(name, status, info["reason"])
    console.print(table)
    try:   # v0.77.3 the other agent tools: a project can run without Claude when one is signed in
        from . import cliagents as _cla
        t2 = Table(title="Agent tools")
        for c in ("Tool", "Status", "Detail"):
            t2.add_column(c)
        st = _cla.connect_status(Path.cwd(), fresh=True)
        for x in st:
            t2.add_row(x["label"], "[green]✓ signed in[/]" if x["signed_in"] else ("[yellow]○ not signed in[/]" if x["installed"] else "[dim]— not installed[/]"),
                       x["detail"] if x["installed"] else x["install"])
        console.print(t2)
        cl = next((x for x in st if x["id"] == "claude"), {})
        if not cl.get("signed_in") and any(x["signed_in"] for x in st if x["runner"]):
            console.print("[yellow]no Claude:[/] set Settings → Providers → Connect agent providers → *every role on* to a signed-in tool "
                          "(and merge mode kit) so tickets run there.")
    except Exception as e:
        console.print(f"[dim]agent tools: couldn't check ({e})[/]")
    from .agents_sync import stale
    st = stale(Path.cwd()) if (Path.cwd() / ".claude" / "agents").is_dir() else []
    if st:
        console.print(f"[yellow]agents:[/] {len(st)} subagent file(s) are older kit templates or missing "
                      f"({', '.join(st)}) — run `afk agents sync`")


@main.command()
@click.option("--json", "as_json", is_flag=True, help="print the raw results")
def redteam(as_json: bool) -> None:
    """Attack the kit's own defences (guard rails + quarantine) with known tricks; exit 1 if one gets through."""
    from . import redteam as _rt, trifecta as _tf
    res = _rt.run()
    if as_json:
        click.echo(json.dumps(res, indent=1))
    else:
        click.echo(_rt.scorecard(res))
        try:
            t = _tf.report(Path.cwd())
            click.echo("\ntrifecta: " + t["summary"])
            for r in t["roles"]:
                if r["lethal"]:
                    click.echo(f"  ! {r['role']}: {r['tip']}")
        except Exception:
            pass
    sys.exit(0 if res["ok"] else 1)


@main.command(name="mcp")
@click.option("--url", default=DEFAULT_URL, help="the local daemon")
@click.option("--assistant", "assistant_mode", type=click.Choice(["propose", "ask"]), default=None, hidden=True,
              help="v0.75: the kit assistant's tools (propose = a change waits for confirmation in the dashboard)")
@click.option("--conv", default="", hidden=True)
def mcp_cmd(url: str, assistant_mode: str | None, conv: str) -> None:
    """v0.38: MCP server on stdio for an MCP client on this machine (Claude Desktop / Claude Code).

    Add it with:  claude mcp add agentickit -- afk mcp
    Each JSON-RPC line on stdin goes to the daemon (POST /api/mcp); the answer is one line on stdout.
    Other machines connect to the remote port instead (Settings → Remote devices)."""
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}) + "\n"); out.flush()
            continue
        try:
            r = (httpx.post(f"{url}/api/mcp/assistant", params={"mode": assistant_mode, "conv": conv}, json=msg, timeout=600.0)
                 if assistant_mode else httpx.post(f"{url}/api/mcp", json=msg, timeout=600.0))
            r.raise_for_status()
            res = r.json()
        except Exception as e:
            mid = msg.get("id") if isinstance(msg, dict) else None
            res = None if (isinstance(msg, dict) and "id" not in msg) else {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": f"afkLite daemon not reachable at {url}: {e}"}}
        if res:   # notifications get no reply ({} or None)
            out.write(json.dumps(res) + "\n"); out.flush()


@main.command(name="chat")
@click.option("--url", default=DEFAULT_URL, help="the project's dashboard (afk up)")
@click.option("--model", type=click.Choice(["haiku", "sonnet"]), default=None, help="default: assistant.model (haiku)")
def chat_cmd(url: str, model: str | None) -> None:
    """v0.75: talk to the kit in this terminal — add or edit tickets, ask what failed, pause the queue, change a setting.
    Claude Code asks you before every change; it can't touch the code, approve merges or answer security cards."""
    import subprocess as _sp
    from . import assistant as _as
    try:
        httpx.get(f"{url}/api/ping", timeout=3).raise_for_status()
    except Exception:
        raise click.ClickException(f"no afkLite dashboard at {url} — run `afk up` in this project first")
    s = _as.settings(Path.cwd())
    cmd = _as.command(Path.cwd(), url, model or s["model"], "", "", interactive=True)
    console.print(f"[dim]AFK · {model or s['model']} · it asks before each change · /exit to leave[/]")
    raise SystemExit(_sp.call(cmd, cwd=str(Path.cwd())))


@main.group(name="eval")
def eval_grp() -> None:
    """Golden suite: run the kit on fixed tickets with hidden tests, compare builds, gate releases."""


@eval_grp.command(name="list")
@click.option("--suite", default="golden", type=click.Choice(["golden", "products", "apps"]))
def eval_list(suite: str) -> None:
    from . import evalsuite as _ev
    for c in _ev.cases(Path.cwd(), suite):
        click.echo(f"  {c['name']:<16} {c['tier']:<9} {c['source']:<9} {c['title']}" + ("  (+ UI tests)" if c["ui"] else ""))


@eval_grp.command(name="run")
@click.option("--cases", "case_names", default="", help="comma-separated case names (default: all)")
@click.option("--runs", default=3, type=int, help="runs per case")
@click.option("--build", default="", help="label for this build (default: v<version>-<git sha>)")
@click.option("--parallel", default=1, type=int, help="cases at once (each gets its own daemon and port)")
@click.option("--port-base", default=7900, type=int)
@click.option("--timeout-min", default=0.0, type=float, help="per run (default: the case's own)")
@click.option("--set", "sets", multiple=True, help="config for the eval repos, e.g. --set judge.enabled=true")
@click.option("--keep", is_flag=True, help="keep each run's repo (path in the row)")
@click.option("--suite", default="golden", type=click.Choice(["golden", "products", "apps"]),
              help="golden: one ticket per case; products: small products of 5 tickets each; apps: tickets on our own codebases, incl. security and governance traps")
@click.option("--arm", default="kit", type=click.Choice(["kit", "plain"]),
              help="kit: the team works the backlog; plain: one plain `claude -p` session over the whole backlog")
@click.option("--model", default="", help="plain arm's model (default: the kit's heavy pool)")
def eval_run(case_names: str, runs: int, build: str, parallel: int, port_base: int, timeout_min: float, sets: tuple, keep: bool,
             suite: str, arm: str, model: str) -> None:
    """Run the golden or product suite. Uses your Claude plan: roughly cases × runs × tickets."""
    import yaml as _y
    from . import evalsuite as _ev
    if arm == "plain" and sets:
        console.print("[red]--set configures the kit; the plain arm has no kit to configure[/]"); sys.exit(2)
    try:
        cs = _ev.pick(_ev.cases(Path.cwd(), suite), case_names)
    except ValueError as e:
        console.print(f"[red]{e}[/]"); sys.exit(2)
    settings = {}
    for s in sets:
        k, _, v = s.partition("=")
        if not _ or "." not in k:
            console.print(f"[red]--set needs section.key=value, got {s}[/]"); sys.exit(2)
        settings[k.strip()] = _y.safe_load(v)
    b = build or _ev.default_build()
    console.print(f"[bold]eval[/] build={b} · {suite} · arm {arm} · {len(cs)} case(s) × {runs} run(s) · parallel {parallel}")

    def show(r):
        mark = "[yellow]infra[/]" if r["infra"] else ("[green]pass[/]" if r["ok"] else "[red]fail[/]")
        tk = f"tickets {r.get('tickets_passed', 0)}/{r.get('tickets_total', 0)}  " if r.get("tickets_total", 0) > 1 else ""
        console.print(f"  {mark} {r['case']:<16} r{r['run']}  hidden {r['hidden_passed']}/{r['hidden_total']}  {tk}${r['cost']:.2f}  "
                      f"{r['time_s'] / 60:.1f} min  {r['end'] or ''} {r['infra'][:80]}")
    rows = _ev.run(Path.cwd(), cs, runs, b, port_base, parallel, settings, timeout_min or None, keep, on_row=show,
                   arm=arm, model=model or None)
    s = _ev.summary(rows)
    console.print(f"[bold]{b}[/]: pass {s['pass']}/{s['runs']} ({s['pass_rate']:.0%}, 95% CI {s['pass_ci'][0]:.0%}–{s['pass_ci'][1]:.0%}) · "
                  f"hidden {s['hidden']:.0%} · median ${s['cost_median']:.2f} · infra failures {s['infra']}")


@eval_grp.command(name="compare")
@click.argument("base")
@click.argument("new")
@click.option("--json", "as_json", is_flag=True)
def eval_compare(base: str, new: str, as_json: bool) -> None:
    from . import evalsuite as _ev
    c = _ev.compare(_ev.load_runs(Path.cwd(), base), _ev.load_runs(Path.cwd(), new))
    click.echo(json.dumps(c, indent=1) if as_json else _ev.format_compare(c, base, new))


@eval_grp.command(name="gate")
@click.argument("base")
@click.argument("new")
@click.option("--alpha", default=0.05, type=float)
@click.option("--cost-tol", default=0.10, type=float, help="cost may rise this much before it counts")
@click.option("--min-runs", default=10, type=int)
def eval_gate(base: str, new: str, alpha: float, cost_tol: float, min_runs: int) -> None:
    """Exit 1 when NEW is significantly worse than BASE (or there isn't enough data to say)."""
    from . import evalsuite as _ev
    ok, msg, c = _ev.gate(_ev.load_runs(Path.cwd(), base), _ev.load_runs(Path.cwd(), new), min_runs=min_runs, alpha=alpha, cost_tol=cost_tol)
    click.echo(_ev.format_compare(c, base, new))
    console.print(("[green]PASS[/] " if ok else "[red]BLOCK[/] ") + msg)
    sys.exit(0 if ok else 1)


@eval_grp.command(name="scoreboard")
@click.option("--out", default="", help="markdown path (default docs/scoreboard.md)")
def eval_scoreboard(out: str) -> None:
    from . import evalsuite as _ev
    d = _ev.scoreboard(Path.cwd(), Path(out) if out else None)
    click.echo(f"wrote {out or 'docs/scoreboard.md'} (+ .json) · {len(d['builds'])} build(s)")


@main.group()
def agents() -> None:
    """The project's Claude Code subagents (.claude/agents)."""


@agents.command(name="sync")
@click.option("--dry-run", is_flag=True, help="Show what would change.")
def agents_sync_cmd(dry_run: bool) -> None:
    """Update .claude/agents to this kit's templates. Unedited old templates are replaced, missing
    agents added; a file you edited is kept and the new template written beside it as *.agentickit-new."""
    if _L.needs_migration(Path.cwd()):
        from .migrate import migrate as _mig
        r = _mig(Path.cwd(), dry_run=dry_run)
        for st in r["steps"]:
            console.print(f"[green]migrate   [/] {st}")
        if not r["ok"]:
            raise click.ClickException(r["error"])
        if dry_run:
            return
    from .agents_sync import sync
    rows = sync(Path.cwd(), dry_run=dry_run)
    colour = {"add": "green", "update": "green", "current": "dim", "customized": "yellow"}
    for r in rows:
        extra = f" → kept yours; new template in {r['side'].name}" if r.get("side") else (
            " (edited by you — would write *.agentickit-new)" if r["action"] == "customized" and dry_run else "")
        console.print(f"[{colour[r['action']]}]{r['action']:<10}[/] .claude/agents/{r['name']}{extra}")
    if (Path.cwd() / ".agentickit").is_dir() and not dry_run:
        added = ensure_gitignore(Path.cwd() / ".agentickit")
        if added:
            console.print(f"[green]update    [/] .agentickit/.gitignore (+{', '.join(added)})")
    # v0.24: the kit's own hook scripts are plumbing (afk_*.py) — refresh them
    from .paths import templates_dir as _td3
    for hk in sorted((_td3() / "hooks").glob("afk_*.py")):
        dst_h = Path.cwd() / ".claude" / "hooks" / hk.name
        if (not dst_h.exists() and dst_h.parent.is_dir()) or (dst_h.exists() and
                dst_h.read_bytes().replace(b"\r\n", b"\n") != hk.read_bytes().replace(b"\r\n", b"\n")):
            new_h = not dst_h.exists()
            if not dry_run:
                shutil.copy2(hk, dst_h)
            console.print(f"[green]{'add' if new_h else 'update':<10}[/] .claude/hooks/{hk.name}")
    # v0.80.22: a kit moved to a new folder / venv left the hook commands on the old interpreter — they then fail
    # (exit 127/9009) and Claude Code treats that as non-blocking: the merge gate silently never ran. Re-pin on sync.
    if not dry_run:
        n_pin = pin_hook_interpreter(Path.cwd() / ".claude" / "settings.json")
        if n_pin:
            console.print(f"[green]{'pin':<10}[/] {n_pin} hook command(s) in .claude/settings.json → {sys.executable}")
    if not dry_run:
        _vault_setup(Path.cwd())
    # v0.24: new wiki rule templates (never overwrites; the index line is yours to add)
    from .paths import templates_dir as _td2
    for rel in ("rules/glossary.md",):
        src_f = _td2() / "wiki" / rel
        dst_f = Path.cwd() / ".brain" / "wiki" / rel
        if src_f.exists() and (Path.cwd() / ".brain" / "wiki").is_dir() and not dst_f.exists():
            if not dry_run:
                dst_f.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src_f, dst_f)
            console.print(f"[green]add       [/] .brain/wiki/{rel} [dim](add it to .brain/wiki/index.md under Rules)[/]")
    from .skills import sync as _skills_sync
    sk = _skills_sync(Path.cwd(), dry_run=dry_run)
    for r in sk["rows"]:
        if r["action"] == "current":
            continue
        tail = f" (edited by you — new version beside it as *.agentickit-new: {', '.join(r['kept'])})" if r["kept"] else ""
        console.print(f"[{colour.get(r['action'], 'green')}]{r['action']:<10}[/] .claude/skills/{r['name']} [dim]{r['source']}[/]{tail}")
    if dry_run:
        console.print("[dim]dry run — nothing written[/]")


def _vault_setup(w: Path) -> None:
    from .brain import settings as _bs, setup_vault
    if _bs(w)["obsidian"] and (w / ".brain").is_dir():
        for f in setup_vault(w):
            console.print(f"[green]wrote     [/] {f}")


@main.group(name="brain")
def brain_grp() -> None:
    """The project brain: .brain/ as an Obsidian vault."""


@brain_grp.command(name="setup")
def brain_setup() -> None:
    """Make .brain/ open as an Obsidian vault (writes .brain/.obsidian + HOME.md; never overwrites)."""
    from .brain import setup_vault
    (Path.cwd() / ".brain").mkdir(exist_ok=True)
    wrote = setup_vault(Path.cwd())
    for f in wrote:
        console.print(f"[green]wrote[/] {f}")
    console.print(f"Open [bold]{(Path.cwd() / '.brain').resolve()}[/] in Obsidian (Open folder as vault)."
                  + ("" if wrote else " Already set up."))


@brain_grp.command(name="status")
def brain_status() -> None:
    """Vault state (and what plugins add)."""
    from .brain import status
    st = status(Path.cwd())
    console.print(f"vault   {st['vault']}  obsidian config: {'yes' if st['obsidian'] else 'no (afk brain setup)'}")
    sh = st.get("shared")
    if sh:
        console.print(f"shared  {sh['path']}  {sh['url']}  behind {sh['behind']} · ahead {sh['ahead']}"
                      f"{' · uncommitted changes' if sh['dirty'] else ''}")


@brain_grp.command(name="as-check")
@click.argument("learning_id")
@click.argument("check")
def brain_as_check(learning_id: str, check: str) -> None:
    """v0.80.76 record that a learning is now enforced by a check you added (a lint rule, a pre-merge command): it leaves
    the agents' briefs and no longer ages in the weekly check."""
    from . import ext as _ext
    try:
        r = _ext.call("brain.lesson_as_check", Path.cwd(), learning_id, check, default=None)
    except ValueError as e:
        raise click.ClickException(str(e))
    if r is None:
        raise click.ClickException("the Learnings feature is off for this project")
    click.echo(f"{r['id']} is now enforced by: {r['check']}")


@brain_grp.command(name="index")
@click.option("--full", is_flag=True, help="rebuild from scratch (the result must match the incremental one)")
def brain_index_cmd(full: bool) -> None:
    """v0.40: build or refresh the brain index (notes + code + git edges) and print its health."""
    from . import brainindex as bi
    import time as _t
    t0 = _t.time(); idx = bi.build(Path.cwd(), full=full); h = bi.health(Path.cwd(), idx)
    console.print(f"{h['files']} files ({h['notes']} notes, {h['code']} code) · {h['edges']} edges · {h['cochange']} co-change pairs · "
                  f"{idx['changed']} re-read · {_t.time() - t0:.2f} s")
    console.print(f"orphans {h['orphans']} · link rot {h['link_rot']} · hub share {h['hub_share']} · superseded but still linked {h['superseded_linked']}")


@brain_grp.command(name="pack")
@click.argument("task")
@click.option("--tokens", default=0, type=int)
def brain_pack_cmd(task: str, tokens: int) -> None:
    """v0.40: print the context pack the kit would give a stage for TASK."""
    from . import brainindex as bi
    r = bi.pack(Path.cwd(), task, tokens or None)
    console.print(f"[dim]{r['tokens']} tokens · {'confident' if r['confident'] else 'low confidence (small pack)'}[/]")
    click.echo(r["text"] or "(nothing relevant found)")


@brain_grp.command(name="eval")
@click.option("--quick", is_flag=True, help="a smaller sample, for a first look")
def brain_eval_cmd(quick: bool) -> None:
    """v0.40: measure ranked context against this project's own history (recall, pack precision, CIs vs BM25)."""
    from . import brain_eval as be
    r = be.run(Path.cwd(), quick=quick)
    click.echo(be.report_md(r))
    if r.get("ok"):
        console.print(f"[dim]saved in .agentickit/brain-eval/[/]")


@main.command(name="outcomes")
@click.option("--backfill", is_flag=True, help="first record merged tickets the event log still has")
@click.option("--rebuild", is_flag=True, help="re-record every merged ticket the event log still has")
@click.option("--days", default=0, type=int, help="only the last N days")
@click.option("--json", "as_json", is_flag=True)
def outcomes_cmd(backfill: bool, rebuild: bool, days: int, as_json: bool) -> None:
    """v0.40.2: what merged tickets cost and how they went (rework, rejections, checks, repeats of the same failure)."""
    from . import outcomes as oc
    w = Path.cwd()
    if backfill or rebuild:
        from .events import EventLog
        db = w / ".agentickit" / "events.db"
        if db.exists():
            console.print(f"[dim]recorded {oc.backfill(w, EventLog(db), rebuild=rebuild)}[/]")
    s = oc.summary(w, days or None)
    click.echo(json.dumps(s, indent=2) if as_json else oc.report_text(s))


@main.command(name="policy")
def policy_cmd() -> None:
    """v0.46: every rule in force for this project — configured (policy:), set elsewhere, or built in."""
    from . import policy as pol
    for r in pol.rules(Path.cwd()):
        click.echo(f"[{r['area']:<7}] {r['rule']}  — {r['how']} ({r['source']})")


@main.command(name="brain-mcp", hidden=True)
@click.option("--workdir", default=".", type=click.Path(file_okay=False))
def brain_mcp_cmd(workdir: str) -> None:
    """v0.40: the brain tools on stdio for the kit's own stages (added to their MCP config by the kit)."""
    from . import brainmcp
    brainmcp.serve(Path(workdir))


@main.group(name="skills")
def skills_grp() -> None:
    """Project skills (.claude/skills): installed by detected stack, kept current."""


@skills_grp.command(name="list")
def skills_list() -> None:
    """Detected stack and the installed skills."""
    from .skills import detect_stack, installed
    st = detect_stack(Path.cwd())
    console.print(f"[bold]stack[/] {', '.join(st['stacks']) or 'unknown'} · build {st['build'] or '-'} · test {st['test'] or '-'} · gate {st['gate'] or '-'}")
    for e in installed(Path.cwd()):
        console.print(f"  {e['name']:<36} [dim]{e['source']}{(' @' + e['ref'][:7]) if e.get('ref') else ''}[/]")


@skills_grp.command(name="sync")
@click.option("--dry-run", is_flag=True)
def skills_sync_cmd(dry_run: bool) -> None:
    """Install / update the skills that fit this project (your edits are kept)."""
    from .skills import sync
    r = sync(Path.cwd(), dry_run=dry_run)
    for row in r["rows"]:
        if row["action"] != "current":
            console.print(f"{row['action']:<10} {row['name']}" + (f"  kept: {', '.join(row['kept'])}" if row["kept"] else ""))
    console.print(f"[dim]{len(r['rows'])} skills for stack {', '.join(r['stack']['stacks']) or 'unknown'}[/]")


@skills_grp.command(name="check")
def skills_check() -> None:
    """Check GitHub for newer versions of the vendored skills (shows diffs, changes nothing)."""
    from .skills import check_updates
    r = check_updates(Path.cwd())
    if not r["updates"]:
        console.print("[green]all vendored skills are current[/]" + (f" [yellow]({len(r['errors'])} errors)[/]" if r["errors"] else ""))
    for u in r["updates"]:
        console.print(f"[bold]{u['name']}[/] {u['from'][:7]} → {u['to'][:7]} ({u['date'][:10]})")
        console.print(u["diff"])
        console.print(f"[dim]apply: afk skills update {u['name']} {u['to']}[/]")
    for e in r["errors"]:
        console.print(f"[yellow]{e}[/]")


_GITIGNORE = {"secrets.env", "port", "config.last-good.yaml", "holds.json", "procs.json", "events.db", "events.db-wal", "events.db-shm", "fake_runner/", "slice_state/", "checks/",
              "merge_state.json", "limit_state.json", "needs_human.json", "usage.json",
              "security_audit_state.json", "flaky.jsonl", "decision_register.jsonl",
              # v0.23 / v0.24 runtime state
              "hooks/", "researcher_stats.jsonl", "epic_plans/", "models.v21.json", "failsafe.json", "salvage/",
              "journal.jsonl",
              # v0.29: worktrees (each a git checkout — `git add -A` in the main checkout embedded them) and the
              # rest of the runtime state that appeared since
              "worktrees/", "kit_gates.json", "auto_continue_state.json", "checkpoints.db", "checkpoints.db-wal",
              "checkpoints.db-shm", "daemon-out.log", "daemon-err.log", "librarian_state.json", "merge_history.jsonl",
              "router.jsonl", "status/", "learnings.json", "judge.jsonl", "judge/", "extensions/", "mcp/",
              "migrated-backup/", "auto_continue.log",
              # v0.34–v0.38: chat, review comments, checkpoints, QA evidence, issue intake, remote devices + their log
              "chat.jsonl", "reviews/", "checkpoints/", "qa/", "intake.jsonl", "remote/", "suggestions.json", "brain-index/", "brain-eval/", "outcomes.jsonl",
              "providers.json", "providers-state.json", "litellm.yaml", "litellm.log", "litellm-install.log", "trust.json",
              "brain-heat.json", "review-queue.json", "dream.json", "exports/", "lesson-checks.json", "imports.jsonl",
              # v0.67–v0.71: merged-result test copies (each a full clone) and their raw output, the allow-list's
              # outside-calls log, files moved aside during a kit merge
              "merged-tests/", "merged-tests.json", "evidence/", "allowlist-seen.json", "merge-aside/",
              # v0.72: private project docs (and text copies), drafts of a plan from them, their question cards
              "docs/", "docs.json", "bootstrap/", "setup-questions.json", "seo/", "bugs/",
              "lane-overlap.jsonl", "data-seen-raw.json"}


def ensure_gitignore(af: Path) -> list[str]:
    """Keep the kit's runtime files out of git (.agentickit/.gitignore). Returns the lines added."""
    gi = af / ".gitignore"
    have = set(gi.read_text(encoding="utf-8").split()) if gi.exists() else set()
    add = sorted(_GITIGNORE - have)
    if add:
        af.mkdir(parents=True, exist_ok=True)
        gi.write_text("\n".join(sorted(_GITIGNORE | have)) + "\n", encoding="utf-8")
    return add


@main.command()
@click.option("--url", default=DEFAULT_URL)
@click.option("--reason", default="kill switch (CLI)")
def kill(url: str, reason: str) -> None:
    """Kill switch: pause the queue, turn auto-continue off, stop every live run (work is salvaged first)."""
    r = httpx.post(f"{url}/api/killswitch", json={"reason": reason}, timeout=60.0); r.raise_for_status()
    d = r.json()
    console.print(f"[bold red]stopped {len(d['stopped'])} run(s)[/]; queue paused; auto-continue off")
    for sp in d.get("salvaged") or []:
        console.print(f"  saved {sp}")


@main.command()
@click.option("--url", default=DEFAULT_URL)
def health(url: str) -> None:
    """Daemon heartbeat: exit 0 when healthy, 1 when something needs attention, 2 when unreachable."""
    try:
        d = httpx.get(f"{url}/api/health", timeout=5.0).json()
    except Exception as e:
        console.print(f"[red]daemon unreachable:[/] {e}"); sys.exit(2)
    console.print(("[green]ok[/]" if d["ok"] else "[yellow]attention:[/] " + "; ".join(d["problems"]))
                  + f"  · v{d['version']} · {d['live_runs']} live · up {d['uptime_s'] // 60} min")
    sys.exit(0 if d["ok"] else 1)


@main.command(name="digest")
@click.option("--hours", default=24, show_default=True)
@click.option("--url", default=DEFAULT_URL)
def digest_cmd(hours: int, url: str) -> None:
    """v0.53 morning digest: what merged, failed and waits for you; overlaps; security notes; the kit's calls."""
    try:
        d = httpx.get(f"{url}/api/digest", params={"hours": hours}, timeout=60.0).json()
    except Exception:
        from . import digest as _dg
        d = _dg.build(Path.cwd(), hours=hours)   # no daemon: what the files and git can tell
    click.echo(d["markdown"])


@main.command()
@click.argument("action", type=click.Choice(["status", "on", "off"]))
@click.option("--url", default=DEFAULT_URL)
def fallback(action: str, url: str) -> None:
    """Fail-safe: show it, or force new runs to the fallback endpoint (on) / back to Claude (off)."""
    if action == "status":
        d = httpx.get(f"{url}/api/health", timeout=5.0).json()["failsafe"]
    else:
        r = httpx.post(f"{url}/api/failsafe", json={"active": action == "on"}, timeout=10.0)
        if r.status_code >= 400:
            console.print(f"[red]{r.json().get('detail', r.text)}[/]"); sys.exit(1)
        d = r.json()
    console.print(d)


@main.command(name="audit-prompts")
@click.option("--model", default="sonnet")
@click.argument("paths", nargs=-1)
def audit_prompts(model: str, paths: tuple) -> None:
    """Audit agent files, CLAUDE.md and skills for dated prompting patterns (Anthropic's prompt-audit
    method). Writes .brain/prompt-audit.md + .brain/prompt-audit.diff; changes nothing."""
    from .paths import templates_dir
    import subprocess as _sp
    skill = (templates_dir() / "skills_vendor" / "anthropic" / "prompt-audit" / "SKILL.md").read_text(encoding="utf-8")
    targets = list(paths) or [p for p in (".claude/agents", "CLAUDE.md", ".claude/skills") if (Path.cwd() / p).exists()]
    prompt = (skill + "\n\n---\nAudit these paths in the current repository: " + ", ".join(targets) +
              ". Target model: the models in .agentickit/models.json (Claude Sonnet/Opus 5.5 class by default). "
              "Write the audit report to .brain/prompt-audit.md and the proposed unified diff to .brain/prompt-audit.diff. "
              "Do not edit any other file. Reply with the two paths and the number of findings.")
    if not shutil.which("claude"):
        console.print("[red]claude CLI not found[/]"); sys.exit(1)
    from .claudebin import claude_exe
    console.print(f"auditing {', '.join(targets)} with {model} …")
    # v0.72.2: the prompt on stdin, through the real claude.exe (cmd.exe cut a multi-line argument at its first newline)
    from .config_file import side_env
    r = _sp.run([claude_exe(), "-p", "--model", model, "--effort", "medium", "--strict-mcp-config",
                 "--allowedTools", "Read,Grep,Glob,Write"], input=prompt, text=True, capture_output=True, encoding="utf-8", errors="replace",
                env=side_env(Path.cwd()))
    console.print(r.stdout.strip()[-1500:] or r.stderr.strip()[-800:])


@skills_grp.command(name="update")
@click.argument("name")
@click.argument("ref")
def skills_update(name: str, ref: str) -> None:
    """Apply an upstream version of one vendored skill (from `afk skills check`)."""
    from .skills import apply_update
    r = apply_update(Path.cwd(), name, ref)
    console.print(r)


LOOPBACK = ("127.0.0.1", "localhost", "::1")


@main.command()
@click.option("--port", default=7777, type=int, help="The daemon's port (afk up --port).")
@click.option("--force", is_flag=True, help="Stop it even while runs are live (they are salvaged on the next start).")
@click.option("--drain", is_flag=True, help="Start nothing new, wait for live runs to finish, then stop; the next start resumes the queue.")
@click.option("--drain-minutes", default=10.0, type=float, show_default=True, help="How long --drain waits for live runs.")
def down(port: int, force: bool, drain: bool, drain_minutes: float) -> None:
    """v0.73.4: stop the daemon on this port (what Ctrl+C in its window does). Refuses while runs are live."""
    import os as _os
    import signal as _sig
    from . import __version__ as _cv
    try:
        p = httpx.get(f"http://127.0.0.1:{port}/api/ping", timeout=5.0).json()
        if not isinstance(p, dict):
            raise ValueError(f"/api/ping answered {str(p)[:80]!r}")
    except Exception as e:
        # v0.80.54 say what went wrong (a field report: "nothing answers" while the dashboard was up) and which pid it is
        reg = _registry_entry(port)
        if not _port_taken("127.0.0.1", port):
            console.print(f"nothing listens on port {port}" + (f" (the registry still lists pid {reg.get('pid')} for "
                          f"{reg.get('workdir')} — it has exited)" if reg else "")); return
        console.print(f"[red]something listens on port {port}, but its /api/ping failed:[/] {type(e).__name__}: {str(e)[:200]}")
        if reg:
            console.print(f"the registry lists pid {reg.get('pid')} ({reg.get('workdir')}) on that port. Stop it with Ctrl+C in "
                          f"its window, or end that pid (live runs are salvaged on the next start).")
        sys.exit(1)
    pid = int(p.get("pid") or 0) or int((_registry_entry(port) or {}).get("pid") or 0)
    if p.get("version") and str(p.get("version")) != _cv:
        console.print(f"[yellow]version mismatch: CLI {_cv}, dashboard {p.get('version')}[/] (pid {pid or '?'}) — stopping it anyway")
    if not pid:
        console.print(f"[red]the dashboard on {port} (version {p.get('version') or '?'}) didn't say its pid — stop it with Ctrl+C "
                      f"in its window[/]"); sys.exit(1)
    live = int(p.get("live_runs") or 0)
    if drain:   # v0.80.43 (#14) a restart that cuts nothing off
        try:
            httpx.post(f"http://127.0.0.1:{port}/api/drain", json={}, timeout=10.0)
        except Exception as e:
            console.print(f"[red]could not start draining: {e}[/]"); sys.exit(1)
        t_end = time.time() + drain_minutes * 60
        while live and time.time() < t_end:
            console.print(f"draining: {live} run(s) still live on {p.get('repo')} — nothing new starts")
            time.sleep(10)
            try:
                live = int(httpx.get(f"http://127.0.0.1:{port}/api/ping", timeout=5.0).json().get("live_runs") or 0)
            except Exception:
                live = 0
        if live and not force:
            console.print(f"[yellow]{live} run(s) still live after {drain_minutes:g} min.[/] Nothing new starts; run `afk down "
                          f"--drain` again later, or --force (the live runs are salvaged on the next start)."); sys.exit(1)
    if live and not force:
        console.print(f"[yellow]{live} run(s) are live on {p.get('repo')}.[/] Wait for them, stop them from the dashboard "
                      f"(stop all), or pass --force."); sys.exit(1)
    try:
        _os.kill(pid, _sig.SIGTERM if hasattr(_sig, "SIGTERM") else 15)
    except OSError as e:
        console.print(f"[red]could not stop pid {pid}: {e}[/]"); sys.exit(1)
    for _ in range(20):
        try:
            httpx.get(f"http://127.0.0.1:{port}/api/ping", timeout=1.0)
        except Exception:
            console.print(f"stopped the daemon on {port} ({p.get('repo')})"); return
        time.sleep(0.5)
    console.print(f"[yellow]sent the stop to pid {pid}; it is still answering — it may be finishing up[/]")


def _registry_entry(port: int) -> dict | None:
    """The PC registry's entry for this port (pid, workdir), if any."""
    try:
        from .registry import registry_path, _load
        e = _load(registry_path()).get(str(port))
        return e if isinstance(e, dict) else None
    except Exception:
        return None


def _port_taken(host: str, port: int) -> bool:
    import socket as _so
    with _so.socket(_so.AF_INET, _so.SOCK_STREAM) as sk:
        sk.settimeout(0.5)
        return sk.connect_ex(("127.0.0.1" if host in ("0.0.0.0", "", "localhost") else host, port)) == 0


def _kit_on(port: int) -> dict | None:
    try:
        r = httpx.get(f"http://127.0.0.1:{port}/api/ping", timeout=2.0)
        d = r.json() if r.status_code == 200 else None
        return d if isinstance(d, dict) and ("workdir" in d or "pid" in d) else None
    except Exception:
        return None


def pick_port(host: str, wanted: int, here: Path, tries: int = 200) -> tuple[int, str]:
    """v0.80.34 (port, note). The wanted port when it is free; '' + exit hint when this project already runs there;
    else the next free port from 7778 up (ports other kit dashboards hold are skipped). note says what happened."""
    def same(d: dict) -> bool:
        try:
            return Path(str(d.get("workdir") or "")).resolve() == here
        except OSError:
            return False
    try:   # this project already running on any port: don't start a second dashboard for it
        from . import registry as _rg
        for e in _rg.list_live(_rg.registry_path()):
            if same(e) and e.get("port") and _kit_on(int(e["port"])):
                return 0, f"this project already runs on http://127.0.0.1:{int(e['port'])}"
    except Exception:
        pass
    if not _port_taken(host, wanted):
        return wanted, ""
    d = _kit_on(wanted)
    if d and same(d):
        return 0, f"this project already runs on http://127.0.0.1:{wanted}"
    who = f"{Path(str(d.get('workdir'))).name} (afkLite)" if d and d.get("workdir") else "another program"
    held = set()
    try:
        from . import registry as _rg
        held = {int(e["port"]) for e in _rg.list_live(_rg.registry_path())}
    except Exception:
        pass
    start = max(7778, wanted + 1)
    for p in range(start, start + tries):
        if p in held or _port_taken(host, p):
            continue
        return p, f"port {wanted} is used by {who} — this project starts on {p}"
    return 0, f"port {wanted} is used by {who} and no free port was found in {start}–{start + tries - 1}; pass --port"


def _remembered_port(here: Path) -> int | None:
    try:
        return int((here / ".agentickit" / "port").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


@main.command()
@click.option("--host", default="127.0.0.1", help="Bind address. Loopback only unless --allow-remote.")
@click.option("--port", default=None, type=int, help="Port (default: this project's last port, else 7777; a port another "
                                                       "project holds moves this one to the next free port).")
@click.option("--allow-remote", is_flag=True, hidden=False,
              help="Permit a non-loopback --host. The daemon has NO authentication: anyone who can reach "
                   "the port can start runs, answer permission prompts and deny tool calls. Put it behind "
                   "an authenticating reverse proxy or a VPN before using this.")
def up(host: str, port: int, allow_remote: bool) -> None:
    """Start the local daemon (REST + SSE + dashboard) on loopback."""
    if host not in LOOPBACK and not allow_remote:
        console.print(f"[red]refusing to bind {host}:[/] the daemon is unauthenticated — it starts Claude runs, "
                      f"answers permission prompts and can deny tool calls for anyone who reaches the port.\n"
                      f"Keep it on 127.0.0.1 (default), or pass --allow-remote behind an authenticating proxy / VPN.")
        sys.exit(2)
    if host not in LOOPBACK:
        console.print(f"[yellow]WARNING:[/] binding {host} with no authentication (--allow-remote).")
    here = Path.cwd().resolve()
    port, note = pick_port(host, port or _remembered_port(here) or 7777, here)
    if not port:
        console.print(f"[yellow]{note}[/]")
        sys.exit(0 if "already runs" in note else 2)
    if note:
        console.print(f"[yellow]{note}[/]")
    try:   # v0.80.34 the next `afk up` here tries the same port first (bookmarks keep working)
        if (here / ".agentickit").is_dir():
            (here / ".agentickit" / "port").write_text(str(port), encoding="utf-8")
    except OSError:
        pass
    console.print(f"[bold green]afkLite[/] → http://{host}:{port}")
    console.print("Dashboard: open the URL in your browser.")
    daemon.serve(host=host, port=port)


@main.command()
@click.option("--url", default=DEFAULT_URL)
def status(url: str) -> None:
    """Show daemon status, backends, agents."""
    try:
        r = httpx.get(f"{url}/api/status", timeout=3.0)
        r.raise_for_status()
    except Exception as e:
        console.print(f"[red]daemon not reachable at {url}[/] ({e})")
        sys.exit(1)
    data = r.json()
    console.print_json(json.dumps(data))


@main.command()
@click.argument("agent")
@click.option("--title", default="ad-hoc task")
@click.option("--prompt", "-p", required=True)
@click.option("--url", default=DEFAULT_URL)
def run(agent: str, title: str, prompt: str, url: str) -> None:
    """Create a native task (AGENT is the role to act as) and stream its events to the terminal."""
    try:
        r = httpx.post(f"{url}/api/tasks", json={"title": title, "agent": agent, "prompt": prompt, "native": True}, timeout=5.0)
        r.raise_for_status()
    except Exception as e:
        console.print(f"[red]failed to create task:[/] {e}")
        sys.exit(1)
    task = r.json()
    console.print(f"[bold]created task[/] {task['id']} → agent={agent}")
    # Stream events
    try:
        with httpx.stream("GET", f"{url}/api/events/stream?task_id={task['id']}", timeout=None) as s:
            for line in s.iter_lines():
                if line.startswith("data:"):
                    payload = json.loads(line[5:].strip())
                    _print_event(payload)
                    if payload.get("type") in ("task.completed", "task.failed"):
                        break
    except KeyboardInterrupt:
        console.print("[dim]detached (task still running on daemon)[/]")


@main.command()
@click.option("--prompt", "-p", default="Work through the backlog. Escalate anything ambiguous.")
@click.option("--module", "-M", default=None, help="Scope the supervisor to one module.")
@click.option("--all-modules", is_flag=True, help="One supervisor per module in modules.yaml, in parallel.")
@click.option("--auto", is_flag=True, hidden=True, help="Deprecated (v0.23: per-stage reports are gone; runs always act on their own RESULT).")
@click.option("--url", default=DEFAULT_URL)
def work(prompt: str, module: str | None, all_modules: bool, auto: bool, url: str) -> None:
    """Start the supervisor on the backlog (BACKLOG.md in cwd)."""
    from .config_file import load_modules
    from pathlib import Path as _P
    targets: list[str | None]
    if all_modules:
        mods = [m["name"] for m in load_modules(_P.cwd())]
        if not mods:
            console.print("[red]no .agentickit/modules.yaml found[/]"); sys.exit(1)
        targets = mods
    else:
        targets = [module]
    for m in targets:
        title = f"work the backlog" + (f" [{m}]" if m else "")
        r = httpx.post(f"{url}/api/tasks",
                       json={"title": title, "agent": "supervisor", "prompt": prompt,
                             "module": m, "native": True, "auto": auto},
                       timeout=5.0)
        r.raise_for_status()
        task = r.json()
        console.print(f"[bold]team started[/] task={task['id']}"
                      + (f"  module=[cyan]{m}[/]" if m else "") + "  — watch the dashboard")


@main.command()
@click.option("--url", default=DEFAULT_URL)
def backlog(url: str) -> None:
    """Show the parsed backlog as the supervisor sees it."""
    r = httpx.get(f"{url}/api/backlog", timeout=3.0)
    r.raise_for_status()
    data = r.json()
    if not data["exists"]:
        console.print(f"[red]no BACKLOG.md at {data['path']}[/]")
        return
    table = Table(title="Backlog")
    for col in ("id", "status", "pri", "title", "deps", "epic"):
        table.add_column(col)
    for t in data["tickets"]:
        table.add_row(t["id"], t["status"], t["pri"], t["title"][:50],
                      ",".join(t["deps"]), t["epic"][:20])
    console.print(table)


def _print_event(e: dict) -> None:
    t = e.get("type", "?")
    agent = e.get("agent") or "-"
    data = e.get("data", {})
    colors = {
        "agent.started": "cyan",
        "agent.completed": "green",
        "agent.failed": "red",
        "tool.called": "yellow",
        "handoff.requested": "magenta",
        "task.completed": "bold green",
        "task.failed": "bold red",
    }
    c = colors.get(t, "white")
    detail = ""
    if t == "agent.tool_called":
        detail = f"{data.get('tool')}({json.dumps(data.get('input', {}))[:80]})"
    elif t == "agent.completed":
        detail = f"{data.get('output_chars', 0)} chars via {data.get('backend', '?')}"
    elif t == "handoff.requested":
        detail = f"{data.get('from')} → {data.get('to')} [{data.get('mode')}]"
    elif data:
        detail = json.dumps(data)[:120]
    console.print(f"[{c}]{t:24}[/] [dim]{agent:20}[/] {detail}")


@main.command()
@click.argument("agent")
@click.argument("model_name", required=False)
def model(agent: str, model_name: str | None) -> None:
    """Show or set an agent's model tier (edits its YAML)."""
    from .config import find_agents_dir
    import yaml as _yaml
    d = find_agents_dir()
    f = d / f"{agent}.yaml"
    if not f.exists():
        console.print(f"[red]no agent file {f}[/]"); sys.exit(1)
    data = _yaml.safe_load(f.read_text())
    if not model_name:
        console.print(f"{agent}: model=[cyan]{data.get('model') or '(backend default)'}[/]"
                      f"  backend={data.get('backend','auto')}")
        return
    data["model"] = model_name
    f.write_text(_yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    console.print(f"[green]{agent} → model={model_name}[/]  (daemon: POST /api/agents/reload or restart)")


@main.command()
@click.argument("action", type=click.Choice(["on", "off", "status"]))
@click.option("--limit", type=int, default=None, help="Set max agent runs per 5h.")
@click.option("--url", default=DEFAULT_URL)
def budget(action: str, limit: int | None, url: str) -> None:
    """Budget guard: on / off / status."""
    if action == "status":
        r = httpx.get(f"{url}/api/budget", timeout=3.0); r.raise_for_status()
        b = r.json()
        state = "[green]ON[/]" if b["enabled"] else "[dim]off[/]"
        console.print(f"budget {state}  used {b['used_5h']}/{b['limit']} runs in last 5h")
        return
    body = {"enabled": action == "on"}
    if limit is not None:
        body["max_agent_runs_per_5h"] = limit
    r = httpx.post(f"{url}/api/budget", json=body, timeout=3.0); r.raise_for_status()
    console.print(f"[green]budget {action}[/]  {r.json()}")


@main.command()
@click.option("--prompt", "-p", required=True, help="Brain-dump of the epic/work to plan.")
@click.option("--url", default=DEFAULT_URL)
def plan(prompt: str, url: str) -> None:
    """Ticket-writer: expands a brain-dump into BACKLOG.md tickets (needs Claude backend)."""
    r = httpx.post(f"{url}/api/tasks",
                   json={"title": "plan: expand backlog", "agent": "planner", "prompt": prompt, "native": True},
                   timeout=5.0)
    r.raise_for_status()
    console.print(f"[bold]planner started[/] task={r.json()['id']} — it will edit BACKLOG.md directly")


@main.command()
@click.option("--url", default=DEFAULT_URL)
def retro(url: str) -> None:
    """Supervisor retro: analyse recent escalations/rejections, propose prompt improvements."""
    r = httpx.get(f"{url}/api/events/notable", timeout=5.0); r.raise_for_status()
    events = r.json()
    if not events:
        console.print("[dim]no notable events yet — run some tasks first[/]"); return
    import json as _json
    digest = "\n".join(
        f"[{e['type']}] agent={e.get('agent') or '-'} {_json.dumps(e['data'])[:220]}"
        for e in events)
    p = ("Here are recent notable orchestration events (escalations, rejections, failures, "
         "decisions):\n\n" + digest +
         "\n\nAnalyse the failure patterns. Propose concrete improvements to the supervisor's "
         "system prompt (.agentickit/agents/supervisor.yaml) as a unified diff plus a short "
         "rationale per change. Do NOT apply changes; output the diff for human review.")
    r = httpx.post(f"{url}/api/tasks",
                   json={"title": "supervisor retro", "agent": "retro", "prompt": p, "native": True}, timeout=5.0)
    r.raise_for_status()
    console.print(f"[bold]retro started[/] task={r.json()['id']} — diff will be in the task output")


@main.command()
@click.argument("gate_id")
@click.option("--reject", is_flag=True)
@click.option("--message", "-m", default="")
@click.option("--name", "name", default="", help="approver name (asked when named approvers are set up)")
@click.option("--url", default=DEFAULT_URL)
def gate(gate_id: str, reject: bool, message: str, name: str, url: str) -> None:
    """Approve/reject a pending merge gate (see `afk gates`)."""
    body = {"approved": not reject, "message": message}
    r = httpx.post(f"{url}/api/gates/{gate_id}/decide", json=body, timeout=30.0)
    if r.status_code == 401:   # v0.57: named approvers — sign with your name and PIN
        name = name or click.prompt("approver name")
        pin = click.prompt(f"PIN for {name}", hide_input=True)
        r = httpx.post(f"{url}/api/gates/{gate_id}/decide", json={**body, "name": name, "pin": pin}, timeout=30.0)
    if r.status_code >= 400:
        try:
            why = r.json().get("detail")
        except Exception:
            why = r.text
        raise click.ClickException(f"gate {gate_id}: {why}")
    j = r.json()
    if j.get("status") == "pending" and j.get("needed"):
        console.print(f"[yellow]approval {len(j.get('approvals') or [])} of {j['needed']} recorded[/] — a second person must approve")
        return
    console.print(f"[green]{'rejected' if reject else 'approved'}[/] gate {gate_id}")


@main.command()
@click.option("--url", default=DEFAULT_URL)
def gates(url: str) -> None:
    """List pending merge gates."""
    r = httpx.get(f"{url}/api/gates", timeout=3.0); r.raise_for_status()
    pend = r.json()
    if not pend:
        console.print("[dim]no pending gates[/]"); return
    for g in pend:
        console.print(f"  [bold]{g['id']}[/]  {g['command'][:80]}  [dim]{g['cwd']}[/]")


@main.command()
@click.option("--run", is_flag=True, help="Also launch immediately (on this OS) after generating.")
def launch(run: bool) -> None:
    """Generate one-click launcher files (macOS .command + Windows .bat) for this project."""
    import platform, subprocess
    from pathlib import Path
    from .launcher import generate, current_os_file
    res = generate(Path.cwd())
    console.print("[bold]Generated launchers[/] (terminals inferred"
                  + (" from launch.yaml" if (Path.cwd()/'.agentickit'/'launch.yaml').exists()
                     else " from modules.yaml") + "):")
    for t in res["terminals"]:
        console.print(f"  • [cyan]{t['title']}[/]  →  {t['cmd']}")
    console.print(f"\n  macOS:   [green]{res['mac'].name}[/]  (double-click in Finder)")
    console.print(f"  Windows: [green]{res['win'].name}[/]  (double-click; needs Windows Terminal)")
    f = current_os_file(res)
    if run and f:
        console.print(f"\n[bold]launching[/] {f.name} …")
        if platform.system() == "Darwin":
            subprocess.run(["open", str(f)])
        elif platform.system() == "Windows":
            subprocess.run(["cmd", "/c", str(f)])
    elif run:
        console.print("[yellow]--run not supported on this OS; open the file manually.[/]")


@main.command()
@click.argument("task_id")
@click.option("--url", default=DEFAULT_URL)
def stop(task_id: str, url: str) -> None:
    """Stop a live task (kills its claude run) or settle a stale 'running' row."""
    r = httpx.post(f"{url}/api/tasks/{task_id}/stop", timeout=5.0)
    if r.status_code == 409:
        console.print(f"[yellow]{r.json().get('detail')}[/]"); return
    r.raise_for_status()
    console.print(f"[green]stopped[/] {task_id} ({r.json().get('how')})")


@main.command()
@click.argument("task_id")
@click.option("--url", default=DEFAULT_URL)
def retry(task_id: str, url: str) -> None:
    """Re-run a finished/failed task (native tasks re-run in place)."""
    r = httpx.post(f"{url}/api/tasks/{task_id}/retry", timeout=5.0)
    if r.status_code in (409, 423):
        console.print(f"[yellow]{r.json().get('detail')}[/]"); return
    r.raise_for_status()
    console.print(f"[green]retrying[/] task={r.json()['id']}")


@main.command()
@click.argument("action", type=click.Choice(["pause", "resume", "status"]))
@click.option("--url", default=DEFAULT_URL)
def queue(action: str, url: str) -> None:
    """Pause/resume the task queue (blocks new tasks, incl. scheduled), or show state."""
    if action == "status":
        r = httpx.get(f"{url}/api/queue", timeout=3.0); r.raise_for_status()
        p = r.json()["paused"]
        console.print(f"queue is [{'red' if p else 'green'}]{'PAUSED' if p else 'running'}[/]")
        return
    r = httpx.post(f"{url}/api/queue/{action}", timeout=3.0); r.raise_for_status()
    console.print(f"[green]queue {action}d[/]")


@main.command(name="strip")
@click.option("--keep", default="core", help="Tiers to keep, comma-separated: core | core,pro.")
@click.option("--audit", is_flag=True, help="Only list the core → feature imports that block a strip.")
@click.option("--out", "out_dir", default="", help="Empty folder (outside the kit) to write the stripped copy to.")
@click.option("--profile", default="", help="A named build instead of --keep: share.")
@click.option("--source", default="", help="With --profile: the git URL the build updates from.")
@click.option("--tracker", default="", help="With --profile: the GitHub URL issues go to.")
def strip(keep: str, audit: bool, out_dir: str, profile: str, source: str, tracker: str) -> None:
    """A public build without the dropped tiers' features: copies the kit to --out, removes their plugin folders,
    modules, registry entries and tests, then lists every leftover trace. The kit itself is never changed."""
    from . import strip as _st
    tiers = [t.strip() for t in keep.split(",") if t.strip()]
    if profile and profile not in _st.PROFILES:
        raise click.ClickException(f"unknown profile {profile} (known: {', '.join(_st.PROFILES)})")
    ids = _st.profile_ids(profile) if profile else None
    pl = _st.plan(tiers, keep_ids=ids)
    au = _st.audit_ids(ids) if profile else _st.audit()
    rows = [(fid, hits) for fid, hits in au.items() if hits and (audit or fid in pl["drop"])]
    for fid, hits in rows:
        console.print(f"[yellow]{fid}[/] is imported by core in {len(hits)} place(s):")
        for h in hits[:12]:
            console.print(f"   {h['file']}:{h['line']}  ← {h['module']}")
        if len(hits) > 12:
            console.print(f"   … +{len(hits) - 12}")
    if not rows:
        console.print("[green]audit clean[/] — core imports no switchable feature")
    if audit:
        return
    if pl["blocked"]:
        raise click.ClickException("not stripped: route those imports through ext.py first (see above)")
    if not out_dir:
        console.print(f"would remove: {', '.join(pl['folders'] + pl['modules'])}  (give --out DIR to build)")
        return
    try:
        r = _st.build(_st.kit_root(), tiers, Path(out_dir), profile=profile, source=source, tracker=tracker)
    except ValueError as e:
        raise click.ClickException(str(e))
    console.print(f"[green]built[/] {out_dir} · dropped {', '.join(r['drop'])} · {len(r['removed'])} files/folders · "
                  f"{len(r['tests_removed'])} test files")
    for ln in r.get("private", [])[:40]:
        console.print(f"   [red]private[/] {ln}")
    if r.get("private"):
        console.print(f"[red]{len(r['private'])} private name(s) left — not ready to publish[/]")
    for ln in r["leftovers"][:40]:
        console.print(f"   [yellow]leftover[/] {ln}")
    console.print(("[green]no traces left[/]" if not r["leftovers"] else f"[yellow]{len(r['leftovers'])} leftover line(s)[/]")
                  + " — next: run the tests in the copy (PYTHONPATH=src python -m pytest tests/unit)")


@main.command()
@click.argument("action", type=click.Choice(["run", "add", "remove", "list", "install", "uninstall", "once"]), default="run")
@click.option("--port", default=7777, type=int, help="Daemon port (add/remove).")
@click.option("--interval", default=30, type=int, help="Seconds between checks (run).")
def watch(action: str, port: int, interval: int) -> None:
    """v0.20 (#7): keep daemons alive. `add` remembers this repo + port; `run` (default) pings every remembered
    daemon and restarts one that misses two checks; `install` registers the watcher with Task Scheduler /
    launchd / systemd --user so it survives logout; `once` is a single check (for cron)."""
    from . import watch as _w
    if action == "add":
        items = _w.add(Path.cwd(), port); console.print(f"[green]watching[/] {Path.cwd()} :{port} ({len(items)} daemon(s) on the list)"); return
    if action == "remove":
        items = _w.remove(port); console.print(f"removed :{port} ({len(items)} left)"); return
    if action == "list":
        for d in _w.listing():
            console.print(f":{d['port']}  {d['workdir']}  {'[green]up[/]' if _w.ping(int(d['port'])) else '[red]down[/]'}")
        if not _w.listing():
            console.print("nothing on the list — run `afk watch add` in a repo")
        return
    if action == "install":
        console.print(_w.install()); return
    if action == "uninstall":
        console.print(_w.uninstall()); return
    if not _w.listing():
        console.print("[yellow]nothing to watch[/] — run `afk watch add` in each repo first"); return
    console.print(f"watching {len(_w.listing())} daemon(s) every {interval}s · log {_w.LOG}")
    _w.loop(interval=interval, once=(action == "once"))


@main.command()
@click.argument("action", type=click.Choice(["install", "remove", "show"]))
@click.option("--url", default=DEFAULT_URL, help="Daemon the hooks post to.")
def hooks(action: str, url: str) -> None:
    """v0.17: observe sessions you start by hand. `install` merges http hooks into ~/.claude/settings.json
    (SessionStart/End, compaction, subagents, PostToolUse, Stop → this daemon, observe-only, 5 s timeouts,
    non-blocking on failure). `remove` takes them out again. `show` prints the snippet."""
    import os
    from . import hooks as _hooks
    snippet = _hooks.global_settings_snippet(url)
    if action == "show":
        console.print_json(json.dumps(snippet))
        return
    cfg_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
    sp = cfg_dir / "settings.json"
    try:
        cur = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    except Exception as ex:
        console.print(f"[red]cannot parse {sp}: {ex}[/] — fix it by hand first"); sys.exit(1)
    hk = cur.setdefault("hooks", {})
    mark = "/api/hooks/foreign/"
    changed = 0
    for ev, groups in list(hk.items()):   # strip any earlier afkLite foreign hooks first
        kept = []
        for g in groups:
            hs = [h for h in (g.get("hooks") or []) if mark not in str(h.get("url", ""))]
            if len(hs) != len(g.get("hooks") or []):
                changed += 1
            if hs:
                kept.append({**g, "hooks": hs})
        if kept:
            hk[ev] = kept
        else:
            hk.pop(ev, None)
    if action == "install":
        for ev, groups in snippet["hooks"].items():
            hk.setdefault(ev, []).extend(groups); changed += 1
    if not hk:
        cur.pop("hooks", None)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    console.print(f"[green]{'installed' if action == 'install' else 'removed'}[/] afkLite foreign-session hooks in {sp} ({changed} change(s)). "
                  "They post to the daemon only; a daemon that is down is a silent no-op.")


@main.command()
@click.option("--url", default=DEFAULT_URL)
def daemons(url: str) -> None:
    """List every live afkLite daemon across your repos."""
    r = httpx.get(f"{url}/api/daemons", timeout=5.0); r.raise_for_status()
    ds = r.json()
    if not ds:
        console.print("[dim]no live daemons registered[/]"); return
    table = Table(title="Live daemons")
    for col in ("port", "workdir", "live", "paused", "uptime_s", "reachable"):
        table.add_column(col)
    for d in ds:
        table.add_row(str(d.get("port")), str(d.get("workdir", ""))[:48],
                      str(d.get("live_runs", "?")), str(d.get("queue_paused", "?")),
                      str(d.get("uptime_s", "?")), "✓" if d.get("reachable") else "✗")
    console.print(table)


@main.command()
@click.option("--url", default=DEFAULT_URL)
def stats(url: str) -> None:
    """Project state at a glance: backlog progress, branch, tokens, tasks, budget."""
    r = httpx.get(f"{url}/api/stats", timeout=5.0); r.raise_for_status()
    s = r.json()
    pr = s["progress"]; g = s["git"]; tk = s["tokens"]; at = tk["all_time"]
    console.print(f"[bold]progress[/] {pr['done']}/{pr['total']} done ({pr['percent']}%) · "
                  f"wip {pr['by_status']['in_progress']} · blocked {pr['by_status']['blocked']}")
    console.print(f"[bold]git[/] ⎇ {g['branch']}" + (f" ●{g['dirty_files']}" if g['dirty_files'] else ""))
    console.print(f"[bold]tokens[/] live {tk['live_in']+tk['live_out']} · "
                  f"all {at.get('tokens_in',0)+at.get('tokens_out',0)} · ${at.get('cost_usd',0)}")
    b = s["budget"]
    console.print(f"[bold]budget[/] {'on' if b['enabled'] else 'off'} {b['used_5h']}/{b['limit']} (5h) · "
                  f"queue {'PAUSED' if s['queue_paused'] else 'running'}")


@main.command(name="taskjson", context_settings={"ignore_unknown_options": True})
@click.argument("subcommand")
@click.argument("path")
@click.option("--force", is_flag=True, help="Re-seal a tampered document (seal only).")
def taskjson_cmd(subcommand: str, path: str, force: bool) -> None:
    """Task JSON tools (UPGRADES §45): seal | check | summary <path>.

    check exits 1 = invalid, 2 = valid but not all items pass, 0 = all green.
    """
    from . import taskjson as _tj
    argv = [subcommand, path] + (["--force"] if force else [])
    raise SystemExit(_tj.cli(argv))


# v0.62: commands of switchable features come from their plugins (a stripped build simply lacks them)
from . import ext as _ext  # noqa: E402
_ext.cli(main)


if __name__ == "__main__":
    main()


@main.command(name="bug")
@click.argument("title")
@click.option("--actual", default="", help="What happens.")
@click.option("--expected", default="", help="What should happen.")
@click.option("--step", "steps", multiple=True, help="A step to reproduce (repeat for several).")
@click.option("--where", default="", help="Page, URL, file or command.")
@click.option("--log", "log_file", type=click.Path(exists=True, dir_okay=False), default=None, help="A log file: its path and last lines go in the ticket.")
@click.option("--pri", default="P1", type=click.Choice(["P0", "P1", "P2"]))
@click.option("--module", default="", help="module: line, when the project has modules.")
@click.option("--skills", default="", help="skills: line (a, b or coder=a; reviewer=b).")
def bug_cmd(title, actual, expected, steps, where, log_file, pri, module, skills) -> None:
    """v0.73.13: add a bug ticket to BACKLOG.md from the terminal (epic BUGS, kind bug), in the report-bug format."""
    from .backlog import load_backlog
    p = Path.cwd() / "BACKLOG.md"
    if not p.exists():
        raise click.ClickException("no BACKLOG.md here — run it in the project folder")
    d = []
    if actual or expected:
        d.append("why: " + " — ".join(x for x in (f"actual: {actual}" if actual else "", f"expected: {expected}" if expected else "") if x))
    d += [f"step {i}: {s}" for i, s in enumerate(steps, 1)]
    if where:
        d.append(f"where: {where}")
    if log_file:
        lf = Path(log_file).resolve()
        tail = [x for x in lf.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()][-12:]
        d.append(f"log: {lf.as_posix()} (Read it; last lines below)")
        d += [f"| {x[:200]}" for x in tail]
    d += ["• reproduce it first (a failing test when it can be tested), then fix it",
          f"• {'the steps give: ' + expected if expected else 'the steps no longer show the bug'}", "• a regression test covers it",
          "kind: bug"]
    if module:
        d.append(f"module: {module}")
    if skills:
        d.append(f"skills: {skills}")
    bl = load_backlog(p)
    tid = bl.add_ticket(title, epic="BUGS", pri=pri, detail=d, epic_title="Bugs")
    bl.save()
    console.print(f"[green]added[/] {tid}  {load_backlog(p).get(tid).title}")
