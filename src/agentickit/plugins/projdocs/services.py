"""Docs → plan services (see ext.py): the answer hook, the brief's docs list, `afk bootstrap` / `afk docs`, init's prompt."""
from __future__ import annotations

from pathlib import Path

FEATURE = "projdocs"


def _answer(w, cid, answer, me):
    from ...projdocs import answer as _a
    return _a(w, cid, answer, me)


def _docs_brief(w, ticket_id):
    from ...projdocs import listing
    docs = listing(w)["docs"]
    if not docs:
        return ("project docs", "")
    lines = [f"- `{x.get('text') or x['path']}`" + (f" (text of {x['path']})" if x.get("text") else "") for x in docs[:20]]
    return ("project docs", "The project's own documents — read the ones that bear on this ticket:\n" + "\n".join(lines))


_docs_brief.order = 40   # after the older sections: their prompt prefix stays stable


def _ask_where(click, f, w):
    from ...projdocs import _inside
    if _inside(w, f):
        return "repo"
    a = click.prompt(f"  {f.name:<28} [c]ommit to docs/ or keep [p]rivate?", type=click.Choice(["c", "p"]), default="c",
                     show_choices=False)
    return "docs" if a == "c" else "private"


def intake(w, paths, where: str = "", interactive: bool = True, echo=print) -> list[dict]:
    """Paths → the docs list. where '' asks per file (interactive) or commits."""
    import click
    from ... import projdocs as pd
    files, bad = pd.expand(paths)
    for b in bad:
        echo(f"  ! {b}")
    out = []
    for f in files:
        wh = where or (_ask_where(click, f, Path(w)) if interactive else "docs")
        try:
            e = pd.add_file(w, f, "docs" if wh == "repo" else wh)
        except ValueError as ex:
            echo(f"  ! {ex}")
            continue
        echo(f"  {f.name:<28} " + {"repo": "in the repo — used in place", "docs": f"→ {e['path']} (committed)",
                                   "private": f"→ {e['path']} (private, never committed)"}[e["where"]]
             + (" · text copy made" if e.get("text") else ""))
        out.append(e)
    return out


def review(w, echo=print, ask=True) -> None:
    """Print the ready plan; ask add / revise / discard / later."""
    import click
    from ... import projdocs as pd
    st = pd.state(w)
    if st.get("state") != "ready":
        echo(f"no plan ready ({st.get('state')}{': ' + st['error'] if st.get('error') else ''})")
        return
    p = st["plan"]
    tk = p.get("tickets") or []
    done = sum(1 for t in tk if str(t.get("status")).lower() == "done")
    echo(f"\n✓ plan ready: {len(tk)} tickets in {len(p.get('epics') or [])} epics ({len(tk) - done} todo · {done} done) · "
         f"{len(p.get('questions') or [])} question(s) · ${float(st.get('cost') or 0):.2f}")
    if st.get("outside_changes"):
        echo(f"  ! the session changed files outside .agentickit/bootstrap/: {', '.join(st['outside_changes'][:6])}")
    echo("  read it: .agentickit/bootstrap/report.md")
    for e in p.get("epics") or []:
        ts = [t for t in tk if t.get("epic") == e["id"]]
        echo(f"  {e['id']} — {e.get('name')}  ({len(ts)})")
        for t in ts[:40]:
            echo(f"     {t['id']:<8} {t.get('pri') or '':<3} {'done ' if str(t.get('status')).lower() == 'done' else ''}{t.get('title')}")
    for q in (p.get("questions") or [])[:12]:
        echo(f"  ? {q.get('id')}: {q.get('text')}")
    if not ask:
        echo("\nadd them: afk bootstrap --apply [--exclude E1-T3,…] · revise: afk bootstrap --revise \"note\" · afk bootstrap --discard")
        return
    while True:
        a = click.prompt("\nAdd these tickets to BACKLOG.md? [a]dd / [r]evise with a note / [d]iscard / [l]ater",
                         type=click.Choice(["a", "r", "d", "l"]), default="l", show_choices=False)
        if a == "l":
            echo("  later: afk bootstrap --apply · or review it on the dashboard")
            return
        if a == "d":
            pd.discard(w)
            echo("  discarded")
            return
        if a == "r":
            note = click.prompt("  your note")
            echo("drafting again…")
            pd.draft(w, note, on_line=lambda s: echo(f"  · {s}"))
            return review(w, echo, ask)
        ex = click.prompt("  untick any? ticket ids, comma-separated (Enter for none)", default="", show_default=False)
        q = click.confirm("  also queue them for auto-continue (its main lane, in this order)?", default=False)
        r = pd.apply(w, exclude=[x.strip() for x in ex.split(",") if x.strip()], queue=q)
        _said(r, echo)
        return


def _said(r, echo):
    echo(f"✓ added {r['added']} ticket(s) ({r['todo']} todo · {r['done']} done) to BACKLOG.md"
         + (f" · wrote {', '.join(r['files'])}" if r["files"] else "") + (f" · commit {r['commit']}" if r.get("commit") else ""))
    for s in r.get("skipped") or []:
        echo(f"  kept: {s}")
    if r.get("queued"):
        echo(f"  queued for auto-continue (main lane): {', '.join(r['queued'])}")
    if r["questions"]:
        echo(f"  {r['questions']} question(s) go to NEEDS YOU when the daemon runs; the tickets they hold up wait for your answers")


def after_init(w, docs=(), where: str = "", interactive: bool = True, echo=print) -> None:
    """`afk init`'s docs step."""
    import click
    from ... import projdocs as pd
    paths = list(docs)
    if not paths and interactive:
        fnd = pd.found(w)
        hint = f" (found: {', '.join(x['path'] for x in fnd)})" if fnd else ""
        s = click.prompt(f"\nDocs that describe this project?{hint} files or folders, comma-separated · Enter to skip",
                         default="", show_default=False)
        paths = [x for x in s.split(",") if x.strip()]
        if not paths and fnd and click.confirm("  use the ones found?", default=True):
            paths = [str(Path(w) / x["path"]) for x in fnd]
    if not paths:
        echo("No docs — `afk bootstrap --docs PATH` or the dashboard's setup card any time.")
        return
    if not intake(w, paths, where, interactive, echo):
        return
    if interactive and not click.confirm("Draft a plan from them now? (one Claude Code session; BACKLOG.md isn't touched yet)",
                                         default=True):
        echo("later: afk bootstrap")
        return
    if not interactive:
        echo("docs added — draft a plan: afk bootstrap")
        return
    _draft(w, "", echo)
    review(w, echo, ask=True)


def _draft(w, note, echo):
    from ... import projdocs as pd
    echo("drafting… (nothing in BACKLOG.md changes yet)")
    st = pd.draft(w, note, on_line=lambda s: echo(f"  · {s}"))
    if st.get("state") != "ready":
        echo(f"✗ draft failed: {st.get('error')}")
    return st


