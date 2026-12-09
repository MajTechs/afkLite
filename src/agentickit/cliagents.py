"""v0.77 CLI agents: run a pipeline stage on another vendor's coding-agent CLI instead of Claude Code.

One runner, a small profile per tool. A profile says how to start the tool headless (command, flags, model, resume,
how the prompt goes in) and how to read its JSON stream. Every line the tool prints is translated into the same
event shape `claude -p --output-format stream-json` emits (assistant text, tool_use, tool_result, result), so the
rest of the kit — live view, stuck detector, done-gate, outcome handling — doesn't know the difference.

What it does NOT give: Claude Code's subagents and .claude/ skills, and Claude Code's own hooks. Since v0.80.27 the kit's
guard runs inside Codex, Cursor and opencode (toolguard.py: shell commands checked as they stream, git rules, the firewall),
so their stages are guarded once its check passes (Settings → Providers → the tool's card); a tool without it is marked
"partly guarded". The FINAL line, the required security review and the done-gate are checked by the kit itself (v0.80.44),
and the merge gate and checks still decide what lands. Cost: these tools bill your
plan with them, and most don't report tokens — the kit shows "<tool> plan" and estimates tokens from text size
(Codex reports real token counts, which are used).

Routing lives in config.yaml:

  cli_agents:
    enabled: false              # per project; nothing runs on a CLI agent until this is on
    roles:                      # role → tool (+ model). Roles left out stay on Claude Code / your providers.
      coder: {tool: codex, model: gpt-5-codex}
      qa: {tool: cursor}
"""
from __future__ import annotations
from .sessions import communicate as _communicate
from .sessions import kill_tree as _kill_tree

import hashlib
import json
import os
import re as _re0
import re
import subprocess
from .proc import run as _bounded   # v0.80.55 a hung git can't freeze the dashboard
import shutil
import sys as _sys
import time
from pathlib import Path

ARGV_PROMPT_MAX = 24000   # longer briefs go to a file the prompt points at (Windows caps a command line at 32,767)


# ---------------- profiles ----------------
# bins: names to look for on PATH, first found wins. args(prompt, model, resume) → argv after the binary.
# stdin: the prompt goes on stdin instead of argv. usage: "real" when the stream carries token counts.
def _cursor_args(prompt: str, model: str, resume: str) -> list[str]:
    a = ["-p", prompt, "--output-format", "stream-json", "--force"]
    if model:
        a += ["--model", model]
    if resume:
        a += ["--resume", resume]
    return a


def _codex_args(prompt: str, model: str, resume: str) -> list[str]:
    a = ["exec"]   # no resume: `codex exec resume` takes its flags differently per version; a fresh session is safer
    a += ["--json", "--sandbox", "workspace-write", "--skip-git-repo-check"]
    if model:
        a += ["-m", model]
    return a + ["-"]          # the prompt comes on stdin


def _gemini_args(prompt: str, model: str, resume: str) -> list[str]:
    a = ["-p", prompt, "--output-format", "stream-json", "--approval-mode", "yolo"]
    return a + (["--model", model] if model else []) + (["--resume", resume] if resume else [])


def _agy_args(prompt: str, model: str, resume: str) -> list[str]:
    """v0.78.2 Antigravity's own flags (antigravity.google/docs/cli/reference) — not Gemini CLI's."""
    a = ["-p", prompt, "--output-format", "stream-json", "--dangerously-skip-permissions"]
    return a + (["--model", model] if model else [])


def _copilot_args(prompt: str, model: str, resume: str) -> list[str]:
    a = ["-p", prompt, "--output-format", "json", "--allow-all-tools", "--no-auto-update"]
    for d in COPILOT_DENY:   # v0.78 its own deny list: these are refused before they run
        a += ["--deny-tool", d]
    return a + (["--model", model] if model else []) + (["--resume", resume] if resume else [])


def _kimi_args(prompt: str, model: str, resume: str) -> list[str]:
    return ["--print", "-p", prompt, "--output-format", "stream-json"] + (["--model", model] if model else [])


_OC_MAJOR: dict[str, int] = {}


def opencode_major(exe: str = "") -> int:
    """opencode's major version (0 when unknown). v0.80.39: opencode 2 runs sessions in a shared background service that
    started with someone else's environment — the run's task id, the kit's address and the per-run git hooks never
    reached its tools or plugins. `--standalone` gives the run its own private server, started from the run's env."""
    exe = exe or find_bin("opencode") or ""
    if not exe:
        return 0
    if exe not in _OC_MAJOR:
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            m = _re0.search(r"(\d+)\.\d+", (r.stdout or "") + (r.stderr or ""))
            _OC_MAJOR[exe] = int(m.group(1)) if m else 0
        except Exception:
            _OC_MAJOR[exe] = 0
    return _OC_MAJOR[exe]


def _oc_head() -> list[str]:
    return ["run", "--standalone"] if opencode_major() >= 2 else ["run"]


def _opencode_args(prompt: str, model: str, resume: str) -> list[str]:
    return _oc_head() + ["--format", "json"] + (["-m", model] if model else []) + (["--session", resume] if resume else []) + [prompt]


def _home_file(*parts) -> callable:
    """A sign-in check by the tool's own credentials file existing (the kit never opens it)."""
    def chk() -> tuple[bool, str]:
        f = Path.home().joinpath(*parts)
        return (True, "signed in") if f.exists() else (False, "not signed in — run the tool once and sign in")
    return chk


PROFILES: dict[str, dict] = {
    "cursor": {
        "label": "Cursor", "bins": ("cursor-agent", "agent"), "args": _cursor_args, "stdin": False, "usage": "est",
        "models": ["auto", "gpt-5", "sonnet-4.5", "opus-4.1", "grok"],
        "login": ["login"], "status": ["status"], "install": "curl https://cursor.com/install -fsS | bash   (Windows: see cursor.com/cli)",
        "models_cmd": ["models"],
        "sandbox": "", "parser": "cursor",
    },
    "codex": {
        "label": "OpenAI Codex", "bins": ("codex",), "args": _codex_args, "stdin": True, "usage": "real", "resume": False,
        "models": ["gpt-5-codex", "gpt-5", "gpt-5-mini"],
        "login": ["login", "--device-auth"], "status": ["login", "status"], "install": "npm install -g @openai/codex",
        "sandbox": "workspace-write (no network)", "parser": "codex",
    },
    # v0.77.4 — Gemini-family stream (init · message (delta) · tool_use · tool_result · error · result+stats)
    "gemini": {
        "label": "Google Gemini", "bins": ("gemini",), "args": _gemini_args, "stdin": False, "usage": "real",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash"], "login": [], "status_fn": _home_file(".gemini", "oauth_creds.json"), "beta": True,
        "note": "API key only: since 18 Jun 2026 Gemini CLI no longer serves personal Google accounts (use Antigravity)",
        "env_key": "GEMINI_API_KEY", "install": "npm install -g @google/gemini-cli", "sandbox": "", "parser": "gemini",
    },
    "antigravity": {
        "label": "Google Antigravity", "bins": ("agy",), "args": _agy_args, "stdin": False, "usage": "real", "beta": True,
        "models": [], "login": [], "status_fn": None, "install": "see antigravity.google", "sandbox": "", "parser": "gemini",
    },
    "qwen": {
        "label": "Qwen Code", "bins": ("qwen",), "args": _gemini_args, "stdin": False, "usage": "real",
        "models": ["qwen3-coder-plus"], "login": [], "status_fn": _home_file(".qwen", "oauth_creds.json"),
        "install": "npm install -g @qwen-code/qwen-code", "sandbox": "", "parser": "gemini",
    },
    "copilot": {
        "label": "GitHub Copilot", "bins": ("copilot",), "args": _copilot_args, "stdin": False, "usage": "est",
        "models": ["claude-sonnet-4.5", "gpt-5"], "login": ["login", "--device-code"], "status_fn": None,
        "install": "npm install -g @github/copilot", "sandbox": "", "parser": "copilot",
    },
    "kimi": {
        "label": "Kimi Code", "bins": ("kimi",), "args": _kimi_args, "stdin": False, "usage": "est", "resume": False, "beta": True,
        "note": "experimental",
        "models": ["kimi-k2"], "login": ["login"], "status_fn": None,
        "install": "uv tool install kimi-cli   (see moonshotai.github.io/kimi-cli)", "sandbox": "", "parser": "kimi",
    },
    "opencode": {
        "label": "opencode", "bins": ("opencode",), "args": _opencode_args, "stdin": False, "usage": "real",
        "models": ["deepseek/deepseek-chat", "moonshotai/kimi-k2", "openrouter/qwen/qwen3-coder"], "login": [], "login_term": ["auth", "login"],
        "status": ["auth", "list"], "install": "npm install -g opencode-ai", "sandbox": "", "models_cmd": ["models"],
        "parser": "opencode", "beta": True, "note": "experimental · any model with your own key (DeepSeek, Kimi, Qwen, OpenRouter…)",
    },
}


# v0.78.2 install and sign-in as each tool's own docs give them (checked 9 Nov 2026). win = PowerShell.
SETUP: dict[str, dict] = {
    "cursor": {"docs": "https://cursor.com/docs/cli/installation",
               "win": "irm 'https://cursor.com/install?win32=true' | iex", "unix": "curl https://cursor.com/install -fsS | bash"},
    "codex": {"docs": "https://github.com/openai/codex#readme",
              "win": "irm https://chatgpt.com/codex/install.ps1 | iex", "unix": "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
              "alt": "npm install -g @openai/codex"},
    "gemini": {"docs": "https://www.geminicli.com/docs/get-started/installation",
               "win": "npm install -g @google/gemini-cli", "unix": "npm install -g @google/gemini-cli", "needs": "Node.js 20+"},
    "antigravity": {"docs": "https://antigravity.google/download",
                    "win": "irm https://antigravity.google/cli/install.ps1 | iex", "unix": "curl -fsSL https://antigravity.google/cli/install.sh | bash"},
    "qwen": {"docs": "https://github.com/QwenLM/qwen-code#readme",
             "win": "irm https://qwen-code-assets.oss-cn-hangzhou.aliyuncs.com/installation/install-qwen-standalone.ps1 | iex",
             "unix": "curl -fsSL https://qwen-code-assets.oss-cn-hangzhou.aliyuncs.com/installation/install-qwen-standalone.sh | bash",
             "alt": "npm install -g @qwen-code/qwen-code@latest (Node.js 22+)"},
    "copilot": {"docs": "https://docs.github.com/en/copilot/how-tos/set-up/install-copilot-cli",
                "win": "winget install GitHub.Copilot", "unix": "curl -fsSL https://gh.io/copilot-install | bash",
                "alt": "npm install -g @github/copilot (Node.js 22+)"},
    "kimi": {"docs": "https://moonshotai.github.io/kimi-code/en/guides/getting-started",
             "win": "irm https://code.kimi.com/kimi-code/install.ps1 | iex", "unix": "curl -fsSL https://code.kimi.com/kimi-code/install.sh | bash",
             "needs": "Git for Windows on Windows"},
    "opencode": {"docs": "https://opencode.ai/docs/",
                 "win": "npm install -g opencode-ai", "unix": "curl -fsSL https://opencode.ai/install | bash"},
}
SIGNIN_HINT = {   # tools whose sign-in only happens inside their own app: what to do in the terminal that opens
    "gemini": "choose Sign in with Google (or /auth), then close the window",
    "antigravity": "it opens your browser to sign in; close the window when it says you're signed in",
    "qwen": "type /auth and pick how to sign in, then close the window",
    "opencode": "pick your provider and paste its key (opencode keeps it), then close the window",
}


def install_cmd(tool: str) -> str:
    st = SETUP.get(tool) or {}
    return st.get("win" if _sys.platform.startswith("win") else "unix", "")


def install_terminal(tool: str) -> list[str]:
    """argv that opens a visible terminal running the tool's official install command (you watch it run)."""
    cmd = install_cmd(tool)
    if not cmd:
        return []
    if _sys.platform.startswith("win"):
        return ["cmd", "/c", "start", "", "powershell", "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", cmd]
    return _term(cmd)


def _term(line: str) -> list[str]:
    if _sys.platform == "darwin":
        return ["osascript", "-e", 'tell application "Terminal" to do script "' + line.replace('\\', '\\\\').replace('"', '\\"') + '"']
    for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm"):
        if shutil.which(term):
            return [term, "-e", "sh", "-c", line + "; exec sh"] if term != "gnome-terminal" else [term, "--", "sh", "-c", line + "; exec sh"]
    return []


