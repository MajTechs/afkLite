"""v0.14 host instruments for the reactor: what the machine, the daemon and each live
runner are using right now. Cross-platform via psutil (macOS / Windows / Linux); when
psutil is missing the endpoint answers ``{"available": false}`` and the reactor hides
the gauges instead of breaking. Everything here is local process accounting — no
agent work, no tokens.

Sampling is cheap but not free (per-process cpu_percent needs two samples; connection
enumeration walks the socket table), so ``snapshot()`` is throttled to one real sample
per ``MIN_INTERVAL`` seconds and callers get the cached dict in between. Reverse DNS
for remote peers runs in a daemon thread with a cache so a slow resolver never blocks
the event loop.
"""
from __future__ import annotations

import os
import socket
import threading
import time
from typing import Any

try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    psutil = None  # type: ignore

MIN_INTERVAL = 2.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"available": psutil is not None, "at": 0.0}
_net_prev: tuple[float, int, int] | None = None   # (t, bytes_sent, bytes_recv)
_procs: dict[int, Any] = {}                        # pid -> psutil.Process (keeps cpu_percent state)
_dns: dict[str, str] = {}
_dns_pending: set[str] = set()


def _resolve_later(ip: str) -> None:
    """Reverse-resolve ``ip`` off-thread; the next snapshot picks the name up."""
    if ip in _dns or ip in _dns_pending:
        return
    _dns_pending.add(ip)

    def run() -> None:
        name = ""
        try:
            name = socket.gethostbyaddr(ip)[0]
        except Exception:
            name = ""
        with _lock:
            _dns[ip] = name
            _dns_pending.discard(ip)

    threading.Thread(target=run, daemon=True).start()


def _proc(pid: int):
    p = _procs.get(pid)
    if p is None or not p.is_running():
        try:
            p = psutil.Process(pid)
            p.cpu_percent(None)   # prime: first call always 0.0
            _procs[pid] = p
        except Exception:
            return None
    return p


def _proc_info(p, with_conns: bool = True) -> dict[str, Any]:
    d: dict[str, Any] = {"pid": p.pid}
    try:
        with p.oneshot():
            d["name"] = p.name()
            d["cpu"] = round(p.cpu_percent(None), 1)
            d["rss_mb"] = round(p.memory_info().rss / 1048576, 1)
            d["threads"] = p.num_threads()
            try:
                d["status"] = p.status()
            except Exception:
                pass
    except Exception:
        return d
    if with_conns:
        peers: dict[str, int] = {}
        try:
            conns = p.net_connections(kind="inet") if hasattr(p, "net_connections") else p.connections(kind="inet")
            for c in conns:
                if c.status != "ESTABLISHED" or not c.raddr:
                    continue
                ip = c.raddr[0]
                _resolve_later(ip)
                label = _dns.get(ip) or ip
                peers[label] = peers.get(label, 0) + 1
        except Exception:
            pass
        d["peers"] = [{"host": k, "n": v} for k, v in sorted(peers.items(), key=lambda kv: -kv[1])[:6]]
        d["conns"] = sum(peers.values())
    return d


def _tree(pid: int) -> list[dict[str, Any]]:
    """The runner process and its children (claude -> node -> shells/builds)."""
    out: list[dict[str, Any]] = []
    root = _proc(pid)
    if root is None:
        return out
    try:
        kids = root.children(recursive=True)
    except Exception:
        kids = []
    for p in [root, *kids][:12]:
        q = _proc(p.pid)
        if q is not None:
            out.append(_proc_info(q, with_conns=True))
    return out


_gpu_cache: dict[str, Any] = {"at": 0.0, "value": None, "tried": False}
_GPU_TTL = 10.0


def _gpu() -> dict[str, Any] | None:
    """Best-effort GPU utilisation: nvidia-smi where present; Windows perf counters (any
    vendor, incl. AMD) otherwise; nothing on macOS (powermetrics needs sudo). Cached 10 s,
    runs inside the snapshot thread so a slow vendor tool never touches the event loop."""
    now = time.time()
    if now - _gpu_cache["at"] < _GPU_TTL or _gpu_cache.get("busy"):
        return _gpu_cache["value"]
    # The vendor probe takes ~1.5 s on Windows (Get-Counter samples for a second); run it in
    # its own thread so a /api/host call never waits on it — callers get the last value.
    _gpu_cache["busy"] = True
    threading.Thread(target=_gpu_probe, daemon=True).start()
    return _gpu_cache["value"]


