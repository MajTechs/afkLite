"""v0.40 `afk brain eval`: does ranked context beat browsing on THIS project? Measured on its own history.

Corpus: every ticket that merged into the integration branch (merge commits named after an `afk/ticket-*` branch, or
whose message carries a ticket ID). For each one:
  query     the ticket's title and detail from BACKLOG.md
  as of     the first commit on its branch: only files that existed then are searchable, and co-change is mined from
            commits before the split — no peeking at the future
  labels    grade 3 = files the ticket changed (code and notes, never its own ledger / brief / kit files);
            grade 2 = files a run of that ticket read in the same folder as something it changed;
            grade 1 = other files it read  (reads come from the event log when it still has them)
Systems:    bm25 · ppr · rrf (links only) · rrf + git edges · full (+ node specificity, router, supersession filter)
Metrics:    recall@5/10/20 and nDCG@10 on grade ≥ 2, MRR of the first changed file, pack precision (share of a 2k-token
            pack spent on grade ≥ 2 files), coverage (tickets with ≥ 1 relevant file in the pack)
Protocol:   temporal split — the older 60 % picks PPR restart {0.3, 0.5, 0.7} × RRF k {20, 60}; the newer 40 % reports;
            paired bootstrap (10 000 resamples) gives the 95 % CI of each system's gain over BM25.
Verdict:    recommend `brain.pack: on` only when the full system's pack precision on the newer split is ≥ 0.45 (below
            that, retrieval made agents worse in the literature) and its recall@10 gain over BM25 has a CI above 0.

Results stay in `.agentickit/brain-eval/` (git-ignored). Nothing leaves the machine.
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from collections import defaultdict
from pathlib import Path

from . import brainindex as bi

TICKET = re.compile(r"\b([A-Z][A-Z0-9]*-T\d+(?:\.\d+)?)\b")
BRANCH = re.compile(r"afk/ticket-([a-z0-9]+-t\d+(?:\.\d+)?)", re.I)
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_PATH_RE = re.compile(r'"(?:file_path|path|notebook_path)"\s*:\s*"([^"]+)"')


def _rel(p: str, workdir: Path) -> str | None:
    s = re.sub(r"/+", "/", (p or "").replace("\\", "/"))
    m = re.search(r"/\.agentickit/worktrees/[^/]+/(.+)$", s)
    if m:
        return m.group(1)
    w = Path(workdir).as_posix().rstrip("/")
    if s.lower().startswith(w.lower() + "/"):
        return s[len(w) + 1:]
    if not re.match(r"^[A-Za-z]:/|^/", s):
        return s.removeprefix("./")
    return None


def tickets(workdir: Path, limit: int = 400) -> list[dict]:
    """Merged tickets, oldest first: {ticket, merge, start, end, changed}."""
    w = Path(workdir)
    raw = bi._git(w, "log", "--first-parent", "--merges", f"-n{limit}", "--format=%H%x02%P%x02%ct%x02%s", timeout=120)
    out = []
    for ln in raw.splitlines():
        try:
            h, parents, ct, subj = ln.split("\x02", 3)
        except ValueError:
            continue
        ps = parents.split()
        if len(ps) < 2:
            continue
        m = BRANCH.search(subj)
        tid = m.group(1).upper() if m else (TICKET.search(subj).group(1) if TICKET.search(subj) else "")
        if not tid:
            continue
        times = [int(x) for x in bi._git(w, "log", "--format=%ct", f"{ps[0]}..{ps[1]}").split() if x.strip().isdigit()]
        start = min(times) if times else int(ct)
        names = [n for n in bi._git(w, "diff", "--name-only", ps[0], h).splitlines() if n.strip()]
        out.append({"ticket": tid, "merge": h, "start": start, "end": int(ct), "changed": names})
    out.sort(key=lambda r: r["start"])
    seen, uniq = set(), []
    for r in reversed(out):   # a ticket merged twice: keep the last landing
        if r["ticket"] not in seen:
            seen.add(r["ticket"]); uniq.append(r)
    return list(reversed(uniq))


def first_seen(workdir: Path) -> dict[str, int]:
    """When each path was first added (commit time) — what the agent could have known at a ticket's start."""
    raw = bi._git(Path(workdir), "log", "--diff-filter=A", "--name-only", "--format=@%ct", "--reverse", timeout=180)
    out, t = {}, 0
    for ln in raw.splitlines():
        if ln.startswith("@"):
            t = int(ln[1:]) if ln[1:].isdigit() else t
        elif ln.strip() and ln not in out:
            out[ln.strip()] = t
    return out


