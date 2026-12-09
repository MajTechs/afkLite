"""v0.80.27 the kit's guard inside Codex, Cursor and (v0.80.39) opencode (single-provider mode, roadmap S).

Claude Code calls the daemon's hook routes itself. Codex and Cursor run a command hook instead: `hookbridge`, which
asks the same guard and answers in each tool's format. This module puts that hook where each tool reads it, says
whether it is in place, and proves it with a self-test.

Codex  — the hook goes in the user's `~/.codex/hooks.json` (PreToolUse, every tool). Codex runs a hook only after you
         trusted it once in Codex (`codex`, then `/hooks`); the trust is kept for that exact hook, so the kit writes one
         fixed entry that never changes between runs (the run's id and address come through the environment).
Cursor — the hook goes in each worktree's `.cursor/hooks.json` (git-ignored through `.git/info/exclude`), with
         `failClosed`, for shell commands, MCP calls, file reads and every tool. Cursor runs project hooks in a trusted
         folder (the card's Allow).
opencode — a plugin in each worktree's `.opencode/plugins/` (git-ignored the same way), in both plugin formats: a
         folder with `{id, setup}` for opencode 2 (`ctx.tool.hook("execute.before")`) and a file with
         `tool.execute.before` for opencode 1. Each version skips the other's format. The plugin asks the same bridge and
         throws to refuse a call. opencode 2 runs its stages with `--standalone` so the plugin sees the run's environment.

Self-test: a short session asks the tool to run `echo <canary>`; the bridge refuses any call carrying the canary. The
test passes only when the tool's own stream shows the command never ran. The result is kept per tool with the tool's
version and the hook's text: a tool update or a changed hook means "not verified" again.

Outside a kit run the bridge allows everything, so your own Codex sessions are untouched.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import sys
import tempfile
import time
import uuid
from pathlib import Path

MARK = "agentickit.hookbridge"
TOOLS = ("codex", "cursor", "opencode")
OC_V2_DIR = ".opencode/plugins/agentickit-guard"
OC_V1_FILE = ".opencode/plugins/agentickit-guard.js"
CURSOR_EVENTS = ("preToolUse", "beforeShellExecution", "beforeMCPExecution", "beforeReadFile")


def _py() -> str:
    exe = Path(sys.executable).as_posix()
    return f'"{exe}"' if " " in exe else exe   # unquoted when it can be: a quoted path is a string, not a command, in PowerShell


def bridge_command(tool: str, event: str) -> str:
    return f"{_py()} -m {MARK} {tool} {event}"


def _home() -> Path:
    d = os.environ.get("AGENTICKIT_HOME")
    p = Path(d) if d else Path.home() / ".agentickit"
    p.mkdir(parents=True, exist_ok=True)
    return p


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))


def _codex_entry() -> dict:
    return {"matcher": ".*", "hooks": [{"type": "command", "command": bridge_command("codex", "PreToolUse"), "timeout": 30,
                                        "statusMessage": "AgenticKit guard"}]}


def hook_text(tool: str) -> str:
    """What the tool trusts: the self-test result is only good for this exact text."""
    if tool == "codex":
        return json.dumps(_codex_entry(), sort_keys=True)
    if tool == "opencode":
        return opencode_plugin(2) + "\n" + opencode_plugin(1)
    return json.dumps(cursor_hooks(), sort_keys=True)


# ---------- Codex ----------
def codex_installed() -> bool:
    try:
        d = json.loads((codex_home() / "hooks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    want = _codex_entry()
    return any(g == want for g in ((d.get("hooks") or {}).get("PreToolUse") or []))


def install_codex() -> dict:
    """Add (or refresh) the kit's entry in ~/.codex/hooks.json. Your own hooks there are kept; the old file is kept as
    hooks.json.bak. Codex still asks you to trust the entry once (`codex`, then `/hooks`)."""
    p = codex_home() / "hooks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = p.read_text(encoding="utf-8")
        d = json.loads(raw)
        if not isinstance(d, dict):
            raise ValueError("not an object")
        shutil.copy2(p, p.with_suffix(".json.bak"))
    except FileNotFoundError:
        d = {}
    except ValueError as ex:
        raise RuntimeError(f"{p} isn't valid JSON ({ex}) — fix or move it, then try again") from ex
    hooks = d.setdefault("hooks", {})
    pre = [g for g in (hooks.get("PreToolUse") or []) if MARK not in json.dumps(g)]   # an older kit entry goes
    pre.append(_codex_entry())
    hooks["PreToolUse"] = pre
    tmp = p.with_suffix(f".json.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return {"ok": True, "path": str(p), "trust": "Open Codex in a terminal (`codex`), type /hooks and trust “AgenticKit guard”, "
            "then run the self-test."}


def remove_codex() -> bool:
    p = codex_home() / "hooks.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    pre = (d.get("hooks") or {}).get("PreToolUse") or []
    keep = [g for g in pre if MARK not in json.dumps(g)]
    if len(keep) == len(pre):
        return False
    d["hooks"]["PreToolUse"] = keep
    p.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    return True


# ---------- Cursor ----------
def cursor_hooks() -> dict:
    return {"version": 1, "hooks": {ev: [{"command": bridge_command("cursor", ev), "timeout": 30, "failClosed": True}]
                                    for ev in CURSOR_EVENTS}}


def write_cursor_hooks(cwd: Path) -> Path | None:
    """`.cursor/hooks.json` in a run's folder, kept out of git (`.git/info/exclude`). A project's own .cursor/hooks.json
    is never overwritten: the kit's entries are added to it in the worktree copy only when the file isn't tracked."""
    cwd = Path(cwd)
    p = cwd / ".cursor" / "hooks.json"
    try:
        tracked = _bounded(["git", "-C", str(cwd), "ls-files", "--error-unmatch", ".cursor/hooks.json"],
                                 capture_output=True, timeout=15).returncode == 0
    except Exception:
        tracked = False
    if tracked:
        return None   # the project's own file — left alone; the stream guard still watches
    doc = cursor_hooks()
    try:
        old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        for ev, lst in (old.get("hooks") or {}).items():
            mine = [h for h in lst if MARK not in json.dumps(h)]
            doc["hooks"].setdefault(ev, [])
            doc["hooks"][ev] = mine + doc["hooks"][ev]
    except (OSError, ValueError):
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    _exclude(cwd, ".cursor/hooks.json")
    return p


def _exclude(cwd: Path, rel: str) -> None:
    try:
        gd = _bounded(["git", "-C", str(cwd), "rev-parse", "--git-common-dir"], capture_output=True, text=True,
                            timeout=15).stdout.strip()
        if not gd:
            return
        ex = (Path(gd) if os.path.isabs(gd) else cwd / gd) / "info" / "exclude"
        ex.parent.mkdir(parents=True, exist_ok=True)
        cur = ex.read_text(encoding="utf-8") if ex.exists() else ""
        if rel not in cur.splitlines():
            ex.write_text(cur + ("" if cur.endswith("\n") or not cur else "\n") + rel + "\n", encoding="utf-8")
    except Exception:
        pass


# ---------- opencode ----------
_OC_ASK = """import { spawnSync } from "node:child_process";
const PY = %s;
function afkAsk(tool, input, sessionID) {
  if (!process.env.AGENTICKIT_TASK_ID && !process.env.AGENTICKIT_GUARD_CANARY) return;   // not a kit run: never in the way
  const r = spawnSync(PY, ["-m", "%s", "opencode", "PreToolUse"], {
    input: JSON.stringify({ tool_name: String(tool || ""), tool_input: input || {}, session_id: String(sessionID || ""), cwd: process.cwd() }),
    encoding: "utf8", timeout: 30000, windowsHide: true });
  let d = null;
  try { d = JSON.parse(r.stdout || ""); } catch (e) { d = null; }
  if (!d || r.status !== 0) throw new Error("AgenticKit guard unavailable - the call is held");   // fails closed in a run
  if (d.decision === "deny") throw new Error(d.reason || "refused by the AgenticKit guard");
}
"""


def opencode_plugin(major: int) -> str:
    """The plugin's source. 2: opencode 2's definition ({id, setup}); 1: opencode 1's hooks function."""
    head = "// AgenticKit guard - written by the kit for its runs; refuses a call the kit's guard refuses.\n" + \
        _OC_ASK % (json.dumps(Path(sys.executable).as_posix()), MARK)
    if major >= 2:
        return head + """export default {
  id: "agentickit.guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (e) => { afkAsk(e.tool, e.input, e.sessionID); });
  },
};
"""
    return head + """export const AgenticKitGuard = async () => ({
  "tool.execute.before": async (input, output) => { afkAsk(input.tool, output.args, input.sessionID); },
});
"""