def _gpu_probe() -> None:
    import subprocess, shutil, sys
    val: dict[str, Any] | None = None
    try:
        if shutil.which("nvidia-smi"):
            r = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total,name",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3)
            line = (r.stdout or "").strip().splitlines()
            if line:
                u, mu, mt, *name = [x.strip() for x in line[0].split(",")]
                val = {"util": float(u), "mem_used_mb": int(float(mu)), "mem_total_mb": int(float(mt)),
                       "name": ",".join(name).strip(), "source": "nvidia-smi"}
        elif sys.platform == "win32":
            ps = ("$c = Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' -ErrorAction Stop; "
                  "[math]::Round(($c.CounterSamples | Measure-Object -Property CookedValue -Sum).Sum, 1)")
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                               capture_output=True, text=True, timeout=6, creationflags=0x08000000)
            txt = (r.stdout or "").strip().splitlines()
            if txt:
                val = {"util": min(100.0, float(txt[-1].replace(",", "."))), "name": "GPU (3D engines)", "source": "perfcounter"}
    except Exception:
        val = None
    _gpu_cache["value"] = val
    _gpu_cache["at"] = time.time()
    _gpu_cache["busy"] = False


def snapshot(run_pids: dict[str, int] | None = None) -> dict[str, Any]:
    """Machine + daemon + per-run usage. ``run_pids`` maps task_id -> runner pid."""
    if psutil is None:
        return {"available": False}
    global _net_prev
    now = time.time()
    with _lock:
        if now - _cache.get("at", 0) < MIN_INTERVAL:
            return dict(_cache)
        try:
            vm = psutil.virtual_memory()
            sys_d: dict[str, Any] = {
                "cpu": round(psutil.cpu_percent(None), 1),
                "cpus": psutil.cpu_count() or 0,
                "mem": round(vm.percent, 1),
                "mem_used_gb": round(vm.used / 1073741824, 2),
                "mem_total_gb": round(vm.total / 1073741824, 2),
            }
            try:
                la = os.getloadavg()  # macOS / Linux; psutil emulates on Windows
                sys_d["load1"] = round(la[0], 2)
            except Exception:
                try:
                    sys_d["load1"] = round(psutil.getloadavg()[0], 2)
                except Exception:
                    pass
            try:
                sys_d["procs"] = len(psutil.pids())
            except Exception:
                pass
            # network rates (whole machine): bytes/s since the previous sample
            io = psutil.net_io_counters()
            if _net_prev and now > _net_prev[0]:
                dt = now - _net_prev[0]
                sys_d["net_up"] = max(0, int((io.bytes_sent - _net_prev[1]) / dt))
                sys_d["net_down"] = max(0, int((io.bytes_recv - _net_prev[2]) / dt))
            else:
                sys_d["net_up"] = sys_d["net_down"] = 0
            _net_prev = (now, io.bytes_sent, io.bytes_recv)
            try:
                du = psutil.disk_usage(os.getcwd())
                sys_d["disk"] = round(du.percent, 1)
                sys_d["disk_free_gb"] = round(du.free / 1073741824, 1)
            except Exception:
                pass
            try:
                b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
                if b is not None:
                    sys_d["battery"] = {"pct": round(b.percent), "plugged": bool(b.power_plugged)}
            except Exception:
                pass
            try:
                g = _gpu()
                if g:
                    sys_d["gpu"] = g
            except Exception:
                pass
            me = _proc(os.getpid())
            daemon = _proc_info(me, with_conns=True) if me else {}
            try:
                daemon["uptime_s"] = int(now - me.create_time()) if me else 0
            except Exception:
                pass
            runs: dict[str, Any] = {}
            for task_id, pid in (run_pids or {}).items():
                if not pid:
                    continue
                tree = _tree(int(pid))
                if not tree:
                    continue
                peers: dict[str, int] = {}
                for p in tree:
                    for pe in p.get("peers", []):
                        peers[pe["host"]] = peers.get(pe["host"], 0) + pe["n"]
                runs[task_id] = {
                    "cpu": round(sum(p.get("cpu", 0) for p in tree), 1),
                    "rss_mb": round(sum(p.get("rss_mb", 0) for p in tree), 1),
                    "procs": len(tree),
                    "names": sorted({p.get("name", "") for p in tree if p.get("name")})[:6],
                    "peers": [{"host": k, "n": v} for k, v in sorted(peers.items(), key=lambda kv: -kv[1])[:5]],
                    "conns": sum(peers.values()),
                }
            # services: which other local ports the kit's own processes listen on
            listening: list[int] = []
            try:
                conns = me.net_connections(kind="inet") if (me and hasattr(me, "net_connections")) else (me.connections(kind="inet") if me else [])
                for c in conns:
                    if c.status == "LISTEN" and c.laddr:
                        listening.append(int(c.laddr[1]))
            except Exception:
                pass
            daemon["listening"] = sorted(set(listening))
            _cache.clear()
            _cache.update({"available": True, "at": now, "platform": psutil.LINUX and "linux" or psutil.WINDOWS and "windows" or psutil.MACOS and "macos" or "other",
                           "system": sys_d, "daemon": daemon, "runs": runs})
        except Exception as e:  # never break the dashboard over a sampling hiccup
            _cache.update({"available": True, "at": now, "error": str(e)[:120]})
        return dict(_cache)
