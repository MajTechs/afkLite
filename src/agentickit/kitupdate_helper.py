"""v0.74 the one-click update's helper — standard library only, run with an interpreter outside the kit's environment
(the kit's files, and with pipx its whole environment, are replaced while this runs). See kitupdate.py.

    python -I kitupdate_helper.py <plan.json>

Stops the kit's dashboards, installs the new version, syncs each project's agents and skills (keep / replace),
starts the dashboards and checks each reports the new version; on any failure it puts the backup back and starts
them on the old one. Writes result.json next to the plan.
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

NT = os.name == "nt"
FLAGS = (0x08000000 if NT else 0)   # CREATE_NO_WINDOW


def main(plan_path: str) -> int:
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    logf = open(plan["log"], "a", encoding="utf-8")

    def log(msg):
        logf.write(time.strftime("%H:%M:%S ") + msg + "\n")
        logf.flush()

    res = {"ok": False, "from": plan["from"], "to": plan["to"], "at": time.time(), "log": plan["log"], "patch": plan.get("patch", ""),
           "backup": plan["backup"], "agents": plan["agents"], "rolled_back": False, "error": "", "boards": []}
    try:
        log(f"update {plan['from']} -> {plan['to']} from {plan['source']}")
        time.sleep(2)   # let the dashboard answer the click first
        pids = []
        for b in plan["boards"]:
            p = _ping(b["port"])
            if p and p.get("pid"):
                pids.append(int(p["pid"]))
        if plan.get("this_pid") and int(plan["this_pid"]) not in pids:
            pids.append(int(plan["this_pid"]))
        for pid in pids:
            _kill(pid)
            log(f"stopped pid {pid}")
        time.sleep(3)
        r = _run(plan["install"], timeout=900)
        log(f"install rc={r.returncode}\n{(r.stdout or '')[-3000:]}\n{(r.stderr or '')[-3000:]}")
        if r.returncode != 0:
            raise RuntimeError("the install failed: " + ((r.stderr or r.stdout or "").strip().splitlines() or ["?"])[-1][:200])
        afk = plan.get("afk") or shutil.which("afk") or "afk"
        for b in plan["boards"]:
            wd = b["workdir"]
            if not Path(wd).is_dir():
                continue
            s = _run([afk, "agents", "sync"], cwd=wd, timeout=300)
            log(f"agents sync in {wd}: rc={s.returncode}\n{(s.stdout or '')[-2000:]}")
            if plan["agents"] == "replace":
                n = _replace_edited(Path(wd))
                log(f"replaced {n} edited agent / skill file(s) in {wd} (yours kept as *.agentickit-old)")
        bad = _start_all(plan, afk, plan["to"], log)
        res["boards"] = [{"port": b["port"], "workdir": b["workdir"]} for b in plan["boards"]]
        if bad:
            raise RuntimeError(f"{', '.join(str(x) for x in bad)} did not come back on {plan['to']}")
        res["ok"] = True
        log("done")
    except Exception as ex:
        res["error"] = str(ex)[:400]
        log(f"FAILED: {ex} — rolling back")
        try:
            for b in plan["boards"]:
                p = _ping(b["port"])
                if p and p.get("pid"):
                    _kill(int(p["pid"]))
            time.sleep(2)
            _restore(plan, log)
            res["rolled_back"] = True
            afk = plan.get("afk") or shutil.which("afk") or "afk"
            bad = _start_all(plan, afk, plan["from"], log)
            if bad:
                res["error"] += f" · after the rollback {', '.join(str(x) for x in bad)} did not start — run `afk up` there"
        except Exception as ex2:
            res["error"] += f" · rollback failed: {ex2} — restore {plan['backup']} by hand"
            log(f"rollback failed: {ex2}")
    res["finished"] = time.time()
    Path(plan["result"]).write_text(json.dumps(res, indent=1), encoding="utf-8")
    logf.close()
    return 0 if res["ok"] else 1


def _run(argv, cwd=None, timeout=300):
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=FLAGS, stdin=subprocess.DEVNULL)


def _ping(port, path="/api/ping"):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}{path}", timeout=3) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _kill(pid):
    try:
        if NT:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=20, creationflags=FLAGS)
        else:
            import signal
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):
                time.sleep(0.25)
                try:
                    os.kill(pid, 0)
                except OSError:
                    return
            os.kill(pid, signal.SIGKILL)
    except Exception:
        pass


def _start_all(plan, afk, want_version, log):
    bad = []
    for b in plan["boards"]:
        if not Path(b["workdir"]).is_dir():
            continue
        kw = {"creationflags": 0x00000008 | 0x00000200 | FLAGS} if NT else {"start_new_session": True}
        try:
            subprocess.Popen([afk, "up", "--port", str(b["port"])], cwd=b["workdir"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        except OSError as ex:
            log(f"could not start {b['port']}: {ex}")
            bad.append(b["port"])
            continue
        got = ""
        for _ in range(90):
            time.sleep(1)
            h = _ping(b["port"], "/api/health")
            if h:
                got = str(h.get("version") or "")
                break
        log(f"{b['port']} up={bool(got)} version={got}")
        if got != want_version:
            bad.append(b["port"])
    return bad


def _restore(plan, log):
    pkg = Path(plan["pkg"])
    if pkg.parent.is_dir():
        if pkg.exists():
            shutil.rmtree(pkg, ignore_errors=True)
        with zipfile.ZipFile(plan["backup"]) as z:
            z.extractall(pkg.parent)
        log(f"restored {pkg} from {plan['backup']}")
        return
    rb = plan.get("rollback_install")
    if rb:
        r = _run(rb, timeout=900)
        log(f"reinstalled the old version rc={r.returncode}")
        if r.returncode == 0:
            return
    raise RuntimeError(f"{pkg.parent} is gone and the old version could not be reinstalled")


def _replace_edited(wd: Path) -> int:
    """replace: every *.agentickit-new the sync wrote under .claude/agents and .claude/skills takes the place of your
    edited file; yours is kept as *.agentickit-old."""
    n = 0
    for root in (wd / ".claude" / "agents", wd / ".claude" / "skills"):
        if not root.is_dir():
            continue
        for new in root.rglob("*.agentickit-new"):
            cur = new.with_name(new.name[: -len(".agentickit-new")])
            try:
                if cur.exists():
                    os.replace(cur, cur.with_name(cur.name + ".agentickit-old"))
                os.replace(new, cur)
                n += 1
            except OSError:
                continue
    return n


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