def reads_by_ticket(workdir: Path) -> dict[str, set]:
    """Files each ticket's runs Read (from the event log while it still has them)."""
    out = defaultdict(set)
    try:
        from .events import EventLog
        db = Path(workdir) / ".agentickit" / "events.db"
        if not db.exists():
            return out
        log = EventLog(db)
        titles = {}
        for e in log.list_events_of_type(["agent.tool_called"], limit=200000):
            d = e.data or {}
            if d.get("tool") != "Read":
                continue
            if e.task_id not in titles:
                t = log.get_task(e.task_id) if hasattr(log, "get_task") else None
                titles[e.task_id] = (TICKET.search(getattr(t, "title", "") or "") or [None, ""])[1] if t else ""
            tid = titles[e.task_id]
            raw = d.get("input_full") or d.get("input") or ""
            raw = raw if isinstance(raw, str) else json.dumps(raw)
            m = _PATH_RE.search(raw)
            r = _rel(m.group(1), workdir) if m else None
            if tid and r:
                out[tid].add(r)
    except Exception:
        pass
    try:   # v0.40.2: reads kept in the outcome record after the event log pruned them
        from .outcomes import reads as _oreads
        for tk, rs in _oreads(workdir).items():
            out[tk] |= rs
    except Exception:
        pass
    return out


def query_text(workdir: Path, tid: str) -> str:
    try:
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(tid)
        if t:
            return f"{t.id}: {t.title}\n{t.detail or ''}"
    except Exception:
        pass
    return tid


def labels(t: dict, reads: set) -> dict[str, int]:
    kit = bi.KIT_PATHS + (".agentickit", "BACKLOG.md")
    g = {}
    for f in t["changed"]:
        if f.startswith(kit) or t["ticket"] in f:
            continue
        g[f] = 3
    dirs = {f.rsplit("/", 1)[0] for f in g}
    for f in reads:
        if f in g or f.startswith(kit) or t["ticket"] in f:
            continue
        g[f] = 2 if f.rsplit("/", 1)[0] in dirs else 1
    return g


def _unit_tokens(f: dict, u: dict) -> int:
    return 15 if f.get("kind") == "code" else max(20, int(u["len"] * 1.3))


def metrics(ranked: list[dict], g: bi.Graph, lab: dict, budget: int = 2000) -> dict:
    files, seen = [], set()
    code_only = all(g.files.get(f, {}).get("kind") == "code" for f in lab)   # changed-file labels: rank the code map, not notes
    for it in ranked:
        if it["rel"] not in seen and (not code_only or g.files[it["rel"]].get("kind") == "code"):
            seen.add(it["rel"]); files.append(it["rel"])
    rel2 = {f for f, v in lab.items() if v >= 2}
    def rec(k):
        return len(rel2 & set(files[:k])) / len(rel2) if rel2 else None
    dcg = sum((2 ** lab.get(f, 0) - 1) / math.log2(i + 2) for i, f in enumerate(files[:10]))
    ideal = sorted(lab.values(), reverse=True)[:10]
    idcg = sum((2 ** v - 1) / math.log2(i + 2) for i, v in enumerate(ideal)) or 1.0
    mrr = 0.0
    for i, f in enumerate(files[:50]):
        if lab.get(f) == 3:
            mrr = 1.0 / (i + 1); break
    used, good, code_in, code_good = 0, 0, 0, 0
    for it in ranked:
        f = g.files[it["rel"]]
        tk = _unit_tokens(f, f["units"][it["unit"]])
        if used + tk > budget:
            if used:
                break
            tk = budget
        used += tk
        if lab.get(it["rel"], 0) >= 2:
            good += tk
        if f.get("kind") == "code":
            code_in += 1
            code_good += 1 if lab.get(it["rel"], 0) >= 2 else 0
    return {"r5": rec(5), "r10": rec(10), "r20": rec(20), "ndcg10": dcg / idcg, "mrr": mrr,
            "precision": good / used if used else 0.0, "code_precision": code_good / code_in if code_in else None,
            "tokens": used, "covered": 1.0 if good else 0.0}


MIN_DISTINCT = 8

SYSTEMS = {
    "bm25": ({"mode": "bm25", "router": False, "specificity": False, "churn": False}, {"link", "mention", "import", "cochange", "test"}),
    "ppr": ({"mode": "ppr", "router": False}, {"link", "mention", "import", "cochange", "test"}),
    "rrf_links": ({"mode": "rrf", "router": False, "specificity": False, "churn": False}, {"link", "mention", "import"}),
    "rrf_edges": ({"mode": "rrf", "router": False, "specificity": False, "churn": False}, {"link", "mention", "import", "cochange", "test"}),
    "full": ({"mode": "rrf"}, {"link", "mention", "import", "cochange", "test"}),
}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _boot(diffs: list[float], n: int = 10000, seed: int = 7) -> tuple[float, float, float]:
    d = [x for x in diffs if x is not None]
    if not d:
        return (0.0, 0.0, 0.0)
    rnd = random.Random(seed)
    m = len(d)
    means = sorted(sum(d[rnd.randrange(m)] for _ in range(m)) / m for _ in range(n))
    return (sum(d) / m, means[int(0.025 * n)], means[int(0.975 * n) - 1])