def tools() -> list[str]:
    return list(PROFILES)


_WORKS: dict[str, tuple[float, bool]] = {}


def _answers(exe: str) -> bool:
    """Does this binary run? (`--version`, cached) — VS Code's `copilot` shim exists but only says Copilot isn't installed."""
    hit = _WORKS.get(exe)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    try:
        import subprocess
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, stdin=subprocess.DEVNULL)
        ok = r.returncode == 0 and "not found" not in ((r.stdout or "") + (r.stderr or "")).lower()
    except Exception:
        ok = False
    _WORKS[exe] = (time.time(), ok)
    return ok


_CURSOR_EDITOR = "Cursor/User/globalStorage/anysphere.cursor-agent-worker/agent-cli/.local/share/cursor-agent/versions"
def _exe(base: str, rel: str, names: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(base, f"{rel}/{n}" if rel else n) for n in names]


_W = (".exe", ".cmd", ".ps1", "")
SEARCH: dict[str, list[tuple[str, str]]] = {
    # v0.78.1/2 tools installed off PATH (or onto a PATH the daemon started before): (base folder, pattern under it).
    # The newest version folder wins. From each tool's install script (see SETUP).
    "cursor": [("APPDATA", _CURSOR_EDITOR + "/*/cursor-agent.cmd"),
               *_exe("LOCALAPPDATA", "cursor-agent", ("agent.cmd", "agent.exe", "cursor-agent.cmd", "cursor-agent.exe")),
               ("LOCALAPPDATA", "cursor-agent/versions/*/cursor-agent.cmd"),
               ("HOME", "Library/Application Support/" + _CURSOR_EDITOR + "/*/cursor-agent"),
               ("HOME", ".config/" + _CURSOR_EDITOR + "/*/cursor-agent"),
               ("HOME", ".local/share/cursor-agent/versions/*/cursor-agent"),
               ("HOME", ".local/bin/cursor-agent"), ("HOME", ".local/bin/agent")],
    "codex": [*_exe("LOCALAPPDATA", "Programs/OpenAI/Codex/bin", tuple("codex" + e for e in _W)), ("HOME", ".local/bin/codex")],
    "antigravity": [*_exe("LOCALAPPDATA", "Programs/antigravity/bin", tuple("agy" + e for e in _W)),
                    *_exe("LOCALAPPDATA", "antigravity/bin", tuple("agy" + e for e in _W)), ("HOME", ".local/bin/agy")],
    "qwen": [*_exe("LOCALAPPDATA", "qwen-code/bin", tuple("qwen" + e for e in _W)), ("HOME", ".local/bin/qwen")],
    "copilot": [("HOME", ".local/bin/copilot")],
    "kimi": [("HOME", ".local/bin/kimi"), *_exe("LOCALAPPDATA", "kimi-code/bin", tuple("kimi" + e for e in _W))],
    "opencode": [("HOME", ".opencode/bin/opencode"), ("HOME", ".opencode/bin/opencode.exe")],
}


