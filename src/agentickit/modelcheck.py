"""v0.80.54 `afk check-models`: one short call per model through the project's own endpoint, and what the kit makes of
each answer — so a tester on a gateway can check the rejected-model handling (and their fallbacks) in a minute and paste
the result. Nothing in the project changes. Host names and model ids are hidden in the report unless `--show-ids`.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

PROBE_ID = "afk-probe-no-such-model"
PROMPT = "Reply with the single word OK."


def _call(workdir: Path, model_id: str, timeout: float) -> dict:
    """One `claude -p` with every alias pointed at `model_id`, through the project's endpoint."""
    from .claudebin import claude_exe
    from .config_file import side_env
    from .modelretry import MODEL_KEYS
    from . import failures as F
    env = side_env(Path(workdir))
    for k in MODEL_KEYS:
        env[k] = model_id
    t0 = time.time()
    try:
        p = subprocess.run([claude_exe(), "-p", PROMPT, "--model", "sonnet", "--output-format", "stream-json", "--verbose",
                            "--setting-sources", "project,local", "--max-turns", "1"],
                           cwd=str(workdir), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)
        rc, out, err = p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return {"rc": None, "class": "timeout", "detail": f"no answer in {int(timeout)} s", "seconds": round(time.time() - t0, 1),
                "errors": "", "ok": False}
    except OSError as e:
        return {"rc": None, "class": "launch", "detail": str(e)[:200], "seconds": 0, "errors": "", "ok": False}
    errs = F.session_errors(out)
    cls, detail = F.classify(rc, err, errs) if rc != 0 or errs else ("ok", "answered")
    return {"rc": rc, "class": cls, "detail": detail, "seconds": round(time.time() - t0, 1), "ok": rc == 0 and not errs,
            "errors": (err.strip() + "\n" + errs).strip()[-600:], "rejected": F.rejected_model(err + "\n" + errs)}


def _hide(text: str, secrets: list[str]) -> str:
    for s in sorted({x for x in secrets if x and len(x) > 2}, key=len, reverse=True):
        text = text.replace(s, "<id>" if "://" not in s else "<host>")
    return text


def run(workdir: Path, repeat: int = 1, show_ids: bool = False, timeout: float = 90) -> dict:
    """The report: the endpoint kind, a probe with a model id that doesn't exist (must be read as a rejected model), each
    mapped model `repeat` times (does the endpoint sometimes reject one it lists?) and each fallback you set."""
    from .config_file import models_endpoint, is_gateway
    from . import modelretry as MR, __version__
    ep = models_endpoint(Path(workdir))
    cfg = MR.settings(Path(workdir))
    try:
        cc = subprocess.run([__import__("agentickit.claudebin", fromlist=["claude_exe"]).claude_exe(), "--version"],
                            capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        cc = "?"
    rows = []
    probe = _call(workdir, PROBE_ID, timeout)
    rows.append({"what": "probe: a model id that doesn't exist", "want": "model", **probe,
                 "pass": probe["class"] == "model"})
    mapped = {a: m for a, m in ep["map"].items() if m}
    for alias, mid in mapped.items():
        for i in range(max(1, repeat)):
            r = _call(workdir, mid, timeout)
            rows.append({"what": f"{alias} (mapped){f' #{i + 1}' if repeat > 1 else ''}", "want": "ok", **r, "pass": r["ok"]})
    for key, to in cfg["fallback"].items():
        r = _call(workdir, to, timeout)
        rows.append({"what": f"fallback for {key}", "want": "ok", **r, "pass": r["ok"]})
    from .config_file import ALIASES
    hide = [] if show_ids else ([ep["base_url"]] + list(mapped.values()) +
                                [k for k in cfg["fallback"] if k not in ALIASES] + list(cfg["fallback"].values()))
    for r in rows:
        r["errors"] = _hide(r["errors"], hide)
        r["detail"] = _hide(r["detail"], hide)
        r["what"] = _hide(r["what"], hide)
    return {"kit": __version__, "claude_code": cc, "os": os.name, "gateway": is_gateway(ep), "provider": ep["provider"],
            "retry": {"wait_min": cfg["wait_min"], "tries": cfg["tries"], "fallbacks": len(cfg["fallback"])}, "rows": rows,
            "pass": all(r["pass"] for r in rows)}


def report_text(rep: dict) -> str:
    """The block to paste into the issue."""
    L = [f"afk check-models — kit {rep['kit']} · Claude Code {rep['claude_code']} · {'Windows' if rep['os'] == 'nt' else rep['os']}"
         f" · provider {rep['provider']}{' (gateway)' if rep['gateway'] else ''}",
         f"retry: wait {rep['retry']['wait_min']:g} min, {rep['retry']['tries']} tries, {rep['retry']['fallbacks']} fallback(s)"]
    for r in rep["rows"]:
        L.append(f"{'PASS' if r['pass'] else 'FAIL'}  {r['what']}: kit read it as '{r['class']}' ({r['detail']}), rc {r['rc']}, "
                 f"{r['seconds']} s")
        if not r["pass"] and r["errors"]:
            L.append("      " + r["errors"].replace("\n", "\n      ")[:600])
    L.append("overall: " + ("PASS" if rep["pass"] else "FAIL"))
    return "\n".join(L)