def run(workdir: Path, limit: int = 400, quick: bool = False, min_distinct: int = MIN_DISTINCT) -> dict:
    w = Path(workdir)
    t0 = time.time()
    ts = tickets(w, limit)
    if len(ts) < 6:
        return {"ok": False, "error": f"only {len(ts)} merged tickets with a branch name or ticket ID — the harness needs at least 6"}
    reads = reads_by_ticket(w)
    born = first_seen(w)
    idx = bi.build(w)
    cfg = bi.settings(w)["cochange"]
    # co-change for the eval is mined only from commits before each half starts (no future coupling)
    def git_before(ts_cut):
        raw = dict(idx)
        g = _git_edges_before(w, cfg, ts_cut)
        raw = {**idx, "git": g}
        return raw
    rows = []
    dropped = kept = 0
    for k, t in enumerate(ts):
        lab0 = labels(t, reads.get(t["ticket"], set()))
        lab = {f: v for f, v in lab0.items() if f in idx["files"]}   # only what retrieval could ever return
        dropped += len(lab0) - len(lab); kept += len(lab)
        if not any(v >= 2 for v in lab.values()):
            continue
        known = {f for f, at in born.items() if at <= t["start"]} | {f for f in idx["files"] if f not in born and t["ticket"] not in f}
        rows.append((k, t, lab, known))
    if len(rows) < 6:
        return {"ok": False, "error": f"only {len(rows)} tickets have files to score against"}
    def evaluate(subset, opts_over=None, systems=SYSTEMS, base_idx=None):
        res = defaultdict(list)
        for k, t, lab, known in subset:
            g_cache = {}
            for name, (opts, edges) in systems.items():
                key = frozenset(edges)
                if key not in g_cache:
                    g_cache[key] = bi.Graph(base_idx, w, exclude_after=known, edges=set(edges))
                g = g_cache[key]
                o = dict(opts); o.update(opts_over or {})
                if name != "full":
                    o.pop("ppr_w", None)   # the comparison systems keep their own fusion
                ranked = bi.rank(g, query_text(w, t["ticket"]), o)
                res[name].append(metrics(ranked, g, lab))
        return res
    seen_sets, uniq = set(), []
    for r in rows:   # batch tickets that change the same files would count one answer many times
        key = frozenset(f for f, v in r[2].items() if v >= 2)
        if key not in seen_sets:
            seen_sets.add(key); uniq.append(r)
    n_raw = len(rows)
    cut = int(len(uniq) * 0.6)
    older, newer = uniq[:cut], uniq[cut:]
    if len(newer) < min_distinct:
        return {"ok": False, "error": f"only {len(uniq)} of {n_raw} tickets change a distinct set of files — the rest repeat earlier ones, "
                                      f"so the harness can't tell systems apart (it needs {min_distinct} distinct ones in the newer 40 %)"}
    idx_old = git_before(ts[0]["start"] + 1)
    idx_new = git_before(newer[0][1]["start"])
    if quick:
        older, newer = older[-15:], newer[:20]
    # sweep on the older split (full system only)
    sweep = []
    for pw in (0.0, 0.3, 1.0):
        for rs in ((0.5,) if pw == 0 else (0.3, 0.5, 0.7)):
            for k in (20, 60):
                r = evaluate(older, {"restart": rs, "k": k, "ppr_w": pw}, {"full": SYSTEMS["full"]}, idx_old)["full"]
                sweep.append({"ppr_w": pw, "restart": rs, "k": k, "r10": _mean([x["r10"] for x in r]),
                              "precision": _mean([x["precision"] for x in r])})
    best = max(sweep, key=lambda s: (s["r10"] or 0, s["precision"] or 0))
    res = evaluate(newer, {"restart": best["restart"], "k": best["k"], "ppr_w": best["ppr_w"]}, SYSTEMS, idx_new)
    summary = {}
    for name, ms in res.items():
        summary[name] = {m: _mean([x[m] for x in ms]) for m in ("r5", "r10", "r20", "ndcg10", "mrr", "precision", "code_precision", "tokens", "covered")}
        if name != "bm25":
            summary[name]["gain_r10"] = _boot([(a["r10"] - b["r10"]) if a["r10"] is not None and b["r10"] is not None else None
                                               for a, b in zip(ms, res["bm25"])])
            summary[name]["gain_precision"] = _boot([a["precision"] - b["precision"] for a, b in zip(ms, res["bm25"])])
    full = summary["full"]
    # with reads from the event log the labels cover notes too; without them only changed files are labelled, so the
    # honest precision is the code map's (notes in the pack can't be scored) — browsing bias, see the report
    nreads = sum(1 for k, t, lab, known in newer if reads.get(t["ticket"]))
    prec_key = "precision" if nreads >= max(10, len(newer) // 3) else "code_precision"
    rec_on = (full[prec_key] or 0) >= 0.45 and full["gain_r10"][1] > 0
    out = {"ok": True, "tickets": len(rows), "older": len(older), "newer": len(newer), "sweep": sweep, "chosen": best,
           "summary": summary, "recommend_pack": "on" if rec_on else "off", "precision_used": prec_key, "seconds": round(time.time() - t0, 1),
           "labels_kept": kept, "labels_dropped": dropped,
           "raw": n_raw, "tickets_with_reads": sum(1 for _ in reads),
           "note": "files edited later still show their current text (no per-ticket checkout); co-change is mined only from earlier commits; "
                   "files the index doesn't cover (data files, images, …) are not scored"}
    _save(w, out)
    return out


def _git_edges_before(w: Path, cc: dict, before_ts: int) -> dict:
    """bi._git_edges limited to commits before a time (the eval's no-future rule)."""
    orig = bi._git
    def gated(workdir, *args, timeout=60):
        if args and args[0] == "log":
            args = (args[0], f"--before={before_ts}") + tuple(args[1:])
        return orig(workdir, *args, timeout=timeout)
    bi._git = gated
    try:
        return bi._git_edges(w, cc, "eval")
    finally:
        bi._git = orig


def _save(w: Path, out: dict) -> Path:
    d = w / ".agentickit" / "brain-eval"
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (d / f"eval-{stamp}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (d / f"eval-{stamp}.md").write_text(report_md(out), encoding="utf-8")
    (d / "latest.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return d


def report_md(out: dict) -> str:
    if not out.get("ok"):
        return f"# Brain eval\n\n{out.get('error')}\n"
    f = lambda x: "—" if x is None else (f"{x:.3f}" if isinstance(x, float) else str(x))
    ci = lambda t: f"{t[0]:+.3f} [{t[1]:+.3f}, {t[2]:+.3f}]"
    L = [f"# Brain eval — {time.strftime('%Y-%m-%d %H:%M')}", "",
         f"{out['tickets']} tickets with labels · tuned on the older {out['older']}, reported on the newer {out['newer']} · "
         f"tuned: graph weight {out['chosen'].get('ppr_w', 1.0)}, PPR restart {out['chosen']['restart']}, RRF k {out['chosen']['k']} · {out['seconds']} s", "",
         f"Labels: {out.get('labels_kept', 0)} scored, {out.get('labels_dropped', 0)} changed files outside the index; "
         f"tool-call reads available for {out.get('tickets_with_reads', 0)} tickets (the rest are scored on changed files only); "
         f"tickets that change the same files as an earlier one are counted once ({out.get('raw', out['tickets'])} → {out['older'] + out['newer']}).", "",
         "| system | recall@5 | recall@10 | recall@20 | nDCG@10 | MRR | pack precision | code-map precision | coverage | recall@10 vs BM25 (95% CI) |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in out["summary"].items():
        L.append(f"| {name} | {f(s['r5'])} | {f(s['r10'])} | {f(s['r20'])} | {f(s['ndcg10'])} | {f(s['mrr'])} | {f(s['precision'])} | {f(s.get('code_precision'))} | {f(s['covered'])} | "
                 + (ci(s["gain_r10"]) if "gain_r10" in s else "baseline") + " |")
    L += ["", f"**Recommendation: `brain.pack: {out['recommend_pack']}`** — on only when the full system's "
          f"{'pack' if out.get('precision_used') == 'precision' else 'code-map'} precision is ≥ 0.45 "
          "and its recall@10 gain over BM25 is above 0 across the whole 95 % interval."
          + ("" if out.get("precision_used") == "precision" else " (Few tickets still have their tool-call reads in the event log, "
             "so notes in the pack can't be scored; the code map's precision is used instead.)")
          + (f" The graph walk didn't help here: set `brain.ppr_weight: 0` (BM25 only) for `afk brain pack` and the brain tools."
             if out["chosen"].get("ppr_w", 1.0) == 0 else f" Graph weight that tuned best: `brain.ppr_weight: {out['chosen'].get('ppr_w', 1.0)}`."), "", f"_Caveat: {out['note']}._", ""]
    return "\n".join(L)
