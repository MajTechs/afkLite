"""v0.26 `afk migrate`: move a project set up before the AgenticKit rename onto the new names.

Moves the old state folder to `.agentickit/`, and rewrites the old names in the files the kit owns:
  config / modules / schedules / launch yaml   old folder paths and env-var names
  secrets.env                                   key names only (values are never read out or printed)
  .agentickit/**/*.json                         branch names, folder paths, skills source id
  .claude/settings*.json                        hook script names, folder paths, env names
  .claude/hooks/<old>_*.py                      replaced by the kit's afk_*.py (old copies backed up)
  .claude/agents/*.md, .claude/skills/**        unedited kit templates updated; edited ones get the names rewritten
  .gitignore                                    folder name
  git                                           core.hooksPath, worktree links (`git worktree repair`),
                                                kit branches renamed to afk/<name>
Append-only logs (*.jsonl, the journal's hash chain) and the event database are moved as they are.
A backup of every rewritten file goes to `.agentickit/migrated-backup/`. Stop the daemon first.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
from pathlib import Path

from . import legacy as L



_CMDS = ("init doctor agents skills kill health fallback journal audit-prompts up status run work backlog model budget "
         "plan retro gate gates bootstrap launch stop retry queue watch hooks daemons stats taskjson migrate").split()
_OLDW = L.OLD_DIR[1:]
_RX = [
    (re.compile(re.escape(L.OLD_SIDECAR)), ".agentickit-new"),
    (re.compile(re.escape(L.OLD_DIR) + r"\b"), L.NEW_DIR),
    (re.compile(re.escape(L.OLD_ENV)), L.NEW_ENV),
    (re.compile(r"\b" + re.escape(L.OLD_HOOK) + r"(gate|done_gate|hygiene|postedit|report)\b"), L.NEW_HOOK + r"\1"),
    (re.compile(r"\b" + re.escape(L.OLD_BRANCH) + r"(ticket-|module-)"), L.NEW_BRANCH + r"\1"),
    (re.compile(r"\bstart-" + _OLDW + r"\.(bat|command)\b"), r"start-agentickit.\1"),
    (re.compile(r"\b" + _OLDW + r" (" + "|".join(map(re.escape, _CMDS)) + r")\b"), r"afk \1"),
    (re.compile(r"`" + _OLDW + r"`"), "`afk`"),
    (re.compile(r"\b" + _OLDW + r"\b(?![/_.\-])", re.I), "AgenticKit"),
    (re.compile(r"\b" + re.escape(L.PREV_HOOK) + r"(gate|done_gate|hygiene|postedit|report)\b"), L.NEW_HOOK + r"\1"),
    (re.compile(r"\b" + re.escape(L.PREV_BRANCH) + r"(ticket-|module-)"), L.NEW_BRANCH + r"\1"),
    (re.compile(r"\b" + L.PREV_CMD + r" (" + "|".join(map(re.escape, _CMDS)) + r")\b"), r"afk \1"),
    (re.compile(r"`" + L.PREV_CMD + r"`"), "`afk`"),
]


def _swap(text: str) -> str:
    for r, b in _RX:
        text = r.sub(b, text)
    return text


def _git(w: Path, *args: str) -> tuple[int, str]:
    try:
        p = _bounded(["git", *args], cwd=str(w), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def migrate(workdir: Path, dry_run: bool = False) -> dict:
    """{ok, steps: [str], error}."""
    w = Path(workdir)
    old, new = w / L.OLD_DIR, w / L.NEW_DIR
    steps: list[str] = []
    prev = L.prev_present(w) or L.half_migrated(w)   # half: an earlier migrate stopped part-way; every step below is safe to repeat
    if not old.is_dir() and not prev:
        # v0.27: a project migrated by an earlier build left the move uncommitted — finish that
        c = "" if dry_run else commit_migration(w, only_if_moved=True)
        return {"ok": True, "steps": [c] if c else ["nothing to migrate"], "error": ""}
    if old.is_dir() and new.exists():
        return {"ok": False, "steps": [], "error": f"both {L.OLD_DIR}/ and {L.NEW_DIR}/ exist — merge them by hand"}
    if dry_run:
        return {"ok": True, "steps": [f"would move {L.OLD_DIR}/ to {L.NEW_DIR}/ and rewrite the old names" if old.is_dir()
                                      else "would rename the early-v0.26 hook, branch and command names"], "error": ""}
    if old.is_dir():
        try:
            old.rename(new)
        except OSError as e:
            return {"ok": False, "steps": [], "error": f"could not move {L.OLD_DIR}/ ({e}) — is the daemon still running? Stop it first"}
        steps.append(f"moved {L.OLD_DIR}/ → {L.NEW_DIR}/")
    new.mkdir(exist_ok=True)
    bak = new / "migrated-backup"
    bak.mkdir(exist_ok=True)

    def rewrite(p: Path, label: str) -> None:
        try:
            s = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return
        t = s.replace(f'"source": "{L.OLD_SOURCE}"', '"source": "agentickit"') if p.name == "skills.lock.json" else s
        t = _swap(t)
        if t != s:
            rel = p.relative_to(w)
            dst = bak / str(rel).replace("/", "__").replace("\\", "__")
            shutil.copy2(p, dst)
            p.write_text(t, encoding="utf-8")
            steps.append(f"rewrote {label or rel}")

    _TXT = {".yaml", ".yml", ".md", ".json", ".example", ".txt", ".py", ".sh", ".toml"}
    skip = {bak, new / "worktrees"}
    for p in sorted(new.rglob("*")):
        if p.is_file() and p.suffix in _TXT and p.name != "secrets.env" and not any(x in p.parents for x in skip):
            rewrite(p, "")
    sec = new / "secrets.env"
    if sec.exists():
        # bytes, not text: the file may not be UTF-8 (Notepad saves ANSI); values are never decoded or changed
        old_k, new_k = L.OLD_ENV.encode(), L.NEW_ENV.encode()
        out, n = [], 0
        for ln in sec.read_bytes().splitlines(keepends=True):
            if ln.lstrip().startswith(old_k):
                ln = ln.replace(old_k, new_k, 1); n += 1
            elif ln.lstrip().startswith(b"#"):
                try:
                    ln = _swap(ln.decode("utf-8")).encode("utf-8")
                except UnicodeDecodeError:
                    pass
            out.append(ln)
        if n:
            sec.write_bytes(b"".join(out))
            steps.append(f"renamed {n} key(s) in {L.NEW_DIR}/secrets.env (values untouched)")
    gi_inner = new / ".gitignore"
    if gi_inner.exists():
        rewrite(gi_inner, "")

    cl = w / ".claude"
    for name in ("settings.json", "settings.local.json"):
        if (cl / name).exists():
            rewrite(cl / name, "")
    hooks = cl / "hooks"
    if hooks.is_dir():
        from .paths import templates_dir
        for oldh in sorted(list(hooks.glob(L.OLD_HOOK + "*.py")) + list(hooks.glob(L.PREV_HOOK + "*.py"))):
            pre = L.OLD_HOOK if oldh.name.startswith(L.OLD_HOOK) else L.PREV_HOOK
            shutil.move(str(oldh), str(bak / oldh.name))
            src = templates_dir() / "hooks" / (L.NEW_HOOK + oldh.name[len(pre):])
            if src.exists():
                shutil.copy2(src, hooks / src.name)
                steps.append(f"hook {oldh.name} → {src.name}")
            else:
                steps.append(f"hook {oldh.name} backed up (no new kit version)")
    if (cl / "agents").is_dir():
        from .agents_sync import sync
        for r in sync(w):
            if r["action"] in ("add", "update"):
                steps.append(f"agent {r['name']}: {r['action']}")
        for p in sorted((cl / "agents").glob("*.md")):
            rewrite(p, "")
        for side in (cl / "agents").glob("*.md" + L.OLD_SIDECAR):
            side.rename(side.with_name(side.name.replace(L.OLD_SIDECAR, ".agentickit-new")))
    # skills: an unedited kit skill stays "unedited" after the rewrite (its lock hash follows it)
    import json as _json
    from .skills import digest as _sdig
    lockp = new / "skills.lock.json"
    try:
        lock = _json.loads(lockp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        lock = {}
    lock_changed = False
    for sub in ("skills", "commands"):
        if (cl / sub).is_dir():
            for p in sorted((cl / sub).rglob("*")):
                if not (p.is_file() and p.suffix in (".md", ".sh", ".py", ".json", ".txt")):
                    continue
                entry = None
                if sub == "skills":
                    rel_parts = p.relative_to(cl / "skills").parts
                    entry = ((lock.get("skills") or {}).get(rel_parts[0]) or {}).get("files") if len(rel_parts) > 1 else None
                    rel = "/".join(rel_parts[1:])
                before = _sdig(p.read_bytes())
                rewrite(p, "")
                if entry is not None and entry.get(rel) == before:
                    after = _sdig(p.read_bytes())
                    if after != before:
                        entry[rel] = after; lock_changed = True
    if lock_changed:
        lockp.write_text(_json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sub in ("wiki", "tools"):
        d = w / ".brain" / sub
        if d.is_dir():
            for p in sorted(d.rglob("*")):
                if p.is_file() and p.suffix in (".md", ".py", ".json", ".yaml"):
                    rewrite(p, "")
    gi = w / ".gitignore"
    if gi.exists():
        rewrite(gi, "")
    olds = [w / f"start-{L.OLD_DIR[1:]}.{ext}" for ext in ("bat", "command")]
    if prev:
        olds += [w / f"start-agentickit.{ext}" for ext in ("bat", "command")]
    if any(p.exists() for p in olds):
        for p in olds:
            if p.exists():
                shutil.move(str(p), str(bak / p.name))
        try:
            from .launcher import generate
            generate(w)
            steps.append("launchers → start-agentickit.bat / .command")
        except Exception as e:
            steps.append(f"old launchers backed up; regenerate with `afk launch` ({e})")

    # git: hooks path, worktree links, kit branches
    rc, hp = _git(w, "config", "--get", "core.hooksPath")
    if rc == 0 and L.OLD_DIR in hp:
        _git(w, "config", "core.hooksPath", hp.replace(L.OLD_DIR, L.NEW_DIR))
        steps.append("git core.hooksPath updated")
    wt = new / "worktrees"
    if wt.is_dir():
        dirs = [str(d) for d in wt.iterdir() if d.is_dir()]
        if dirs:
            rc, out = _git(w, "worktree", "repair", *dirs)
            steps.append(f"git worktree repair ({len(dirs)}): {'ok' if rc == 0 else out[-200:]}")
    for pref in (L.OLD_BRANCH, L.PREV_BRANCH):
        rc, out = _git(w, "for-each-ref", "--format=%(refname:short)", "refs/heads/" + pref)
        if rc != 0:
            continue
        for b in [x for x in out.splitlines() if x.startswith(pref)]:
            nb = L.NEW_BRANCH + b[len(pref):]
            rc2, o2 = _git(w, "branch", "-m", b, nb)
            steps.append(f"branch {b} → {nb}" if rc2 == 0 else f"branch {b} kept ({o2[-120:]})")
    st = remove_legacy_task(w)
    if st:
        steps.append(st)
    c = commit_migration(w)
    if c:
        steps.append(c)
    return {"ok": True, "steps": steps, "error": ""}


def remove_legacy_task(workdir: Path) -> str:
    """v0.55.2: pre-rename builds installed a Windows scheduled task, "<old name> Notify", that runs
    `wscript <project>\\<old folder>\\notify-launch.vbs`. After the rename that script is gone and Windows shows
    "can not find script" every few minutes. Remove the task when it points at this project's old folder."""
    import os
    import subprocess
    if os.name != "nt":
        return ""
    old = L.OLD_DIR[1:]
    task = old[:5].capitalize() + old[5:].capitalize() + " Notify"
    try:
        r = subprocess.run(["schtasks", "/Query", "/TN", task, "/XML"], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            return ""
        xml = r.stdout.replace("\\\\", "\\").lower()
        if "notify-launch.vbs" not in xml or str(Path(workdir) / L.OLD_DIR).lower() not in xml:
            return ""
        d = subprocess.run(["schtasks", "/Delete", "/F", "/TN", task], capture_output=True, text=True, timeout=20)
        return f"removed the old \"{task}\" scheduled task (its script was gone)" if d.returncode == 0 else ""
    except Exception:
        return ""


_NEVER_STAGE = ("secrets.env", ".env")


def _secretish(path: str) -> bool:
    n = path.rsplit("/", 1)[-1].lower()
    return n in _NEVER_STAGE or n.endswith(".env") or "secret" in n or n.endswith((".key", ".pem"))


def commit_migration(workdir: Path, only_if_moved: bool = False) -> str:
    """v0.27: commit what the migration changed, so the merge gate's clean-checkout check passes.
    Only kit-owned paths are staged: tracked files of the old state folder (moved to the new one),
    files listed in migrated-backup/, .claude/ and the launchers. Secret files are never staged.
    Anything else you had uncommitted stays as it was. Returns a step line, or ""."""
    w = Path(workdir)
    if _git(w, "rev-parse", "--is-inside-work-tree")[0] != 0:
        return ""
    rc, out = _git(w, "status", "--porcelain", "-z")          # tracked changes only
    if rc != 0:
        return ""
    bak = w / L.NEW_DIR / "migrated-backup"
    touched = {p.name.replace("__", "/") for p in bak.iterdir()} if bak.is_dir() else set()
    launchers = {f"start-{L.OLD_DIR[1:]}.bat", f"start-{L.OLD_DIR[1:]}.command"}
    add, moved, drop = [], [], []
    for it in [x for x in out.split("\0") if len(x) > 2]:
        m = re.match(r"^[ MADRCU?!]{0,2} (.+)$", it)         # _git strips the first entry's leading space
        if not m:
            continue
        path = m.group(1).replace("\\", "/")
        if _secretish(path):
            if path.startswith(L.OLD_DIR + "/"):
                _git(w, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)   # never re-added under the new name
            continue
        if path.startswith(L.OLD_DIR + "/"):
            drop.append(path)
            np_ = L.NEW_DIR + path[len(L.OLD_DIR):]
            if (w / np_).is_file():
                moved.append(np_)                  # it was tracked before: keep it tracked under the new name
        elif path in touched or path.startswith(".claude/") or path in launchers:
            add.append(path)
    if not (add or moved or drop) or (only_if_moved and not drop):
        return ""
    if drop:
        _git(w, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", *drop)
    for i in range(0, len(moved), 100):
        _git(w, "add", "-f", "--", *moved[i:i + 100])
    for i in range(0, len(add), 100):
        _git(w, "add", "-A", "--", *add[i:i + 100])
    for gen in ("start-agentickit.bat", "start-agentickit.command"):
        if any(x.startswith("start-") for x in add) and (w / gen).is_file():
            _git(w, "add", "--", gen)
    if _git(w, "diff", "--cached", "--quiet")[0] == 0:
        return ""
    ident = [] if _git(w, "config", "user.email")[0] == 0 else ["-c", "user.name=AgenticKit", "-c", "user.email=afk@localhost"]
    rc, o = _git(w, *ident, "commit", "-q", "-m", "chore: migrate to AgenticKit (afk migrate)", "-m",
                 f"Moved {L.OLD_DIR}/ to {L.NEW_DIR}/ and renamed the kit's hooks, launchers and names. Backups: {L.NEW_DIR}/migrated-backup/.")
    if rc != 0:
        return f"git: migration not committed ({o[-160:]}) — commit it before the next merge"
    return f"committed the migration ({len(drop)} moved/removed, {len(add)} rewritten)"