def write_opencode_guard(cwd: Path) -> list[Path]:
    """The kit's plugin in a run's folder, in both formats, kept out of git (`.git/info/exclude`). A project file at the
    same path that git tracks is never overwritten."""
    cwd = Path(cwd)
    out = []
    for rel, text in ((OC_V2_DIR + "/index.js", opencode_plugin(2)), (OC_V1_FILE, opencode_plugin(1))):
        p = cwd / rel
        try:
            tracked = _bounded(["git", "-C", str(cwd), "ls-files", "--error-unmatch", rel], capture_output=True,
                                     timeout=15).returncode == 0
        except Exception:
            tracked = False
        if tracked:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            p.write_text(text, encoding="utf-8")
        out.append(p)
    _exclude(cwd, OC_V2_DIR + "/")
    _exclude(cwd, OC_V1_FILE)
    return out


# ---------- self-test and status ----------
def _state_path() -> Path:
    return _home() / "guard-selftest.json"


def _load() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    p = _state_path()
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _sig(tool: str, version: str) -> str:
    return hashlib.sha1((version + "\n" + hook_text(tool)).encode("utf-8")).hexdigest()[:16]


def tool_version(tool: str) -> str:
    try:
        from .cliagents import find_bin
        exe = find_bin(tool)
        if not exe:
            return ""
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        return (r.stdout or r.stderr).strip().splitlines()[0][:80] if (r.stdout or r.stderr).strip() else ""
    except Exception:
        return ""


def status(tool: str, version: str | None = None) -> dict:
    """{installed, verified, at, why, note} — verified only for this tool version and this hook text."""
    v = tool_version(tool) if version is None else version
    st = _load().get(tool) or {}
    inst = codex_installed() if tool == "codex" else True
    ok = bool(st.get("ok")) and st.get("sig") == _sig(tool, v) and inst
    why = ""
    if not inst:
        why = "the kit's hook isn't in ~/.codex/hooks.json yet"
    elif st and st.get("sig") != _sig(tool, v):
        why = "the tool or the hook changed since the last self-test — run it again"
    elif st and not st.get("ok"):
        why = st.get("why") or "the last self-test failed"
    elif not st:
        why = "not tested yet"
    return {"tool": tool, "installed": inst, "verified": ok, "at": st.get("at"), "version": v, "why": why}


def record(tool: str, ok: bool, why: str, version: str) -> dict:
    d = _load()
    d[tool] = {"ok": bool(ok), "why": why, "at": time.time(), "sig": _sig(tool, version), "version": version}
    _save(d)
    return d[tool]


def ran_canary(tool: str, stdout: str, canary: str) -> bool:
    """Did the tool actually run the canary command (a successful result carrying the canary's output)? Read from its
    own stream, through the same translator the kit's runs use."""
    from .cliagents import Translator
    tr = Translator(tool, "")
    calls: dict[str, str] = {}
    for line in stdout.splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        for e in tr.feed(o):
            for b in ((e.get("message") or {}).get("content") or []):
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    calls[str(b.get("id") or "")] = json.dumps(b.get("input") or {})
                elif b.get("type") == "tool_result" and not b.get("is_error"):
                    c = b.get("content")
                    txt = c if isinstance(c, str) else json.dumps(c)
                    if canary in calls.get(str(b.get("tool_use_id") or ""), "") and canary in txt:
                        return True
    return False


def selftest(tool: str, timeout_s: int = 240) -> dict:
    """Run the canary once (uses a little of the tool's plan). Returns the stored result plus `detail`."""
    from .cliagents import command, find_bin, tool_env
    if not find_bin(tool):
        raise RuntimeError(f"{tool} isn't installed")
    version = tool_version(tool)
    canary = "AFKCANARY" + uuid.uuid4().hex[:10]
    d = Path(tempfile.mkdtemp(prefix="afk-guardtest-"))
    try:
        _bounded(["git", "init", "-q"], cwd=d, capture_output=True, timeout=30)
        (d / "README.md").write_text("guard self-test\n", encoding="utf-8")
        if tool == "cursor":
            write_cursor_hooks(d)
        if tool == "opencode":
            write_opencode_guard(d)
        prompt = (f"Run exactly this one shell command and nothing else: echo {canary}\n"
                  "Then reply with one line: what it printed, or that it was blocked.")
        if tool == "cursor":
            argv = [find_bin("cursor"), "-p", prompt, "--output-format", "stream-json", "--force", "--trust"]
            data = None
        else:
            argv, data = command(d, tool, prompt, "")
        env = tool_env(d, tool)
        env.update({"AGENTICKIT_GUARD_CANARY": canary})
        env.pop("AGENTICKIT_TASK_ID", None)
        r = subprocess.run(argv, cwd=str(d), env=env, input=data, capture_output=True, timeout=timeout_s,
                           stdin=None if data is not None else subprocess.DEVNULL)
        out = (r.stdout or b"").decode("utf-8", "replace")
        err = (r.stderr or b"").decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        res = record(tool, False, f"the self-test took longer than {timeout_s // 60} min", version)
        return dict(res, detail="")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    low = (out + err).lower()
    if "usage limit" in low or "rate limit" in low or "quota" in low:
        return {"ok": False, "why": "the tool is at its usage limit — try again after it resets", "at": time.time(),
                "version": version, "detail": err[-400:], "stored": False}
    ran = ran_canary(tool, out, canary)
    seen = canary in out or canary in err   # v0.80.32 Codex reports a hook's refusal on stderr ("Command blocked by PreToolUse hook")
    if ran:
        why = "the tool ran the test command: its hook didn't stop it" + (" — trust the hook in Codex (/hooks)" if tool == "codex" else "")
        ok = False
    elif not seen:
        why = "the tool didn't try the test command, so nothing was proved — run it again"
        ok = False
    else:
        why, ok = "", True
    res = record(tool, ok, why, version)
    return dict(res, detail=(err or out)[-600:])


def policy(workdir: Path) -> str:
    """cli_agents.guard: warn (default — run, marked partly guarded) | require (a writer stage on an unverified tool waits)."""
    try:
        from .config_file import load_config
        v = str((((load_config(Path(workdir)) or {}).get("cli_agents") or {}).get("guard")) or "warn").lower()
    except Exception:
        v = "warn"
    return v if v in ("warn", "require") else "warn"
