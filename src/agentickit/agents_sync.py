"""v0.23 `afk agents sync`: bring a project's `.claude/agents/*.md` up to the kit's templates.

`init` never overwrites an existing agent file, so a project initialised on an older kit keeps the
old prompts (report files, CONVENTIONS, web tools on the coder…) forever. Sync replaces a file only
when it is byte-for-byte (modulo line endings) a template the kit shipped before — i.e. nobody edited
it. An edited file is left alone and the new template is written beside it as `<name>.md.agentickit-new`
for the user to merge. Missing agents are added. Nothing is deleted.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

# sha1[:16] of every agent template the kit has shipped (CRLF→LF, stripped), v0.21 … v0.80 (v0.80.22: read from the
# repo's history — before, versions after v0.27 were missing, so an unedited old prompt counted as "customized").
KNOWN: dict[str, set[str]] = {
    "architect.md": {"073573f4360cda63", "272ecd8df305e00d", "9fc911c0d470a550", "e07c02f7c271c3d4"},
    "coder.md": {"c7238b4ea30c093a", "28a56615a66edcea", "4899d98848dffe14", "825381c680ef3a93", "ab0d5051ab724868", "abe648e6f78b6ace", "c1a883ef035cc5d9", "c457189bf2af40b8", "ca601dbd787eeba0", "ad92c01d4449a42e", "f49c4c4036fad12b", "cbc9d2481afed71c"},
    "git-agent.md": {"13e6b4538a081658", "36e605c38b04a26b", "98b37e1d12d8c8a8", "a32cec7fa363804c"},
    "planner.md": {"3483cec9ade2e9a3", "555af4fba9d80365", "b69ee31b48328f5b", "f25412b35f1785fd"},
    "qa.md": {"c7ac9f8b464d7cbc", "31352dd2a2ca68f8", "39ea5b7972c508fb", "a42c85b6814dc936", "bf87918392d600cd", "da12043b073c6dfc", "e8952cf0c2affe0c", "f2708c2e375bc59d", "74210bfe7bd3632c"},
    "researcher.md": {"26bb10e753fd1bc7"},
    "reviewer.md": {"075816f0c7e0b18a", "1e4fb03c51b145bd", "41bdc6c1785b5c32", "7ba9a864dcd819a3", "db9e3680ed3d0b92", "f72b7ab2d8e1f0c6"},
    "security-auditor.md": {"58662e74b3dc1692", "5c32a213305cd659", "9703904146e9b1a3", "a98e867e409a7f8e", "c19585b92443c61a"},
    "ux-reviewer.md": {"25cbdae5f375c334", "771494e11e3d9f1f", "e1d346df528a37be", "f65505ef2fdba52e"},
    "spec-writer.md": {"b442e5c177756d51"},
    "spec-checker.md": {"deec825f3d0a2cea"},
    "builder-lean.md": {"d7ff0dac14ce3639"},
    "test-writer.md": {"a004853df75ac44d", "91c41e051a338154", "d354c9c211715ed1", "07772d7f9ab5c04c"},
}
NEW_SUFFIX = ".agentickit-new"


def digest(data: bytes) -> str:
    return hashlib.sha1(data.replace(b"\r\n", b"\n").strip()).hexdigest()[:16]


def plan(workdir: Path, templates: Path | None = None) -> list[dict]:
    """[{name, action: add|update|current|customized}] — what sync would do."""
    from .paths import templates_dir
    src = (templates or templates_dir()) / "agents"
    dst = Path(workdir) / ".claude" / "agents"
    out = []
    for f in sorted(src.glob("*.md")):
        tgt = dst / f.name
        new = f.read_bytes()
        if not tgt.exists():
            act = "add"
        else:
            h = digest(tgt.read_bytes())
            if h == digest(new):
                act = "current"
            elif h in KNOWN.get(f.name, set()):
                act = "update"
            else:
                act = "customized"
        out.append({"name": f.name, "action": act, "src": f, "dst": tgt})
    return out


def sync(workdir: Path, dry_run: bool = False, templates: Path | None = None) -> list[dict]:
    rows = plan(workdir, templates)
    for r in rows:
        if dry_run or r["action"] == "current":
            continue
        r["dst"].parent.mkdir(parents=True, exist_ok=True)
        data = r["src"].read_bytes()
        if r["action"] in ("add", "update"):
            r["dst"].write_bytes(data)
        else:   # customized: never touch the user's file
            side = r["dst"].with_name(r["dst"].name + NEW_SUFFIX)
            if not side.exists() or digest(side.read_bytes()) != digest(data):
                side.write_bytes(data)
            r["side"] = side
    return rows


def stale(workdir: Path) -> list[str]:
    """Agent files sync would add or update (for doctor)."""
    try:
        return [r["name"] for r in plan(workdir) if r["action"] in ("add", "update")]
    except Exception:
        return []