def _cli(group):
    import sys
    import click

    @group.command("bootstrap")
    @click.option("--docs", "docs", multiple=True, help="A document file or folder (repeat). md, txt, pdf, docx, pptx, …")
    @click.option("--commit-docs", "where", flag_value="docs", help="Copy outside docs into docs/ (committed) without asking.")
    @click.option("--private-docs", "where", flag_value="private", help="Copy outside docs into .agentickit/docs/ (never committed).")
    @click.option("--apply", "do_apply", is_flag=True, help="Add the ready plan to BACKLOG.md.")
    @click.option("--exclude", default="", help="With --apply: plan ticket ids to leave out, comma-separated.")
    @click.option("--queue", is_flag=True, help="With --apply: also put the new tickets in auto-continue's main lane.")
    @click.option("--revise", default="", help="Draft again with this note.")
    @click.option("--discard", is_flag=True, help="Throw the ready plan away.")
    @click.option("--show", is_flag=True, help="Print the ready plan.")
    @click.option("--yes", "-y", is_flag=True, help="No questions: commit outside docs, draft, and stop at the report.")
    def bootstrap(docs, where, do_apply, exclude, queue, revise, discard, show, yes):
        """Draft a plan from your docs → read the report → add it to BACKLOG.md."""
        from ... import ext as _ext, projdocs as pd
        w = Path.cwd()
        _ext.require(w, "projdocs")
        if discard:
            pd.discard(w); click.echo("discarded"); return
        if show:
            review(w, click.echo, ask=False); return
        if do_apply:
            try:
                _said(pd.apply(w, exclude=[x.strip() for x in exclude.split(",") if x.strip()], queue=queue), click.echo)
            except (RuntimeError, ValueError) as ex:
                click.echo(f"✗ {ex}"); sys.exit(1)
            return
        if not (w / ".agentickit").is_dir():
            click.echo("run `afk init` first"); sys.exit(1)
        if docs:
            intake(w, docs, where or ("docs" if yes else ""), interactive=not yes, echo=click.echo)
        ins = pd.inputs(w)
        if not ins:
            click.echo("no documents — pass --docs PATH (a file or folder), or put CLAUDE.md / docs/BRD.md / docs/TRD.md in the repo")
            sys.exit(1)
        click.echo("reading: " + ", ".join(x["path"] for x in ins))
        st = _draft(w, revise, click.echo)
        if st.get("state") != "ready":
            sys.exit(1)
        review(w, click.echo, ask=not yes and sys.stdin.isatty())

    @group.group("docs")
    def docs_group():
        """The project documents agents read (and drafts are made from)."""

    @docs_group.command("list")
    def docs_list():
        from ... import projdocs as pd
        d = pd.listing(Path.cwd())
        for x in d["docs"]:
            click.echo(f"  {x['path']:<48} {x['where']:<8} {x.get('kind')}")
        for x in d["found"]:
            click.echo(f"  {x['path']:<48} (found, not added)")
        if not d["docs"] and not d["found"]:
            click.echo("no documents — afk docs add PATH")

    @docs_group.command("add")
    @click.argument("paths", nargs=-1, required=True)
    @click.option("--commit", "where", flag_value="docs", help="Copy into docs/ (committed).")
    @click.option("--private", "where", flag_value="private", help="Copy into .agentickit/docs/ (never committed).")
    def docs_add(paths, where):
        from ... import ext as _ext
        _ext.require(Path.cwd(), "projdocs")
        intake(Path.cwd(), paths, where or "", interactive=not where and sys.stdin.isatty(), echo=click.echo)

    @docs_group.command("remove")
    @click.argument("path")
    def docs_remove(path):
        from ... import projdocs as pd
        click.echo("removed" if pd.remove(Path.cwd(), path) else "not on the list")


SERVICES = {"setup.after_init": after_init}
ANSWER = [_answer]
BRIEF = [_docs_brief]
CLI = [_cli]

TABS = [("sources", ("setup", "Project docs",
                     "The documents agents read, and drafts of a backlog made from them. Add them here or on the dashboard's "
                     "setup card; `afk bootstrap --docs PATH` does the same in a terminal."))]

SETTINGS = [
    ("git.integration_branch",
     dict(path="setup.model", tab="setup", kind="str", default="",
          label="Draft model",
          hint="The model for a draft from your docs (`claude --model`). Empty: Claude Code's default.", example="opus")),
    ("setup.model",
     dict(path="setup.max_minutes", tab="setup", kind="int", default=25, min=3, max=120,
          label="Stop a draft after (minutes)", hint="A draft that runs longer is stopped; nothing was added.")),
]
DEFAULTS = {"setup": {"model": "", "max_minutes": 25}}
