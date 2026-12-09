#!/usr/bin/env python3
"""AgenticKit done-gate hook (UPGRADES §43) — Stop / SubagentStop.

Exits 0 at once when AGENTICKIT_TASK_ID is unset (interactive sessions in the same project).
Otherwise POSTs the hook payload + task_id/ticket (from env) to AGENTICKIT_URL/api/done-gate.
A {"decision":"block","reason":...} answer is printed on stdout so the model continues with
the reason. Always exits 0 (never 2). Fail-open on 404 / unreachable / timeout / bad JSON.
"""
import json
import os
import sys
import urllib.request


def _log(obj):
    path = os.environ.get("AGENTICKIT_HOOK_LOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(obj) + "\n")
    except Exception:
        pass


def main() -> int:
    task_id = os.environ.get("AGENTICKIT_TASK_ID")
    if not task_id:
        return 0  # interactive session — the gate only applies to AgenticKit runs
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    url = os.environ.get("AGENTICKIT_URL", "http://127.0.0.1:7777").rstrip("/")
    body = {k: payload.get(k) for k in (
        "hook_event_name", "session_id", "cwd", "stop_hook_active", "last_assistant_message",
        "agent_type", "agent_id", "transcript_path", "agent_transcript_path", "prompt_id",
        "permission_mode")}
    body["task_id"] = task_id
    body["ticket"] = os.environ.get("AGENTICKIT_TICKET", "")

    # POST timeout: the gate may run the smoke check and the acceptance items' own checks (v0.24
    # done_when), so wait up to just under the hook's own 600 s limit; the daemon bounds its budget.
    timeout = 540
    env_to = os.environ.get("AGENTICKIT_DONE_GATE_TIMEOUT")
    if env_to:
        try:
            timeout = int(env_to)
        except ValueError:
            pass
    else:
        try:
            req = urllib.request.Request(url + "/api/config/redesign")
            with urllib.request.urlopen(req, timeout=5) as r:
                cfg = json.loads(r.read().decode("utf-8"))
            smoke = cfg.get("smoke")
            if smoke:
                mins = 5
                if isinstance(smoke, dict) and smoke.get("timeout_minutes"):
                    mins = smoke["timeout_minutes"]
                timeout = max(timeout, min(int(mins) * 60 + 60, 590))
        except Exception:
            pass

    try:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url + "/api/done-gate", data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        sys.stderr.write(f"AgenticKit done-gate: fail-open ({e})\n")
        _log({"task_id": task_id, "error": str(e)})
        return 0

    _log({"task_id": task_id, "event": body["hook_event_name"], "decision": resp.get("decision"),
          "reason": resp.get("reason"), "blocks": resp.get("blocks")})
    if resp.get("decision") == "block":
        reason = resp.get("reason", "blocked")
        n, cap = resp.get("blocks", 0), resp.get("cap", 0)
        print(json.dumps({"decision": "block",
                          "reason": f"{reason} (done-gate block {n}/{cap})"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