def _win_path_dirs() -> list[str]:
    """Windows: the PATH as the registry has it now — an installer that added a folder after the daemon started."""
    if not _sys.platform.startswith("win"):
        return []
    out = []
    try:
        import winreg
        for root, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                          (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(root, sub) as k:
                    v, _ = winreg.QueryValueEx(k, "Path")
                    out += [os.path.expandvars(x) for x in str(v).split(";") if x.strip()]
            except OSError:
                pass
    except ImportError:
        pass
    return out


def _search(tool: str) -> list[str]:
    out = []
    for base, pat in SEARCH.get(tool, ()):
        root = str(Path.home()) if base == "HOME" else os.environ.get(base, "")
        if not root:
            continue
        hits = sorted(Path(root).glob(pat), key=lambda x: str(x))
        out += [str(h) for h in reversed(hits) if h.is_file()]
    return out


def find_bin(tool: str, check: bool = False) -> str:
    p = PROFILES.get(tool) or {}
    for b in p.get("bins", ()):
        hit = shutil.which(b)
        if hit and (not check or _answers(hit)):
            return hit
    extra = os.pathsep.join(_win_path_dirs())
    if extra:   # v0.78.2 installed after the daemon started: Windows' PATH as it is now
        for b in p.get("bins", ()):
            hit = shutil.which(b, path=extra)
            if hit and (not check or _answers(hit)):
                return hit
    for hit in _search(tool):   # v0.78.1 not on PATH: the places its installers put it
        if not check or _answers(hit):
            return hit
    return ""


# ---------------- live model lists (v0.78) ----------------
_MODELS: dict[str, tuple[float, list]] = {}
MODELS_TTL = 3600
_MODEL_TOK = _re0.compile(r"^[a-z0-9][\w.\-/:]*$")


def parse_models(out: str) -> list[str]:
    """Model ids from a `models` listing: the first word of each line that looks like an id (headers and prose drop out)."""
    return [m for m, _ in parse_model_rows(out)]


def parse_model_rows(out: str) -> list[tuple[str, str]]:
    """[(id, label)] — `gpt-5.3-codex - Codex 5.3` gives the label after the dash; otherwise the label is the id."""
    seen, rows = set(), []
    for ln in (out or "").splitlines():
        ln = ln.replace("\u200b", "").strip().lstrip("*-•>").strip()
        if not ln or ln.endswith(":"):
            continue
        tok = ln.split()[0].rstrip(",")
        if not _MODEL_TOK.match(tok) or tok in seen or tok in ("available", "models", "usage", "tip"):
            continue
        seen.add(tok)
        rest = ln[len(ln.split()[0]):].strip()
        label = rest[1:].strip() if rest.startswith(("-", "—", "–")) else ""
        label = " ".join(label.replace("(current)", "").split())
        rows.append((tok, label or tok))
    return rows[:300]


_VARIANT = _re0.compile(r"-(?:fast|low|medium|xhigh|max|mini|nano|preview)(?:-fast)?$")


def main_models(ids: list[str], n: int = 10) -> list[str]:
    """The short list a picker shows first: 'auto' plus base models (no -fast / -low / -xhigh… variants)."""
    out = [m for m in ids if m == "auto"]
    out += [m for m in ids if m != "auto" and not _VARIANT.search(m)]
    if len(out) < 3:
        out = list(ids)
    return out[:n]


def models_for(tool: str, fresh: bool = False, run=None) -> tuple[list[str], bool]:
    """(models, live?) — the tool's own list when it has a `models` command (cached an hour; a failed try only a minute,
    so signing in shows the list soon), else the built-in list."""
    rows, live = model_rows(tool, fresh, run)
    return [m for m, _ in rows], live


def model_rows(tool: str, fresh: bool = False, run=None) -> tuple[list[tuple[str, str]], bool]:
    p = PROFILES.get(tool) or {}
    static = [(m, m) for m in (p.get("models") or [])]
    if not p.get("models_cmd"):
        return static, False
    hit = _MODELS.get(tool)
    if hit and not fresh and time.time() - hit[0] < (MODELS_TTL if hit[1] else 60):
        return (hit[1], True) if hit[1] else (static, False)
    exe = find_bin(tool)
    got: list[tuple[str, str]] = []
    if exe:
        try:
            import subprocess
            r = (run or subprocess.run)([exe] + list(p["models_cmd"]), capture_output=True, text=True, timeout=30,
                                        stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
            if r.returncode == 0:
                got = parse_model_rows(r.stdout or "")
        except Exception:
            got = []
    _MODELS[tool] = (time.time(), got)
    return (got, True) if got else (static, False)


# ---------------- settings ----------------
def settings(workdir: Path) -> dict:
    from .config_file import load_config
    c = (load_config(Path(workdir)) or {}).get("cli_agents") or {}
    roles = {}
    for r, v in (c.get("roles") or {}).items() if isinstance(c.get("roles"), dict) else []:
        if isinstance(v, str):
            v = {"tool": v}
        if isinstance(v, dict) and str(v.get("tool") or "").lower() in PROFILES:
            m = str(v.get("model") or "").strip()
            roles[str(r)] = {"tool": str(v["tool"]).lower(), "model": "" if m.lower() in ("", "none", "null", "auto") or not model_ok(m) else m}
    try:   # v0.78 the older `pipeline.runtimes` (review lenses on another CLI) now runs through the same agent tools
        full = load_config(Path(workdir)) or {}
        custom = {k for k, v in (full.get("runtimes") or {}).items() if isinstance(v, dict) and v.get("cmd")}
        for r, t in ((full.get("pipeline") or {}).get("runtimes") or {}).items():
            t = str(t or "").lower()
            if t in PROFILES and t not in custom and str(r) not in roles:
                roles[str(r)] = {"tool": t, "model": "", "legacy": True}
    except Exception:
        pass
    d = c.get("default")   # v0.77.3 the agent tool every stage role uses unless routed elsewhere (no-Claude setups)
    if isinstance(d, str):
        d = {"tool": d}
    d = {"tool": str(d.get("tool")).lower(), "model": (lambda _m: _m if model_ok(_m) else "")(str(d.get("model") or "").strip())} if isinstance(d, dict) and str(d.get("tool") or "").lower() in PROFILES else None
    side = str(c.get("side_model") or "auto").strip()
    off = [str(x).lower() for x in (c.get("disabled") or []) if str(x).lower() in PROFILES]   # v0.77.5 tools you turned off
    fb = {str(k).lower(): str(v).lower() for k, v in (c.get("on_limit") or {}).items()} if isinstance(c.get("on_limit"), dict) else {}
    trusted = [str(x).lower() for x in (c.get("trusted") or []) if str(x).lower() in PROFILES]   # v0.78.2 you allowed it to work here
    try:   # v0.80.21 the feature switch (Settings → Features → CLI agents) really turns it off: no role is routed anywhere
        from . import features as _ftr
        if not _ftr.on(Path(workdir), "cli_agents"):
            return {"enabled": False, "roles": {}, "default": None, "side_model": "auto", "off": off, "on_limit": {}, "trusted": trusted,
                    "feature_off": True}
    except Exception:
        pass
    return {"enabled": bool(c.get("enabled", False)), "roles": roles, "default": d, "side_model": side, "off": off, "on_limit": fb,
            "trusted": trusted}


def for_role(workdir: Path, role: str) -> dict | None:
    """{tool, model} this stage role is routed to, or None (stays on Claude Code / providers). Ignores `enabled` —
    the runner refuses a routed role while the project hasn't opted in, so you see why instead of a silent fallback."""
    try:
        from .providers import role_key
        rk = role_key(role)
    except Exception:
        rk = role
    s = settings(workdir)
    for cand in (s["roles"].get(role) or s["roles"].get(rk) or (s["roles"].get("lang-*") if role.startswith("lang-") else None), dict(s["default"]) if s["default"] and rk != "manager" else None):
        if not cand:
            continue
        t = cand["tool"]
        if cand.get("legacy") and not find_bin(t):   # pipeline.runtimes always fell back to Claude when the CLI wasn't there
            continue
        if t in s["off"]:   # v0.77.5 a tool you turned off is skipped: the role goes to the next choice (default tool, then Claude)
            continue
        if limited(workdir, t):   # v0.77.5 at its plan limit: its fallback, else the stage waits (the runner says why)
            fb = s["on_limit"].get(t, "")
            if fb == "claude":
                return None
            if fb in PROFILES and fb not in s["off"] and not limited(workdir, fb):
                return {"tool": fb, "model": "", "instead_of": t}
            return dict(cand, limited=True)
        return cand
    return None


def stage_refusal(workdir: Path, ticket: str, role: str, tool: str) -> str:
    """v0.80.1: '' or why this role may not run on this tool here — a sovereign ticket / project, files tagged
    PII / client / secret, or the allow-list in hold mode. Those rules are enforced through Claude Code's hooks and
    provider routing; another agent tool is outside both, so the stage is refused instead of quietly unprotected.
    A rule that can't be checked refuses too."""
    from . import ext as _ext
    label = PROFILES.get(tool, {}).get("label") or tool
    for svc in ("tools.sovereign_refusal", "tools.data_refusal", "tools.allowlist_refusal"):
        try:
            why = _ext.call(svc, Path(workdir), ticket or "", role, label, default="")
        except Exception as e:
            why = f"a rule for running {role} on {label} could not be checked ({type(e).__name__}: {e}) — the stage did not start"
        if why:
            return str(why)
    return ""


REVIEW_ROLES = ("reviewer", "ux-reviewer", "security-auditor")
# v0.80.5 role limits carried over: roles whose Claude Code agent has no Edit / Write and needs no shell. (QA stays out:
# it must run the tests, and most tools' read-only mode has no shell.)
NO_WRITE_ROLES = ("architect", "researcher")


def read_only_role(role: str) -> bool:
    """v0.78 review lenses never write: on another agent tool they run in its read-only mode. v0.80.5: so do the
    architect and the researcher."""
    return role in REVIEW_ROLES or role in NO_WRITE_ROLES or role.startswith("lang-")


# ---------------- presets and the first-run choice (v0.78) ----------------
PRESETS = {
    "all": {"label": "everything on it", "hint": "every stage role runs on this tool (a project without Claude)"},
    "codes": {"label": "it codes, Claude reviews", "hint": "coder and test-writer on this tool; review, QA and security stay on Claude Code",
              "roles": ("coder", "test-writer")},
    "reviews": {"label": "second opinion", "hint": "code review and the security lens on this tool (read-only); the coding stays on Claude Code",
                "roles": ("reviewer", "security-auditor")},
}


def preset_values(tool: str, preset: str, model: str = "") -> dict:
    """Settings edits for one preset ({"cli_agents.x": value}); replaces the roles and the default tool."""
    if tool not in PROFILES:
        raise ValueError(f"unknown tool {tool}")
    pr = PRESETS.get(preset)
    if not pr:
        raise ValueError(f"unknown preset {preset} (one of {', '.join(PRESETS)})")
    pick = {"tool": tool, "model": str(model or "").strip()}
    return {"cli_agents.enabled": True,
            "cli_agents.default": pick if preset == "all" else {},
            "cli_agents.roles": {} if preset == "all" else {r: dict(pick) for r in pr["roles"]}}


def first_run(workdir: Path) -> dict:
    """Show the "Which AI do you use?" card? Once per project, until you pick (Claude counts as a pick)."""
    from .config_file import load_config
    c = (load_config(Path(workdir)) or {}).get("cli_agents") or {}
    return {"show": not c.get("chosen"), "chosen": c.get("chosen") or "",
            "presets": [{"id": k, "label": v["label"], "hint": v["hint"]} for k, v in PRESETS.items()]}


def choose(workdir: Path, tool: str, preset: str = "all", model: str = "") -> list[str]:
    """Apply a first-run pick or a preset. Returns what changed, in words."""
    from .config_file import set_values, merge_mode
    tool = str(tool or "").lower()
    if tool == "claude":
        # v0.80.7 choices that stick: picking Claude used to leave the roles of an earlier pick on the other tool —
        # "Claude Code runs every role" was not true. The routing is cleared; the tools stay connected.
        s = settings(Path(workdir))
        routed = bool(s["default"]) or bool(s["roles"])
        vals = {"cli_agents.chosen": "claude"}
        if routed:
            vals.update({"cli_agents.roles": {}, "cli_agents.default": None})
            if str(s.get("side_model") or "").startswith("cli:"):
                vals["cli_agents.side_model"] = "auto"
        set_values(Path(workdir), vals)
        return ["Claude Code runs every role" + (" — the roles that were on another agent tool are back on Claude Code" if routed else " (nothing else changed)")]
    vals = preset_values(tool, preset, model)
    vals["cli_agents.chosen"] = tool
    said = [f"{PROFILES[tool]['label']}: {PRESETS[preset]['label']}", "CLI agents on for this project"]
    if merge_mode(Path(workdir)) != "kit":
        # every preset routes stage roles to another tool, and a routed role needs one session per stage (v0.80.21: the
        # "it codes" and "second opinion" presets left agent merge mode on, and their roles waited for ever)
        vals["git.merge_mode"] = "kit"
        said.append("merge mode set to kit (each stage is its own session)")
    set_values(Path(workdir), vals)
    if tool in ("codex", "cursor", "opencode"):   # v0.80.29 the step every user needs once: the kit's guard inside the tool
        try:
            from . import toolguard as _tg
            if not _tg.status(tool)["verified"]:
                said.append(f"next: verify the kit's guard on {PROFILES[tool]['label']} (Settings → Providers → its card"
                            + (": add the kit's hook, trust it in Codex with /hooks, self-test)" if tool == "codex" else ": self-test)")
                            + " — until then its stages are partly guarded")
        except Exception:
            pass
    return said


def mixed(workdir: Path) -> bool:
    """Any stage role routed to a CLI agent (→ the ticket needs the kit pipeline, one session per stage)."""
    s = settings(workdir)
    return bool(s["default"]) or any(r != "manager" for r in s["roles"])


# ---------------- plan limits per tool (v0.77.5) ----------------
LIMIT_HOURS = 5
# v0.80.2: read only from the tool's own error output, on word boundaries. The old list matched "429" inside any
# number, "quota" in a code comment and "upgrade to" in an install hint — and it was run over the agent's answer too.
_LIMIT_RE = _re0.compile(
    r"\b(?:usage|rate)[ -]?limit(?:s|ed)?\b|\blimit (?:reached|exceeded|resets)\b|\btoo many requests\b|\bresource[_ ]exhausted\b"
    r"|\b(?:out of|insufficient|no remaining) credits?\b|\bquota\b[^.\n]{0,40}\b(?:exceeded|exhausted|reached|used up)\b"
    r"|\b(?:exceeded|exhausted|reached)\b[^.\n]{0,40}\bquota\b|\byou(?:'|’)?ve hit your\b|\byou have hit your\b"
    r"|\b(?:http|status|error|code)[ :=]*429\b|\b429\b[ :-]*too many", _re0.I)
_RESET_IN = _re0.compile(r"\b(?:resets?|try again|retry|available again)\b[^.\n]{0,30}?\bin\b\s*(?:about\s*)?(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)\b", _re0.I)


def looks_limited(text: str) -> bool:
    """Does this ERROR output say the tool's plan / rate limit is reached? Pass stderr and the tool's error event —
    never the agent's answer (a ticket about rate limiting would trip it)."""
    return bool(_LIMIT_RE.search(text or ""))


def limit_hours(text: str) -> float:
    """How long until the reset, when the message says so ("try again in 23 minutes"); else LIMIT_HOURS."""
    m = _RESET_IN.search(text or "")
    if not m:
        return LIMIT_HOURS
    n, u = float(m.group(1)), m.group(2).lower()[0]
    h = n / 3600 if u == "s" else n / 60 if u == "m" else n * 24 if u == "d" else n
    return max(1 / 60, min(h + 1 / 60, 24 * 7))


def _limits_path(workdir: Path) -> Path:
    """v0.80.2: a plan limit belongs to your account with the tool, not to one project — kept per user, so every
    project on this PC waits (and resumes) together. AGENTICKIT_LIMITS_FILE overrides; under pytest each test project
    keeps its own file so tests never mark a tool as limited on the PC they run on."""
    env = os.environ.get("AGENTICKIT_LIMITS_FILE")
    if env:
        return Path(env)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return Path(workdir) / ".agentickit" / "cli-limits.json"
    return Path.home() / ".agentickit" / "cli-limits.json"


def limits(workdir: Path) -> dict:
    try:
        d = json.loads(_limits_path(workdir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    now = time.time()
    return {k: v for k, v in d.items() if isinstance(v, dict) and float(v.get("until") or 0) > now}


def limited(workdir: Path, tool: str) -> dict | None:
    return limits(workdir).get(tool)


def set_limited(workdir: Path, tool: str, why: str, hours: float | None = None) -> dict:
    d = limits(workdir)
    hours = limit_hours(why) if hours is None else hours
    d[tool] = {"since": time.time(), "until": time.time() + hours * 3600, "why": (why or "")[:300]}
    p = _limits_path(workdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d), encoding="utf-8")
    return d[tool]


def count_stage(workdir: Path, tool: str) -> tuple[int, int]:
    """v0.80.21 run-count cap for a tool (cli_agents.daily_stages: {tool: n} or one number for every tool, 0 = no cap):
    count one more stage on `tool` today. Returns (count today, cap). At the cap the tool is marked limited until local
    midnight — the same wait / fallback as a real plan limit."""
    from .config_file import load_config
    c = (load_config(Path(workdir)) or {}).get("cli_agents") or {}
    raw = c.get("daily_stages") or 0
    try:
        cap = int(raw.get(tool) or 0) if isinstance(raw, dict) else int(raw or 0)
    except (TypeError, ValueError):
        cap = 0
    p = Path(workdir) / ".agentickit" / "cli-stage-count.json"
    day = time.strftime("%Y-%m-%d")
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if d.get("day") != day:
        d = {"day": day, "n": {}}
    n = int(d["n"].get(tool) or 0) + 1
    d["n"][tool] = n
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d), encoding="utf-8")
    if cap and n >= cap:
        lt = time.localtime()
        left = (24 * 3600 - (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec)) / 3600
        set_limited(workdir, tool, f"your daily cap of {cap} stage(s) on {PROFILES.get(tool, {}).get('label', tool)} is used "
                                   "(cli_agents.daily_stages) — it resets at midnight", hours=max(0.05, left))
    return n, cap


def clear_limited(workdir: Path, tool: str) -> None:
    d = limits(workdir)
    if d.pop(tool, None) is not None:
        _limits_path(workdir).write_text(json.dumps(d), encoding="utf-8")


def side_route(workdir: Path) -> tuple[str, tuple[str, str] | None]:
    """v0.80.6 where a small helper call of the kit goes (suggested answers, the quarantine rewrite, the report summary,
    the judge, the assistant): ('tool', (tool, model)) · ('claude', None) · ('off', None).
    'off' = this project runs without Claude and has no agent tool for side calls: the helper is skipped — it never
    reaches for Claude behind your back."""
    st = side_target(workdir)
    if st:
        return "tool", st
    try:
        if claude_free(workdir):
            return "off", None
    except Exception:
        pass
    return "claude", None


def side_text_blocking(workdir: Path, prompt: str, timeout_s: float = 120) -> str | None:
    """The answer of the project's side tool (read-only), or None when side calls don't go to a tool. For sync callers."""
    kind, st = side_route(workdir)
    if kind != "tool":
        return None
    import asyncio as _aio
    try:
        return str((_aio.run(ask(workdir, st[0], st[1], prompt, timeout_s)) or {}).get("text") or "")
    except RuntimeError:      # already inside an event loop: the caller should have awaited ask() itself
        return ""
    except Exception as e:
        print(f"[cli] side call on {st[0]} failed: {e}")
        return ""


def side_target(workdir: Path) -> tuple[str, str] | None:
    """v0.77.3 where the kit's own one-shot calls go (AFK, the judge): None = Claude Code, else (tool, model).
    side_model: auto (Claude when Claude Code is signed in, else the default agent tool) · claude · cli:<tool>[:<model>]."""
    s = settings(workdir)
    v = s["side_model"]
    if v == "claude":
        return None
    p = parse_model(v)
    if p and p[0] not in s["off"]:
        return p
    if v == "auto" and s["default"] and s["enabled"] and s["default"]["tool"] not in s["off"] and not signed_in("claude")[0]:
        return (s["default"]["tool"], s["default"]["model"])
    return None


# ---------------- the prompt ----------------
def agent_preamble(workdir: Path, agent_def: str) -> str:
    """Claude Code reads .claude/agents/<role>.md itself; other CLIs don't, so the role's instructions go in front.
    v0.80.21: lines that only make sense inside Claude Code (load a skill with the Skill tool, search the brain with its
    MCP tools, spawn a Task subagent) are dropped — the tool has none of those; their text reaches it another way."""
    p = Path(workdir) / ".claude" / "agents" / f"{agent_def}.md"
    try:
        t = p.read_text(encoding="utf-8")
    except OSError:
        return ""
    if t.startswith("---"):
        end = t.find("\n---", 3)
        if end > 0:
            t = t[end + 4:]
    return strip_claude_only(t).strip()


_CLAUDE_ONLY = re.compile(r"(?i)\b(Skill tool|use the Skill|mcp__brain\w*|brain_search|brain_read|the Task tool|spawn (a |an )?subagent|"
                          r"TodoWrite|/compact|ultrathink)\b")


def strip_claude_only(text: str) -> str:
    return "\n".join(ln for ln in (text or "").splitlines() if not _CLAUDE_ONLY.search(ln))


def role_preloads(workdir: Path, agent_def: str) -> list[str]:
    """v0.80.21 the skills a role's agent file preloads (`skills:` in its front matter) — Claude Code loads them for that
    role; on another tool their text goes into the brief like a ticket's skills."""
    p = Path(workdir) / ".claude" / "agents" / f"{agent_def}.md"
    try:
        t = p.read_text(encoding="utf-8")
    except OSError:
        return []
    if not t.startswith("---"):
        return []
    end = t.find("\n---", 3)
    head = t[3:end] if end > 0 else ""
    m = re.search(r"(?m)^skills:[ \t]*(.*)$", head)
    if not m:
        return []
    inline = m.group(1).strip()
    if inline.startswith("["):
        return [x.strip().strip("'\"") for x in inline.strip("[]").split(",") if x.strip()]
    if inline:
        return [x.strip() for x in inline.split(",") if x.strip()]
    rest = head[m.end():].lstrip("\r\n").splitlines()
    out = []
    for ln in rest:
        mm = re.match(r"^\s+-\s*(\S+)", ln)
        if not mm:
            break
        out.append(mm.group(1).strip("'\""))
    return out


def _is_win() -> bool:
    return os.name == "nt"


def _argv_safe(tool: str) -> bool:
    """v0.77.5 may a multi-line prompt go on the command line? Not on Windows through an npm .cmd / .bat shim: cmd.exe cuts
    the argument at the first newline (the judge once got empty questions that way). Stdin tools are always safe."""
    if PROFILES.get(tool, {}).get("stdin"):
        return True
    if not _is_win():
        return True
    exe = find_bin(tool).lower()
    return not exe.endswith((".cmd", ".bat", ".ps1"))


def to_file(workdir: Path, name: str, full: str) -> str:
    d = Path(workdir) / ".agentickit" / "briefs"   # outside the worktree, so it never gets committed
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{name}.md"
    f.write_text(full, encoding="utf-8")
    return (f"Your full instructions ({len(full):,} characters) are in the file {f}. Read the whole file first, "
            f"then do exactly what it says. Your final message must follow its result format.")


PROJECT_RULES_MAX = 12000


def project_rules(workdir: Path, cwd: Path | None = None) -> str:
    """v0.78 the project's own instructions. Claude Code reads CLAUDE.md by itself; most other tools read AGENTS.md
    (Codex, Cursor, Copilot, opencode) or GEMINI.md — so when the project has CLAUDE.md and no AGENTS.md, its text goes
    in front of the brief. Nothing is written into the repo."""
    root = Path(cwd or workdir)
    if (root / "AGENTS.md").exists():
        return ""
    for f in (root / "CLAUDE.md", Path(workdir) / "CLAUDE.md"):
        try:
            t = f.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if t:
            return t[:PROJECT_RULES_MAX] + ("\n…(cut)" if len(t) > PROJECT_RULES_MAX else "")
    return ""


def skills_text(workdir: Path, names: list[str], cwd: Path | None = None, each: int = 8000, total: int = 24000) -> str:
    """v0.80.7 the ticket's skills as text. Claude Code loads a skill with its Skill tool; another agent tool has no such
    tool, so a `skills:` line did nothing there. Their SKILL.md goes into the brief instead (capped)."""
    out, used = [], 0
    for n in names or []:
        for root in ([Path(cwd)] if cwd else []) + [Path(workdir)]:
            p = root / ".claude" / "skills" / n.split(":")[-1] / "SKILL.md"
            try:
                t = p.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if t:
                t = t[:each] + ("\n… (cut)" if len(t) > each else "")
                if used + len(t) > total:
                    return "\n\n".join(out)
                out.append(f"## Skill: {n}\n\n{t}")
                used += len(t)
                break
    return "\n\n".join(out)


_RANGE = re.compile(r"\b([0-9a-f]{7,40}|[A-Za-z][\w./-]{0,80})(\.\.\.?)([0-9a-f]{7,40}|[A-Za-z][\w./-]{0,80}|HEAD)\b")


def inline_diff(cwd, prompt: str, cap: int = 60000) -> str:
    """The diff of the first `A..B` / `A...B` range a review prompt names (a delta check, a re-review of a fix, the
    security pass on the branch), as text — capped. '' when there is none or git can't read it."""
    for m in _RANGE.finditer(prompt or ""):
        a, dots, b = m.group(1), m.group(2), m.group(3)
        if a.lower() in ("e.g", "i.e") or (not re.search(r"\d|HEAD|/|main|master|dev|afk", a + b)):
            continue
        try:
            r = _bounded(["git", "-C", str(cwd), "diff", f"{a}{dots}{b}"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
        except Exception:
            return ""
        if r.returncode != 0 or not r.stdout.strip():
            continue
        t = r.stdout
        return f"git diff {a}{dots}{b}\n```diff\n" + (t[:cap] + ("\n… (cut — ask for a file by name)" if len(t) > cap else "")) + "\n```"
    return ""


def build_prompt(workdir: Path, task_id: str, role: str, agent_def: str, prompt: str, tool: str = "", cwd: Path | None = None,
                 skills: list[str] | None = None) -> str:
    pre = agent_preamble(workdir, agent_def or role)
    rules = strip_claude_only(project_rules(workdir, cwd))
    skills = list(dict.fromkeys(list(skills or []) + role_preloads(workdir, agent_def or role)))   # v0.80.21 role preloads too
    sk = skills_text(workdir, skills, cwd) if skills else ""
    dif = inline_diff(cwd or workdir, prompt) if (tool and read_only_role(role)) else ""   # v0.80.21 reviews always get the diff
    if dif:
        prompt = prompt + "\n\n---\n\n# The diff you review (inlined — in read-only mode you may not be able to run git)\n\n" + dif
    if tool == "codex" and not read_only_role(role):   # v0.80.30 the kit commits for Codex (its sandbox can't write .git)
        prompt = prompt + "\n\n" + KIT_COMMITS_NOTE
    if "## Unity (from the kit)" in prompt and tool:   # v0.80.27 the Unity brief assumes Claude's MCP — say what this tool has
        try:
            from .unity import tool_note as _utn
            _un = _utn(tool, Path(cwd or workdir))
            if _un:
                prompt = prompt + "\n\n" + _un
        except Exception:
            pass
    full = ((f"# Project instructions (CLAUDE.md)\n\n{rules}\n\n---\n\n" if rules else "")
            + (f"# Your role: {agent_def or role}\n\n{pre}\n\n---\n\n" if pre else "")
            + (f"# Skills for this ticket (follow them; there is no Skill tool here — this is their text)\n\n{sk}\n\n---\n\n" if sk else "")
            + strip_claude_only(prompt))
    if len(full) <= ARGV_PROMPT_MAX and ("\n" not in full or not tool or _argv_safe(tool)):
        return full
    return to_file(workdir, f"{task_id}-{role}", full)


def command(workdir: Path, tool: str, prompt: str, model: str = "", resume: str = "") -> tuple[list[str], bytes | None]:
    """argv and the stdin bytes (or None) for one stage. Raises RuntimeError when the tool isn't installed."""
    prof = PROFILES[tool]
    exe = find_bin(tool)
    if not exe:
        raise RuntimeError(f"{prof['label']} isn't installed on this PC (looked for {', '.join(prof['bins'])}). "
                           f"Install it: {prof['install']}")
    if prof["stdin"]:
        return [exe] + prof["args"]("", model, resume), prompt.encode("utf-8")
    return [exe] + prof["args"](prompt, model, resume), None


# ---------------- stream translation ----------------
from .hookbridge import OC_TOOLS, opencode_tool   # v0.80.39 opencode's names → Claude Code's (one copy, in the bridge)


def _est_tokens(s: str) -> int:
    return max(0, len(s or "") // 4)


class Translator:
    """Feed one parsed JSON object from the tool; get back zero or more Claude-Code-shaped events."""

    def __init__(self, tool: str, prompt: str = ""):
        self.tool = tool
        self.parser = PROFILES[tool]["parser"]
        self.sid = ""
        self.texts: list[str] = []
        self.est_in = _est_tokens(prompt)
        self.est_out = 0
        self.real = {"in": 0, "cached": 0, "out": 0}
        self.done = False
        self.error = ""
        self.t0 = time.time()

    # -- shared builders --
    def _a_text(self, text: str) -> dict:
        self.texts.append(text)
        self.est_out += _est_tokens(text)
        return {"type": "assistant", "session_id": self.sid, "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}

    def _a_tool(self, cid: str, name: str, inp: dict) -> dict:
        self.est_in += _est_tokens(json.dumps(inp)[:4000])
        return {"type": "assistant", "session_id": self.sid,
                "message": {"role": "assistant", "content": [{"type": "tool_use", "id": cid, "name": name, "input": inp}]}}

    _EXIT_KEYS = ("exitCode", "exit_code", "returncode", "code", "status_code")
    _OUT_KEYS = ("stdout", "aggregated_output", "output", "stderr", "interleavedOutput", "content", "text")
    _EXIT_LINE = _re0.compile(r"(?im)^\s*(?:exit\s*code|exited with(?: code)?|process exited with code)\s*[:=]?\s*(-?\d+)\b")

    @classmethod
    def shell_result(cls, res) -> tuple[str, bool]:
        """v0.80.1 (plain output, failed?) of a shell call, whatever shape the tool reports it in. A command that exits
        non-zero is a failure even when the tool files it under "success" (Cursor does) — evidence and the stuck
        detector read this, and a red test run must never count as green."""
        if isinstance(res, str):
            m = cls._EXIT_LINE.search(res[-400:])
            return res, bool(m and int(m.group(1)) != 0)
        if not isinstance(res, dict):
            return ("" if res is None else json.dumps(res)), False
        bad = any(k in res for k in ("error", "failure", "rejected"))
        inner = next((res[k] for k in ("success", "failure", "error", "result") if isinstance(res.get(k), dict)), res)
        code = next((inner[k] for k in cls._EXIT_KEYS if isinstance(inner.get(k), (int, str)) and str(inner.get(k)).lstrip("-").isdigit()), None)
        if code is not None and int(code) != 0:
            bad = True
        parts = [str(inner[k]) for k in cls._OUT_KEYS if isinstance(inner.get(k), str) and inner[k].strip()]
        if not parts and isinstance(res.get("error"), str):
            parts = [res["error"]]
        text = "\n".join(dict.fromkeys(parts)) if parts else ("" if inner in ({}, None) else json.dumps(inner))
        if code is not None and int(code) != 0:
            text = (text + "\n" if text else "") + f"[exit code {int(code)}]"
        return text, bad

    def _u_result(self, cid: str, content: str, is_error: bool = False) -> dict:
        self.est_in += _est_tokens(content[:20000])
        return {"type": "user", "session_id": self.sid,
                "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": cid, "content": content[:20000], "is_error": is_error}]}}

    def usage(self) -> dict:
        if PROFILES[self.tool]["usage"] == "real" and (self.real["in"] or self.real["out"]):
            return {"input_tokens": self.real["in"] - self.real["cached"], "cache_read_input_tokens": self.real["cached"],
                    "output_tokens": self.real["out"], "estimated": False}
        return {"input_tokens": self.est_in, "output_tokens": self.est_out, "estimated": True}

    def result(self, text: str = "", is_error: bool = False) -> dict:
        self.done = True
        if getattr(self, "_buf", "").strip():      # v0.80.21 a stream that ended mid-message (Gemini deltas): keep its last text
            self._a_text(self._buf)
            self._buf = ""
        return {"type": "result", "subtype": "error" if is_error else "success", "is_error": is_error, "session_id": self.sid,
                "result": text or "\n".join(self.texts), "total_cost_usd": 0.0, "usage": self.usage(),
                "duration_ms": int((time.time() - self.t0) * 1000), "billing": f"{PROFILES[self.tool]['label']} plan"}

    def feed(self, obj: dict) -> list[dict]:
        if not isinstance(obj, dict):
            return []
        return getattr(self, "_" + self.parser)(obj)

    # -- Cursor: system/init · user · assistant · tool_call started/completed · result --
    _CURSOR_TOOLS = {"readToolCall": ("Read", "path", "file_path"), "writeToolCall": ("Write", "path", "file_path"),
                     "editToolCall": ("Edit", "path", "file_path"), "deleteToolCall": ("Delete", "path", "file_path"),
                     "shellToolCall": ("Bash", "command", "command"), "grepToolCall": ("Grep", "pattern", "pattern"),
                     "globToolCall": ("Glob", "globPattern", "pattern"), "lsToolCall": ("LS", "path", "path"),
                     "todoToolCall": ("TodoWrite", "todos", "todos")}

    def _cursor_tool(self, tc: dict) -> tuple[str, dict, dict]:
        for k, v in (tc or {}).items():
            if not isinstance(v, dict):
                continue
            args = v.get("args") or {}
            if k == "function":
                try:
                    a = json.loads(v.get("arguments") or "{}")
                except (TypeError, ValueError):
                    a = {"arguments": v.get("arguments")}
                return str(v.get("name") or "tool"), a if isinstance(a, dict) else {"value": a}, v
            name, src, dst = self._CURSOR_TOOLS.get(k, (k.replace("ToolCall", "") or "tool", "", ""))
            inp = dict(args) if isinstance(args, dict) else {}
            if src and src in inp and dst != src:
                inp[dst] = inp.pop(src)
            return name, inp, v
        return "tool", {}, {}

    def _cursor(self, o: dict) -> list[dict]:
        t, st = o.get("type"), o.get("subtype")
        self.sid = o.get("session_id") or self.sid
        if t == "system":
            return [{"type": "system", "subtype": "init", "session_id": self.sid, "model": o.get("model", ""), "tool": self.tool}]
        if t == "assistant":
            txt = "".join(b.get("text", "") for b in (o.get("message") or {}).get("content", []) if isinstance(b, dict))
            return [self._a_text(txt)] if txt.strip() else []
        if t == "tool_call":
            cid = str(o.get("call_id") or "")
            name, inp, raw = self._cursor_tool(o.get("tool_call") or {})
            if st == "started":
                return [self._a_tool(cid, name, inp)]
            if st == "completed":
                res = raw.get("result")
                if name == "Bash":   # v0.80.1: the real exit code and plain output, not a JSON blob filed under "success"
                    txt, bad = self.shell_result(res)
                    return [self._u_result(cid, txt, bad)]
                bad = isinstance(res, dict) and ("error" in res or "failure" in res)
                return [self._u_result(cid, json.dumps(res)[:20000] if not isinstance(res, str) else res, bad)]
            return []
        if t == "result":
            bad = bool(o.get("is_error")) or (st not in (None, "success"))
            return [self.result(str(o.get("result") or ""), bad)]
        return []

    # -- Codex exec --json: thread.started · item.started/completed · turn.completed(usage) · turn.failed · error --
    def _codex(self, o: dict) -> list[dict]:
        t = o.get("type", "")
        if t == "thread.started":
            self.sid = str(o.get("thread_id") or "")
            return [{"type": "system", "subtype": "init", "session_id": self.sid, "tool": self.tool}]
        if t in ("item.started", "item.completed", "item.updated"):
            it = o.get("item") or {}
            kind, iid = it.get("type") or it.get("item_type"), str(it.get("id") or "")
            if kind == "agent_message" and t == "item.completed":
                return [self._a_text(str(it.get("text") or ""))] if str(it.get("text") or "").strip() else []
            if kind == "command_execution":
                if t == "item.started":
                    return [self._a_tool(iid, "Bash", {"command": it.get("command", "")})]
                if t == "item.completed":
                    ec = it.get("exit_code")
                    _failed = (isinstance(ec, int) and ec != 0) or str(it.get("status") or "") in ("failed", "declined")
                    return [self._u_result(iid, str(it.get("aggregated_output") or "") + (f"\n[exit code {ec}]" if isinstance(ec, int) and ec else ""), _failed)]
            if kind == "file_change" and t == "item.completed":
                out = []
                for i, ch in enumerate(it.get("changes") or []):
                    cid = f"{iid}:{i}"
                    nm = {"add": "Write", "delete": "Delete"}.get(str(ch.get("kind")), "Edit")
                    out += [self._a_tool(cid, nm, {"file_path": ch.get("path", "")}), self._u_result(cid, f"{ch.get('kind', 'update')} {ch.get('path', '')}")]
                return out
            if kind == "mcp_tool_call":
                if t == "item.started":
                    return [self._a_tool(iid, f"mcp__{it.get('server', '')}__{it.get('tool', '')}", it.get("arguments") or {})]
                if t == "item.completed":
                    return [self._u_result(iid, json.dumps(it.get("result") or it.get("error") or "")[:20000], bool(it.get("error")))]
            if kind == "web_search" and t == "item.started":
                return [self._a_tool(iid, "WebSearch", {"query": it.get("query", "")})]
            if kind == "error":
                self.error = str(it.get("message") or "")
            return []
        if t == "turn.completed":
            u = o.get("usage") or {}
            self.real["in"] += int(u.get("input_tokens") or 0)
            self.real["cached"] += int(u.get("cached_input_tokens") or 0)
            self.real["out"] += int(u.get("output_tokens") or 0)
            return [self.result()]
        if t in ("turn.failed", "error"):
            self.error = str((o.get("error") or {}).get("message") if isinstance(o.get("error"), dict) else o.get("message") or o.get("error") or "failed")
            return [self.result(self.error, True)]
        return []


    # -- Gemini family (Gemini, Antigravity, Qwen Code): init · message (delta chunks) · tool_use · tool_result · error · result --
    def _flush(self) -> list[dict]:
        buf = getattr(self, "_buf", "")
        self._buf = ""
        return [self._a_text(buf)] if buf.strip() else []

    def _gemini(self, o: dict) -> list[dict]:
        t = o.get("type")
        if t in ("assistant", "user", "system") and isinstance(o.get("message"), dict) or (t == "result" and "subtype" in o):
            self.sid = o.get("session_id") or self.sid   # a fork that speaks Claude Code's own stream: pass it through
            if t == "assistant":
                for b in o["message"].get("content", []) or []:
                    if isinstance(b, dict) and b.get("type") == "text":
                        self.texts.append(b.get("text", ""))
            if t == "result":
                self.done = True
                o.setdefault("total_cost_usd", 0.0)
            return [o]
        if t == "init":
            self.sid = str(o.get("session_id") or "")
            return [{"type": "system", "subtype": "init", "session_id": self.sid, "model": o.get("model", ""), "tool": self.tool}]
        if t == "message":
            if o.get("role") != "assistant":
                return []
            c = o.get("content") or ""
            if isinstance(c, list):
                c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
            if o.get("delta"):
                self._buf = getattr(self, "_buf", "") + str(c)
                return []
            return self._flush() + ([self._a_text(str(c))] if str(c).strip() else [])
        if t == "tool_use":
            name = str(o.get("tool_name") or "tool")
            inp = o.get("parameters") if isinstance(o.get("parameters"), dict) else {}
            nm = {"run_shell_command": "Bash", "read_file": "Read", "write_file": "Write", "replace": "Edit", "edit_file": "Edit",
                  "glob": "Glob", "search_file_content": "Grep", "list_directory": "LS"}.get(name, name)
            if "file_path" not in inp and "path" in inp and nm in ("Read", "Write", "Edit"):
                inp = dict(inp, file_path=inp["path"])
            return self._flush() + [self._a_tool(str(o.get("tool_id") or ""), nm, inp)]
        if t == "tool_result":
            _txt, _bad = self.shell_result(str(o.get("output") or ""))   # v0.80.1 the shell tool prints "Exit Code: N"
            return [self._u_result(str(o.get("tool_id") or ""), _txt, _bad or o.get("status", "success") != "success")]
        if t == "error":
            self.error = str(o.get("message") or "")
            return []
        if t == "result":
            st = o.get("stats") or {}
            self.real["in"] += int(st.get("input_tokens") or 0)
            self.real["cached"] += int(st.get("cached_tokens") or 0)
            self.real["out"] += int(st.get("output_tokens") or 0)
            bad = o.get("status", "success") != "success"
            return self._flush() + [self.result(str(o.get("error") or "") if bad else "", bad)]
        return []

    # -- GitHub Copilot (-p --output-format json): {type, data} · assistant.message(_delta) · tool.execution_start/complete · result --
    def _copilot(self, o: dict) -> list[dict]:
        t, d = o.get("type", ""), o.get("data") or {}
        if t == "assistant.message":
            out = []
            if str(d.get("content") or "").strip():
                out.append(self._a_text(str(d["content"])))
                if d.get("outputTokens"):           # v0.80.21 Copilot's own count replaces the text estimate — not both
                    self.est_out -= _est_tokens(str(d["content"]))
            self.est_out += int(d.get("outputTokens") or 0)
            return out
        if t == "tool.execution_start":
            nm = str(d.get("toolName") or "tool")
            args = d.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"arguments": args}
            nm = {"bash": "Bash", "shell": "Bash", "powershell": "Bash", "view": "Read", "create": "Write", "edit": "Edit",
                  "str_replace_editor": "Edit"}.get(nm, nm)
            return [self._a_tool(str(d.get("toolCallId") or ""), nm, args if isinstance(args, dict) else {"arguments": args})]
        if t == "tool.execution_complete":
            res = d.get("result") if d.get("success", True) else d.get("error")
            _txt, _bad = self.shell_result(res)   # v0.80.1 a non-zero exit inside a "successful" tool call is a failure
            return [self._u_result(str(d.get("toolCallId") or ""), _txt, _bad or not d.get("success", True))]
        if t == "result":
            self.sid = str(o.get("sessionId") or self.sid)
            bad = int(o.get("exitCode") or 0) != 0
            return [self.result("", bad)]
        if t == "session.start" or t == "session.info" and d.get("sessionId"):
            self.sid = str(d.get("sessionId") or self.sid)
        return []

    # -- Kimi (--print --output-format stream-json): chat messages, one per line; no result line (ends at exit) --
    def _kimi(self, o: dict) -> list[dict]:
        role = o.get("role")
        if role == "assistant":
            out = []
            c = o.get("content") or ""
            if isinstance(c, list):
                c = "".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
            if str(c).strip():
                out.append(self._a_text(str(c)))
            for tc in o.get("tool_calls") or []:
                f = tc.get("function") or {}
                try:
                    args = json.loads(f.get("arguments") or "{}")
                except ValueError:
                    args = {"arguments": f.get("arguments")}
                nm = {"Shell": "Bash", "ReadFile": "Read", "WriteFile": "Write", "StrReplaceFile": "Edit", "Glob": "Glob", "Grep": "Grep"}.get(f.get("name"), f.get("name") or "tool")
                out.append(self._a_tool(str(tc.get("id") or ""), nm, args if isinstance(args, dict) else {"arguments": args}))
            return out
        if role == "tool":
            c = o.get("content")
            return [self._u_result(str(o.get("tool_call_id") or ""), c if isinstance(c, str) else json.dumps(c))]
        return []

    # -- opencode (run --format json): text · tool_use (call+result) · step_finish (tokens; reason stop = done) · error --
    def _opencode(self, o: dict) -> list[dict]:
        t, part = o.get("type"), o.get("part") or {}
        self.sid = str(o.get("sessionID") or o.get("session_id") or self.sid)
        if t == "text":
            return [self._a_text(str(part.get("text") or ""))] if str(part.get("text") or "").strip() else []
        if t == "tool_use":
            st = part.get("state") or {}
            cid, nm = str(part.get("callID") or ""), str(part.get("tool") or "tool")
            nm, inp = opencode_tool(nm, dict(st.get("input") or {}))
            out = [self._a_tool(cid, nm, inp)]
            if st.get("status") in ("completed", "error"):
                out.append(self._u_result(cid, str(st.get("output") or st.get("error") or ""), st.get("status") == "error"))
            return out
        if t == "step_finish":
            tk = part.get("tokens") or {}
            self.real["in"] += int(tk.get("input") or 0) + int((tk.get("cache") or {}).get("read") or 0)
            self.real["cached"] += int((tk.get("cache") or {}).get("read") or 0)
            self.real["out"] += int(tk.get("output") or 0)
            self.cost = getattr(self, "cost", 0.0) + float(part.get("cost") or 0)
            if part.get("reason") == "stop":
                r = self.result()
                r["total_cost_usd"] = round(self.cost, 6)   # opencode on your own key knows the price
                return [r]
            return []
        if t == "error":
            e = o.get("error")
            self.error = str(((e or {}).get("data") or {}).get("message") or (e or {}).get("message") if isinstance(e, dict) else (e or o.get("message") or "error"))
            return [self.result(self.error, True)]
        return []


COPILOT_DENY = ("shell(git push)", "shell(git reset)", "shell(git clean)")
GUARD_DENY = ("git push", "git reset --hard", "git clean", "rm -rf", "git checkout --", "git branch -D")


def guard_note(tool: str) -> str:
    """v0.78 what is still guarded on this tool: the kit watches its shell commands as they stream (firewall → the stage
    stops and the ticket waits for you), plus the tool's own controls."""
    own = {"codex": "Codex's sandbox keeps writes inside the worktree, no network",
           "copilot": "Copilot refuses git push, git reset and git clean before they run"}.get(tool, "")
    return own


def unguarded_note(tool: str) -> str:
    p = PROFILES[tool]
    own = guard_note(tool)
    return (f"runs on {p['label']} — partly guarded: the kit can't block this tool's calls before they run, but it watches its "
            f"shell commands and stops the stage on a firewall hit (the ticket then waits for you).{(' ' + own + '.') if own else ''} "
            "The merge gate and checks still decide what lands.")


def call_key(name: str, inp: dict) -> str:
    """One tool call, as the guard's hook and the tool's stream both describe it (tool + file or command)."""
    inp = inp if isinstance(inp, dict) else {}
    v = inp.get("file_path") or inp.get("path") or inp.get("command") or json.dumps(inp, sort_keys=True)
    return f"{name}|{str(v).replace(chr(92), '/').strip()[:500]}"


def watch(workdir: Path, cwd: Path, evt: dict, checked: set | None = None) -> list[str]:
    """What the kit's guard and firewall say about the tool calls in one translated event ([] = nothing).
    v0.80.5: the same `hooks.guard` Claude Code's calls go through, on every tool's events — shell commands, edits and
    reads alike — instead of a list of substrings ("rm -rf" stopped a run that cleaned its own build folder, and
    `git -C . push` walked past "git push"). The guard always runs; the firewall adds its rules unless it is off.
    These calls have already happened (another tool's stream is read after the fact): a hit stops the run and asks.
    v0.80.39 `checked`: calls the kit's guard already decided through the tool's own hook (a guarded tool) are skipped —
    a call it refused never ran, and stopping the stage for it made every refusal a held ticket. A call the hook never
    saw (the plugin didn't load, an old tool version) is still checked here."""
    if evt.get("type") != "assistant":
        return []
    calls = [b for b in ((evt.get("message") or {}).get("content") or []) if isinstance(b, dict) and b.get("type") == "tool_use"]
    if not calls:
        return []
    from . import hooks as _hk
    out: list[str] = []
    fw_mode = "off"
    try:
        from . import firewall as _fw
        fw_mode = _fw.settings(Path(workdir))
    except Exception:
        _fw = None
    for b in calls:
        name, inp = str(b.get("name") or ""), (b.get("input") if isinstance(b.get("input"), dict) else {})
        if checked and call_key(name, inp) in checked:
            continue
        if name == "Delete":
            name, inp = "Write", dict(inp, content="")
        try:
            verdict, why = _hk.guard("", {"tool_name": name, "tool_input": inp, "cwd": str(cwd)}, {"cwd": str(cwd)}, Path(workdir), [])
        except Exception as e:
            verdict, why = "deny", f"the guard could not check a {name} call ({type(e).__name__})"
        if verdict == "deny":
            out.append(why.replace("AgenticKit guard: ", ""))
        if name == "Bash":
            cmd = str(inp.get("command") or "")
            if _pushes(cmd):
                out.append("`git push` — the kit pushes after its merge gate; an agent run never does")
            if _fw is not None and fw_mode != "off" and cmd.strip():
                try:
                    out += _fw.scan(cmd, Path(cwd), Path(workdir))
                except Exception:
                    pass
    return list(dict.fromkeys(out))[:6]


def _pushes(cmd: str) -> bool:
    """A real `git … push` in the command, however git is reached (`git -C . push`, `/usr/bin/git push`, after `&&`)."""
    from . import hooks as _hk
    for seg in _hk._SEG_SPLIT_RE.split(cmd or ""):
        t = _hk._cmd_toks(seg.strip())
        if not t or _hk._base(t[0]) != "git":
            continue
        rest, i = t[1:], 0
        while i < len(rest) and rest[i].startswith("-"):
            i += 2 if rest[i] in {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"} else 1
        if i < len(rest) and rest[i].lower() == "push":
            return True
    return False


def status(workdir: Path | None = None, fresh: bool = False) -> list[dict]:
    """Per tool: installed (and where). Sign-in checks come with the connect panel."""
    out = []
    if fresh:
        _WORKS.clear()          # v0.80.21 "check again" really checks again: a tool installed (or broken) since is seen now
    for tid, p in PROFILES.items():
        exe = find_bin(tid, check=True)
        rows, live = model_rows(tid, fresh) if exe else ([(m, m) for m in p["models"]], False)
        ms = [m for m, _ in rows]
        out.append({"id": tid, "label": p["label"], "installed": bool(exe), "path": exe, "models": ms, "models_live": live,
                    "models_main": main_models(ms), "model_labels": {m: l for m, l in rows if l != m},
                    "install": install_cmd(tid) or p["install"], "install_alt": (SETUP.get(tid) or {}).get("alt", ""),
                    "needs": (SETUP.get(tid) or {}).get("needs", ""), "docs": (SETUP.get(tid) or {}).get("docs", ""),
                    "on_path": bool(exe) and any(shutil.which(b) for b in p.get("bins", ())),
                    "signin_hint": SIGNIN_HINT.get(tid, ""), "usage": p["usage"], "sandbox": p.get("sandbox", ""), "beta": bool(p.get("beta")),
                    "note": p.get("note", ""), "can_login": bool(p.get("login"))})
    return out


# ---------------- connect: installed · signed in · sign in (v0.77.1) ----------------
# The kit never reads, stores or sends a tool's credentials. It asks the tool's own CLI whether it is signed in, and
# starts the tool's own login, showing what it prints (a link to open, a code to enter).
import re as _re
import subprocess as _sp
import sys as _sys
import threading as _th

_SIGNED: dict[str, tuple[float, bool, str]] = {}   # tool → (when, signed in, detail); cached a few minutes
SIGNED_TTL = 300
_LOGINS: dict[str, dict] = {}
_URL = _re.compile(r"https?://[^\s'\"<>]+")
_CODE = _re.compile(r"\b([A-Z0-9]{4}-[A-Z0-9]{4,5})\b")
_NOT = ("not logged", "not signed", "logged out", "no credentials", "please log in", "please login", "unauthenticated", "not authenticated")


def _claude_signed_in() -> tuple[bool, str]:
    try:
        from .plan import _read_credentials
        if _read_credentials():
            return True, "signed in (Claude plan)"
    except Exception:
        pass
    if os.environ.get("ANTHROPIC_API_KEY"):
        return True, "API key in the environment"
    return False, "not signed in — run `claude` once and sign in"


def signed_in(tool: str, fresh: bool = False, run=_sp.run) -> tuple[bool, str]:
    """(signed in?, detail) — from the tool's own status command; cached SIGNED_TTL seconds."""
    hit = _SIGNED.get(tool)
    if hit and not fresh and time.time() - hit[0] < SIGNED_TTL:
        return hit[1], hit[2]
    if tool == "claude":
        ok, why = _claude_signed_in()
    else:
        exe = find_bin(tool)
        prof = PROFILES.get(tool) or {}
        if not exe:
            ok, why = False, "not installed"
        elif "status" not in prof:   # no status command: its credentials file, an API key, or we can't tell before a run
            fn = prof.get("status_fn")
            if prof.get("env_key") and os.environ.get(prof["env_key"]):
                ok, why = True, f"{prof['env_key']} is set"
            elif fn:
                ok, why = fn()
            else:
                ok, why = True, "sign-in can't be checked before a run — the first run says if it isn't"
        else:
            try:
                r = run([exe] + list(PROFILES[tool]["status"]), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, stdin=_sp.DEVNULL)
                out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
                low = out.lower()
                ok = r.returncode == 0 and not any(n in low for n in _NOT)
                why = (out.splitlines() or [""])[0].lstrip("✓✔✗×• ").strip()[:160] if out else ("signed in" if ok else f"exit {r.returncode}")
            except Exception as e:   # a hung or missing status command must not break the panel
                ok, why = False, f"couldn't check: {type(e).__name__}"
    _SIGNED[tool] = (time.time(), ok, why)
    return ok, why


def connect_status(workdir: Path | None = None, fresh: bool = False) -> list[dict]:
    out = [{"id": "claude", "label": "Claude Code", "installed": bool(shutil.which("claude")), "path": shutil.which("claude") or "",
            "models": ["sonnet", "opus", "haiku", "fable"], "install": "npm install -g @anthropic-ai/claude-code", "usage": "real",
            "sandbox": "", "guarded": True, "runner": False}]
    out += [dict(x, guarded=False, runner=True) for x in status(workdir, fresh)]
    st = settings(workdir) if workdir else {"off": [], "on_limit": {}}
    lim = limits(workdir) if workdir else {}
    tests = _tests_load(workdir) if workdir else {}
    for x in out:
        x["signed_in"], x["detail"] = signed_in(x["id"], fresh) if x["installed"] or x["id"] == "claude" else (False, "not installed")
        x["on"] = x["id"] not in st["off"]           # v0.77.5 your on/off switch per tool
        x["trusted"] = x["id"] in st.get("trusted", [])
        x["limited"] = lim.get(x["id"])
        x["on_limit"] = st["on_limit"].get(x["id"], "")
        x["test"] = tests.get(x["id"])
        if x["test"] and not x["test"].get("ok") and not x["test"].get("trust") and needs_trust(str(x["test"].get("error") or "")):
            x["test"] = dict(x["test"], trust=True)   # v0.79.2 a result saved before the kit asked about trust
        lg = _LOGINS.get(x["id"])
        x["login"] = _login_view(lg) if lg else None
    return out


def connected(workdir: Path | None = None) -> list[str]:
    """Tool ids that are installed, signed in and switched on (from the cache when fresh enough)."""
    return [x["id"] for x in connect_status(workdir) if x["installed"] and x["signed_in"] and x["on"]]


def _login_view(lg: dict) -> dict:
    text = "".join(lg["out"])[-4000:]
    urls = _URL.findall(text)
    codes = _CODE.findall(text)
    return {"running": lg["proc"].poll() is None, "rc": lg["proc"].poll(), "url": urls[-1] if urls else "",
            "code": codes[-1] if codes else "", "output": text[-1500:], "started": lg["t"]}


def login_start(tool: str, popen=_sp.Popen) -> dict:
    """Start the tool's own login in the background and capture what it prints. One at a time per tool."""
    if tool not in PROFILES:
        raise ValueError(f"unknown tool {tool}")
    lg = _LOGINS.get(tool)
    if lg and lg["proc"].poll() is None:
        return _login_view(lg)
    exe = find_bin(tool)
    if not exe:
        raise RuntimeError(f"{PROFILES[tool]['label']} isn't installed — {PROFILES[tool]['install']}")
    env = dict(os.environ, NO_COLOR="1", TERM="dumb", BROWSER=os.environ.get("BROWSER", ""))
    p = popen([exe] + list(PROFILES[tool]["login"]), stdout=_sp.PIPE, stderr=_sp.STDOUT, stdin=_sp.DEVNULL,
              text=True, encoding="utf-8", errors="replace", env=env)
    lg = {"proc": p, "out": [], "t": time.time()}
    _LOGINS[tool] = lg

    def pump():
        try:
            for line in p.stdout:
                lg["out"].append(line)
                if len(lg["out"]) > 400:
                    del lg["out"][:200]
        except Exception:
            pass
        _SIGNED.pop(tool, None)   # check again once the login ends

    _th.Thread(target=pump, daemon=True).start()
    return _login_view(lg)


def login_view(tool: str) -> dict | None:
    lg = _LOGINS.get(tool)
    return _login_view(lg) if lg else None


def login_cancel(tool: str) -> None:
    lg = _LOGINS.pop(tool, None)
    if lg and lg["proc"].poll() is None:
        try:
            lg["proc"].kill()
        except Exception:
            pass


def terminal_command(tool: str, bare: bool = False) -> list[str]:
    """argv that opens a terminal window running the tool's login (the fallback when its login can't be captured).
    `bare` (v0.80.27): the tool itself, no login — to trust the kit's hook in Codex (/hooks)."""
    exe = find_bin(tool) or (PROFILES.get(tool) or {}).get("bins", ("claude",))[0]
    prof = PROFILES.get(tool) or {}
    login = "" if bare else (" ".join(prof.get("login_term") or prof.get("login") or []) if tool in PROFILES else "")
    line = f'"{exe}" {login}'.strip()
    if _sys.platform.startswith("win"):
        return ["cmd", "/c", "start", "", "cmd", "/k", line]
    if _sys.platform == "darwin":
        # v0.80.21 the quotes around the path broke the AppleScript string: escaped now (the sign-in terminal never opened)
        return ["osascript", "-e", 'tell application "Terminal" to do script "' + line.replace('\\', '\\\\').replace('"', '\\"') + '"']
    for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm"):
        if shutil.which(term):
            return [term, "-e", line] if term != "gnome-terminal" else [term, "--", "sh", "-c", line + "; exec sh"]
    return []


# ---------------- without Claude (v0.79.4) ----------------
def claude_free(workdir: Path) -> dict | None:
    """{tool, model} when this project runs without Claude (CLI agents on, every role on a tool), else None.
    Then nothing falls back to Claude: the planner, docs → plan and exceptions run on the tool or wait for you."""
    try:
        s = settings(Path(workdir))
    except Exception:
        return None
    d = s.get("default")
    if s["enabled"] and d and d["tool"] in PROFILES and d["tool"] not in s["off"]:
        return dict(d)
    return None


# ---------- v0.80: a tool gets its own key, never another provider's ----------
OWN_KEYS = {"cursor": ("CURSOR_API_KEY",), "codex": ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"),
            "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "antigravity": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
            "qwen": ("DASHSCOPE_API_KEY", "QWEN_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"),
            "copilot": ("GH_TOKEN", "GITHUB_TOKEN", "COPILOT_GITHUB_TOKEN"), "kimi": ("MOONSHOT_API_KEY", "KIMI_API_KEY"),
            "opencode": ()}
_CLAUDE_KEY_RE = _re0.compile(r"^(ANTHROPIC_|CLAUDE_CODE_OAUTH|CLAUDE_API_|AWS_BEARER_TOKEN_BEDROCK)", _re0.I)


def tool_env(workdir, tool: str, base=None) -> dict:
    """The environment a tool's process starts with: everything the run has, minus Claude / gateway credentials and
    the other tools' keys. (A tool run inherited ANTHROPIC_API_KEY and the gateway token before; a prompt-injected
    tool could print them.) opencode keeps provider keys: it is a front end for whichever provider you configured."""
    env = dict(os.environ if base is None else base)
    own = set(OWN_KEYS.get(tool, ()))
    if PROFILES.get(tool, {}).get("env_key"):
        own.add(PROFILES[tool]["env_key"])
    drop = {k for ks in OWN_KEYS.values() for k in ks} if tool != "opencode" else set()
    try:
        from .config_file import models_endpoint
        ep = models_endpoint(Path(workdir)) or {}
        for k in (ep.get("auth_token_env"), (ep.get("fallback") or {}).get("auth_token_env")):
            if k:
                drop.add(str(k))
    except Exception:
        pass
    for k in list(env):
        if k in own:
            continue
        if k in drop or _CLAUDE_KEY_RE.match(k):
            env.pop(k, None)
    return env


def run_once(workdir: Path, tool: str, model: str, prompt: str, cwd: Path, timeout_s: float = 1800,
             on_event=None, readonly: bool = False, idle_s: float = 900, stop=None) -> dict:
    """One blocking session on a tool (planner, docs → plan): {text, error, usage}. Writes allowed unless readonly."""
    import subprocess as _s
    import uuid as _uuid
    if "\n" in prompt and not _argv_safe(tool):
        prompt = to_file(workdir, f"once-{tool}-{_uuid.uuid4().hex[:8]}", prompt)
    if readonly:
        argv, data = readonly_command(tool, prompt, model, trust=trusted(workdir, tool))
    else:
        argv, data = command(workdir, tool, prompt, model)
    env = dict(tool_env(workdir, tool), CLAUDE_PROJECT_DIR=str(Path(workdir)))   # v0.79.5 tools that run .claude/settings.json hooks
    for k in ("AGENTICKIT_TASK_ID", "AGENTICKIT_TICKET"):
        env.pop(k, None)   # not a ticket run: the done-gate stays out
    # v0.80.4: the shared session helper — both pipes drained (a chatty stderr dead-locked the old reader), a real
    # wall-clock limit (the old one was only checked when a line arrived), an idle limit, and the whole tree stopped.
    from . import sessions as _ses
    tr, box = Translator(tool, prompt), {"res": None}

    def on_line(raw: bytes) -> None:
        try:
            o = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return
        for e in tr.feed(o):
            if on_event:
                try:
                    on_event(e)
                except Exception:
                    pass
            if e.get("type") == "result":
                box["res"] = e
    r = _ses.run_blocking(argv, cwd=cwd, env=env, data=data, timeout_s=timeout_s, idle_s=idle_s, on_line=on_line, stop=stop)
    res, err_txt = box["res"], r["stderr"]
    if r["timed_out"] or r["idle"] or r["stopped"]:
        why = (f"stopped after {int(timeout_s / 60)} minutes" if r["timed_out"] else
               f"stopped: no output for {int(idle_s / 60)} minutes" if r["idle"] else "stopped")
        return {"text": "\n".join(tr.texts), "error": why, "usage": tr.usage()}

    class p:   # noqa: N801 — the lines below read p.returncode
        returncode = r["rc"]
    text = ((res or {}).get("result") or "\n".join(tr.texts)).strip()
    err = ""
    if (res or {}).get("is_error") or (tr.error and p.returncode not in (0, None)):
        # v0.80.8 an error result is an error, not the answer (a tool's "rate limit exceeded" was handed on as the plan)
        return {"text": "", "error": (tr.error or text or err_txt.strip()[-300:] or f"{tool} exited {p.returncode}")[:600], "usage": tr.usage()}
    if not text:
        err = tr.error or err_txt.strip()[-300:] or f"{tool} exited {p.returncode}"
        if needs_trust(err_txt + (tr.error or "")):
            err = f"{PROFILES[tool]['label']} asks to trust this project folder first — allow it on its card (Settings → Providers)"
    return {"text": text, "error": err, "usage": tr.usage()}


# ---------------- read-only questions (dashboard chat) (v0.77.2) ----------------
TRUST_WORDS = ("workspace trust required", "do you trust the contents of this directory")


def needs_trust(text: str) -> bool:
    low = (text or "").lower()
    return any(w in low for w in TRUST_WORDS)


def trusted(workdir: Path | None, tool: str) -> bool:
    try:
        return bool(workdir) and tool in settings(Path(workdir))["trusted"]
    except Exception:
        return False


def readonly_command(tool: str, prompt: str, model: str = "", extra: list[str] | None = None, trust: bool = False) -> tuple[list[str], bytes | None]:
    """argv + stdin for a question that must not change files: Codex in its read-only sandbox, Cursor without --force
    (it only proposes edits)."""
    exe = find_bin(tool)
    if not exe:
        raise RuntimeError(f"{PROFILES[tool]['label']} isn't installed")
    if tool == "codex":
        a = ["exec", "--json", "--sandbox", "read-only", "--skip-git-repo-check"] + (["-m", model] if model else []) + list(extra or []) + ["-"]
        return [exe] + a, prompt.encode("utf-8")
    if tool == "cursor":   # without --force it asks to trust the folder first; --trust only after you allowed it (v0.78.2)
        return [exe, "-p", prompt, "--output-format", "stream-json"] + (["--trust"] if trust else []) + (["--model", model] if model else []), None
    if tool == "antigravity":   # its own read-only mode
        return [exe, "-p", prompt, "--output-format", "stream-json", "--mode", "plan"] + (["--model", model] if model else []), None
    if tool in ("gemini", "qwen"):   # plan mode: read-only
        return [exe, "-p", prompt, "--output-format", "stream-json", "--approval-mode", "plan"] + (["--model", model] if model else []), None
    if tool == "copilot":                             # no --allow-all-tools: tool calls that would change things are refused
        return [exe, "-p", prompt, "--output-format", "json", "--no-auto-update"] + (["--model", model] if model else []), None
    if tool == "opencode":                            # opencode's built-in read-only "plan" agent
        return [exe] + _oc_head() + ["--format", "json", "--agent", "plan"] + (["-m", model] if model else []) + [prompt], None
    raise ValueError(f"{PROFILES[tool]['label']} can't answer read-only questions (its print mode approves every tool call)")


def parse_model(m: str) -> tuple[str, str] | None:
    """'cli:codex:gpt-5' → ('codex', 'gpt-5'); 'cli:cursor' → ('cursor', ''); anything else → None."""
    if not str(m or "").startswith("cli:"):
        return None
    parts = str(m).split(":", 2)
    tool = parts[1] if len(parts) > 1 else ""
    model = parts[2] if len(parts) > 2 else ""
    if model and not model_ok(model):   # v0.80: a model name goes on a command line
        return None
    return (tool, model) if tool in PROFILES else None


_MODEL_NAME = _re0.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/:@\[\]]{0,79}$")


def model_ok(model: str) -> bool:
    """A model name is letters, digits and . _ - / : @ [ ] — never a space or a leading dash (it becomes an argument)."""
    return bool(_MODEL_NAME.match(str(model or "")))


def ticket_refusal(workdir, m: str) -> str:
    """'' when a run may start with model 'cli:<tool>[:<model>]', else why not (v0.80: the switch must be on)."""
    pm = parse_model(m)
    if not pm:
        return "unknown agent tool or model name"
    st = settings(Path(workdir))
    if not st.get("enabled"):
        return "other agent tools are off for this project (Settings → Agents & models → Other agent tools)"
    if pm[0] in (st.get("off") or []):
        return f"{PROFILES[pm[0]]['label']} is switched off for this project"
    return ""


def codex_mcp_args(name: str, command: str, args: list[str]) -> list[str]:
    """`-c` overrides that give one `codex exec` an MCP server (TOML values; the server is only for this call)."""
    return ["-c", f"mcp_servers.{name}.command={json.dumps(command)}", "-c", f"mcp_servers.{name}.args={json.dumps(list(args))}"]


def codex_writable_dirs(workdir: Path, cwd: Path) -> list[str]:
    """`--add-dir` for a Codex writer stage: the project's .brain (the board grant a Claude stage gets). v0.80.30: not
    the git folders — Codex's Windows sandbox denies writes to a repository's .git whatever is added (seen live: the
    index stayed read-only), so the kit commits for Codex instead (KIT_COMMITS_NOTE, native)."""
    out: list[str] = []
    try:
        b = (Path(workdir) / ".brain").resolve()
        here = Path(cwd).resolve()
        if b.is_dir() and here not in (b, *b.parents) and b not in (here, *here.parents):
            out += ["--add-dir", str(b)]
    except OSError:
        pass
    return out


def kit_commit(cwd: Path, env: dict, message: str) -> str:
    """v0.80.30 commit what a Codex stage left in the folder (it can't commit itself). The run's environment carries
    the commit trailers (AgenticKit-Run / Ticket / Agent, githooks). Ignored files stay out. Returns the new sha, or
    '' when there was nothing to commit or git refused."""
    def g(*a):
        return _bounded(["git", "-C", str(cwd), *a], capture_output=True, text=True, timeout=120, env=env)
    try:
        merging = g("rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0   # v0.80.33 a merge the kit started
        if not g("status", "--porcelain").stdout.strip() and not merging:
            return ""
        if g("add", "-A").returncode != 0:
            return ""
        # a merge whose resolution keeps the branch's side has no staged diff — it still has to be concluded (seen live:
        # the merge was left open, and the next stage found main still missing from the branch)
        if not merging and not g("diff", "--cached", "--name-only").stdout.strip():
            return ""
        r = g("commit", "-q", "-m", message)
        if r.returncode != 0:
            return ""
        return g("rev-parse", "HEAD").stdout.strip()
    except Exception:
        return ""


def kit_merge_integration(workdir: Path, cwd: Path, env: dict) -> dict:
    """v0.80.32 merge the integration branch into a run's branch for a tool that can't write .git (Codex). Conflicts are
    left as markers for the agent to resolve; the kit's commit after the stage concludes the merge.
    {note: what to tell the agent, log: one line for the run log} — both '' when nothing was merged."""
    def g(*a, at=cwd):
        return _bounded(["git", "-C", str(at), *a], capture_output=True, text=True, timeout=180, env=env)
    try:
        from .config_file import git_policy
        ib = git_policy(Path(workdir)).get("integration_branch") or ""
    except Exception:
        ib = ""
    if not ib:
        ib = g("rev-parse", "--abbrev-ref", "HEAD", at=workdir).stdout.strip() or "main"
    if g("merge-base", "--is-ancestor", ib, "HEAD").returncode == 0:
        return {"note": "", "log": ""}   # already up to date with it
    if g("status", "--porcelain", "--untracked-files=no").stdout.strip():
        g("add", "-A")
        g("commit", "-q", "-m", "work in progress before merging " + ib)
    r = g("merge", "--no-edit", ib)
    if r.returncode == 0:
        return {"note": f"## {ib} is merged\nThe kit merged `{ib}` into your branch before this stage (cleanly). Don't run git; "
                        "re-run the tests and fix what the merge broke, if anything.",
                "log": f"the kit merged {ib} into the branch (clean)"}
    files = [l[3:].strip() for l in g("status", "--porcelain").stdout.splitlines() if l[:2] in ("UU", "AA", "DU", "UD", "AU", "UA")]
    if not files:
        g("merge", "--abort")
        return {"note": "", "log": f"the kit couldn't merge {ib}: {(r.stderr or r.stdout).strip()[-200:]}"}
    return {"note": (f"## {ib} is merged — resolve the conflicts\nThe kit merged `{ib}` into your branch before this stage. These "
                     f"files have conflict markers (<<<<<<< ======= >>>>>>>): {', '.join(files[:20])}. Resolve every marker "
                     "keeping both sides' intent, re-run the tests, and don't run git — the kit's commit ends the merge."),
            "log": f"the kit merged {ib} into the branch; conflicts left for Codex in {', '.join(files[:6])}"}


KIT_COMMIT_TOKEN = "kit-commit"
KIT_COMMITS_NOTE = ("## Commits on Codex\nCodex's sandbox can't write this repository's .git folder, so `git add` and `git commit` "
                    "fail here — don't run them. Leave your changes in the folder: when your stage ends the kit commits them for "
                    "you. Wherever these instructions say to commit, skip it; where they ask for a commit sha, write "
                    f"`{KIT_COMMIT_TOKEN}` (e.g. `FINAL: BUILT {KIT_COMMIT_TOKEN}`). The same holds for `git merge`, rebase and "
                    "push: the kit merges main into your branch for you when a ticket needs it, and only the kit pushes.")


def codex_stage_mcp_args(workdir: Path, role: str, cwd: Path | None = None) -> list[str]:
    """v0.80.27 a Codex stage gets the same MCP servers a Claude stage of that role gets (the kit's brain tools, the
    project's enabled .mcp.json servers such as a Unity MCP) — passed with -c for this call only; your ~/.codex is
    untouched. Servers started by a command only (Codex's `url` servers are left to your own config)."""
    try:
        from .mcpcfg import mcp_config_for
        p = mcp_config_for(Path(workdir), role, cwd)
        servers = (json.loads(p.read_text(encoding="utf-8")).get("mcpServers") or {}) if p else {}
    except Exception:
        return []
    out: list[str] = []
    for name, spec in servers.items():
        if not isinstance(spec, dict) or not spec.get("command"):
            continue
        key = re.sub(r"[^A-Za-z0-9_-]", "_", str(name))
        out += codex_mcp_args(key, str(spec["command"]), [str(a) for a in (spec.get("args") or [])])
        env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()}
        if env:
            out += ["-c", f"mcp_servers.{key}.env={{" + ",".join(f"{json.dumps(k)}={json.dumps(v)}" for k, v in env.items()) + "}"]
    return out


OC_MCP_FILE = ".opencode/opencode.json"


def opencode_mcp_doc(servers: dict, major: int) -> dict:
    """.mcp.json's mcpServers → opencode's own config: opencode 2 `mcp.servers.<name>`, opencode 1 `mcp.<name>`
    (`type: local` with a command list and `environment`, or `type: remote` with a url and headers)."""
    out = {}
    for name, spec in (servers or {}).items():
        if not isinstance(spec, dict):
            continue
        key = re.sub(r"[^A-Za-z0-9_-]", "_", str(name))
        if spec.get("command"):
            e = {"type": "local", "command": [str(spec["command"])] + [str(a) for a in (spec.get("args") or [])]}
            if spec.get("env"):
                e["environment"] = {str(k): str(v) for k, v in spec["env"].items()}
        elif spec.get("url"):
            e = {"type": "remote", "url": str(spec["url"])}
            if spec.get("headers"):
                e["headers"] = {str(k): str(v) for k, v in spec["headers"].items()}
        else:
            continue
        out[key] = e
    return {"mcp": {"servers": out}} if major >= 2 else {"mcp": {k: dict(v, enabled=True) for k, v in out.items()}}


def opencode_stage_mcp(workdir: Path, role: str, cwd: Path) -> list[str]:
    """v0.80.39 an opencode stage gets the MCP servers a Claude stage of that role gets: written to the run folder's
    `.opencode/opencode.json` (kept out of git). A file there that git tracks — the project's own — is left alone.
    Returns the server names written."""
    from .mcpcfg import mcp_config_for
    p = mcp_config_for(Path(workdir), role, cwd)
    servers = (json.loads(p.read_text(encoding="utf-8")).get("mcpServers") or {}) if p else {}
    cwd = Path(cwd)
    f = cwd / OC_MCP_FILE
    try:
        if _bounded(["git", "-C", str(cwd), "ls-files", "--error-unmatch", OC_MCP_FILE], capture_output=True,
                          timeout=15).returncode == 0:
            return []
    except Exception:
        pass
    mark = cwd / ".opencode" / ".agentickit-mcp"   # the hash of what the kit wrote last: only that file is ever replaced
    if f.exists():
        try:
            mine = mark.read_text(encoding="utf-8").strip() == hashlib.sha256(f.read_bytes()).hexdigest()
        except OSError:
            mine = False
        if not mine:
            return []   # yours (not tracked, but not the kit's either): never overwritten or removed
    doc = opencode_mcp_doc(servers, opencode_major())
    names = list((doc["mcp"].get("servers") if "servers" in doc["mcp"] else doc["mcp"]).keys())
    if not names:
        if f.exists():
            try:
                f.unlink()   # a previous stage's servers don't carry over to a role that gets none
                mark.unlink()
            except OSError:
                pass
        return []
    f.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(doc, indent=1) + "\n"
    f.write_text(text, encoding="utf-8")
    mark.write_text(hashlib.sha256(f.read_bytes()).hexdigest(), encoding="utf-8")
    try:
        from .toolguard import _exclude
        _exclude(cwd, OC_MCP_FILE)
        _exclude(cwd, ".opencode/.agentickit-mcp")
    except Exception:
        pass
    return names


async def ask(workdir: Path, tool: str, model: str, prompt: str, timeout_s: float = 300, extra: list[str] | None = None) -> dict:
    """{text, error, usage} — one read-only question to a connected tool, run in the project folder."""
    import asyncio
    import uuid as _uuid
    if "\n" in prompt and not _argv_safe(tool):   # v0.77.5 Windows .cmd shims cut a multi-line argument
        prompt = to_file(workdir, f"ask-{tool}-{_uuid.uuid4().hex[:8]}", prompt)
    argv, data = readonly_command(tool, prompt, model, extra, trust=trusted(workdir, tool))
    proc = await asyncio.create_subprocess_exec(*argv, cwd=str(workdir), stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=tool_env(workdir, tool))
    so, se, _timed_out = await _communicate(proc, data, timeout_s)   # v0.80.4: a timeout stops the whole tree
    if _timed_out:
        raise asyncio.TimeoutError()
    tr = Translator(tool, prompt)
    res = None
    for line in so.decode("utf-8", "replace").splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        for e in tr.feed(o):
            if e.get("type") == "result":
                res = e
    text = (res or {}).get("result") or "\n".join(tr.texts)
    err = "" if text.strip() else (tr.error or se.decode("utf-8", "replace").strip()[-300:] or f"{tool} exited {proc.returncode}")
    if not text.strip() and needs_trust(so.decode("utf-8", "replace") + se.decode("utf-8", "replace")):
        err = f"{PROFILES[tool]['label']} asks to trust this project folder first — allow it on its card (Settings → Providers)"
    return {"text": text.strip(), "error": err if (res or {}).get("is_error") or not text.strip() else "", "usage": tr.usage()}


# ---------------- test a tool (v0.77.5) ----------------
TEST_PROMPT = "This is a connection test from AgenticKit. Do not use any tools. Reply with exactly AFK-OK and nothing else."


async def test(workdir: Path, tool: str, model: str = "", timeout_s: float = 150) -> dict:
    """One tiny read-only question in an empty scratch folder: is it installed, signed in, does the model exist, and does
    its output still parse? Keeps the raw output as a sample (.agentickit/cli-samples/<tool>.jsonl) for a later look."""
    import asyncio
    t0 = time.time()
    scratch = Path(workdir) / ".agentickit" / "cli-test"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        try:
            argv, data = readonly_command(tool, TEST_PROMPT, model, trust=trusted(workdir, tool))
        except ValueError:
            argv, data = command(workdir, tool, TEST_PROMPT, model)
    except RuntimeError:   # v0.78.2 not found anywhere: say how to install it, or which folder to add to PATH
        st = SETUP.get(tool) or {}
        out = {"ok": False, "ms": 0, "missing": True, "at": time.time(),
               "error": f"not installed (looked on PATH and in the folders its installer uses) — press install, or run "
                        f"`{install_cmd(tool) or PROFILES[tool]['install']}`; if it is installed, add its folder to PATH and press test again"
                        + (f" · steps: {st['docs']}" if st.get("docs") else "")}
        tests = _tests_load(workdir); tests[tool] = out; _tests_save(workdir, tests)
        return out
    try:
        proc = await asyncio.create_subprocess_exec(*argv, cwd=str(scratch),
                                                    stdin=asyncio.subprocess.PIPE if data is not None else asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=tool_env(workdir, tool))
        so, se, _timed_out = await _communicate(proc, data, timeout_s)   # v0.80.4: a timeout stops the whole tree
        if _timed_out:
            raise asyncio.TimeoutError()
    except asyncio.TimeoutError:
        return {"ok": False, "error": f"no answer in {int(timeout_s)} s", "ms": int((time.time() - t0) * 1000)}
    except OSError as e:
        return {"ok": False, "error": f"couldn't start it: {e}", "ms": 0}
    raw = so.decode("utf-8", "replace")
    err = se.decode("utf-8", "replace")
    d = Path(workdir) / ".agentickit" / "cli-samples"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{tool}.jsonl").write_text("\n".join(raw.splitlines()[:300]), encoding="utf-8")
    tr, events, lines, unknown = Translator(tool, TEST_PROMPT), 0, 0, set()
    for line in raw.splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        lines += 1
        ev = tr.feed(o)
        events += len(ev)
        if not ev and isinstance(o, dict):
            unknown.add(str(o.get("type") or o.get("role") or "?"))
    text = "\n".join(tr.texts).strip()
    ok = "AFK-OK" in text
    out = {"ok": ok, "ms": int((time.time() - t0) * 1000), "rc": proc.returncode, "text": text[:200], "events": events,
           "path": argv[0], "on_path": any(shutil.which(b) for b in PROFILES[tool].get("bins", ())),
           "json_lines": lines, "ignored_types": sorted(unknown)[:12], "usage": tr.usage(), "at": time.time()}
    if not ok:
        blob = " ".join([tr.error, err[-1500:]])   # v0.80.2: the tool's error output only, not its answer
        out["error"] = (tr.error or (err.strip().splitlines() or [""])[-1])[:300] if (tr.error or err.strip()) else (
            "it answered, but not in the format the kit reads" if lines and not text else "no answer")
        if lines == 0:
            out["error"] = (err.strip()[-300:] or "no JSON output — the tool's flags may have changed")
        if looks_limited(blob):
            set_limited(workdir, tool, blob.strip()[:300])
            out["limited"] = True
        if needs_trust(blob + " " + raw[-1500:]):   # v0.78.2 a question for you, kept on the card until you answer
            out["trust"] = True
            out["error"] = f"{PROFILES[tool]['label']} asks to trust this project's folders before it works here — Allow or Don't on its card"
        if any(n in blob.lower() for n in _NOT) or "login" in blob.lower() and "required" in blob.lower():
            out["error"] = "not signed in — " + out["error"]
            _SIGNED[tool] = (time.time(), False, "not signed in (from a test)")
    else:
        clear_limited(workdir, tool)
        _SIGNED[tool] = (time.time(), True, "works (tested)")
    tests = _tests_load(workdir)
    tests[tool] = out
    _tests_save(workdir, tests)
    return out


def _tests_path(workdir: Path) -> Path:
    return Path(workdir) / ".agentickit" / "cli-tests.json"


def _tests_load(workdir: Path) -> dict:
    try:
        return json.loads(_tests_path(workdir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _tests_save(workdir: Path, d: dict) -> None:
    try:
        _tests_path(workdir).write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass
