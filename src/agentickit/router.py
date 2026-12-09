"""v0.21 router — which tier / effort a ticket runs at, and why.

Three parts, all rule-based (no model call, deterministic, explainable on the fleet card):

  suggest(workdir, ticket)   a tier suggestion from the ticket text + its history. SHADOW MODE by
                             default: the suggestion is shown next to the hand-set tier and logged,
                             nothing changes. `router.mode: auto` applies it ONLY to tickets with no
                             `tier:` line. A manual `tier:` always wins. A ticket with a 👎 verdict
                             is never suggested below its current tier.
  escalation(workdir, ticket) the ladder: a ticket that handed off twice, or whose last run failed a
                             check / the done gate, comes back stronger — level 1 = +1 effort for
                             every role, level 2 = +1 tier and +1 effort, level 3 = full tier, xhigh.
                             Applied in every mode when `router.escalation` is on (the signals are
                             the kit's own hard facts, not a guess). Never lowers anything.
  decide(workdir, ticket, mode) the run-time answer the runner uses: {tier, effort_shift, source,
                             manual, suggested, reasons, escalation}. `source` is one of
                             manual | default | auto | escalated (what the card shows).

Every decision is appended to `.agentickit/router.jsonl` so #76 (eval harness) can score suggestion
vs. outcome (catch rate, cost, handoffs) once there are enough cases.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .model_routing import TIERS, EFFORTS, ticket_tier, tier_up

LOG = ".agentickit/router.jsonl"

# Words that mark a slice as risky / wide → full tier. Matched on title + detail, case-insensitive.
HEAVY = ("refactor", "migrat", "schema", "auth", "security", "payment", "billing", "concurren", "race",
         "transaction", "encrypt", "permission", "rbac", "rewrite", "redesign", "architecture", "cross-module",
         "breaking", "data model", "db ", "database", "index", "cache invalidation", "websocket", "sse", "queue",
         "retry", "idempot", "rate limit", "oauth", "token", "session", "upgrade", "dependency bump", "framework")
# v0.80.57 words that always mean the full tier (heavy models, security review on the heavy model)
CRITICAL = ("auth", "authentication", "authorization", "security", "payment", "billing", "encrypt", "permission", "rbac",
            "oauth", "migrat", "credential", "password")
# Words that mark a slice as narrow → light tier (only when nothing heavy is present).
LIGHT = ("typo", "copy change", "wording", "rename", "label", "tooltip", "docs", "readme", "comment", "lint",
         "format", "css tweak", "colour", "color", "padding", "margin", "icon", "log line", "logging", "config value",
         "env var", "feature flag", "default value", "unit test only", "test only", "spelling")


def _state_path(workdir: Path) -> Path:
    return Path(workdir) / LOG


def _ticket_text(t) -> str:
    return f"{getattr(t, 'title', '')}\n{getattr(t, 'detail', '')}".lower()


def _manual_tier(t) -> str | None:
    m = re.search(r"^\s*tier\s*:\s*(\w+)", getattr(t, "detail", "") or "", re.I | re.M)
    if m and m.group(1).lower() in TIERS:
        return m.group(1).lower()
    return None


def stuck_handoffs(runs: list) -> int:
    """v0.80.54 handoffs that moved nothing: no new commit since the run before (or none at all). A planned handoff —
    "continue with steps 4–6" after commits — is the slice plan working, not trouble, and never escalates. Pauses (a usage
    limit, a rejected model) aren't handoffs at all."""
    n, last = 0, ""
    for r in runs or []:
        c = str(r.get("commit") or "")
        if r.get("outcome") in ("handoff", "blocked") and not str(r.get("reason") or "").startswith("paused on"):
            if not c or c == last:
                n += 1
        if c:
            last = c
    return n


def _history(workdir: Path, ticket_id: str) -> dict:
    """What the kit already knows: slice state (handoffs, runs, gate blocks) + verdicts."""
    out = {"handoffs": 0, "stuck_handoffs": 0, "runs": 0, "last_outcome": "", "last_gate_blocks": 0, "last_checks_ok": None,
           "thumbs_down": False, "thumbs_up": False, "last_cost": None}
    try:
        from .slices import SliceState
        from .config_file import slices_settings
        st = SliceState(workdir, ticket_id, slices_settings(workdir)["state_dir"])
        out["handoffs"] = st.handoffs
        runs = st.data.get("runs") or []
        out["runs"] = len(runs)
        out["stuck_handoffs"] = stuck_handoffs(runs)
        if runs:
            last = runs[-1]
            out["last_outcome"] = last.get("outcome") or ""
            out["last_gate_blocks"] = int(last.get("gate_blocks") or 0)
    except Exception:
        pass
    try:
        from . import scores as S
        for rec in S.list_scores(workdir, limit=2000):
            if (rec.get("ticket") or "") == ticket_id:
                if rec.get("score", 0) < 0:
                    out["thumbs_down"] = True
                elif rec.get("score", 0) > 0:
                    out["thumbs_up"] = True
                auto = rec.get("auto") or {}
                if auto.get("checks_ok") is not None:
                    out["last_checks_ok"] = auto["checks_ok"]
                if auto.get("cost_usd") is not None:
                    out["last_cost"] = auto["cost_usd"]
    except Exception:
        pass
    return out


def _sibling_stats(workdir: Path, t) -> dict:
    """Median cost / handoffs of the epic's finished slices (a cheap prior for a new slice)."""
    out = {"n": 0, "median_cost": None, "handoff_rate": None}
    parent = getattr(t, "parent", "") or ""
    if not parent:
        return out
    try:
        from .slices import SliceState
        from .config_file import slices_settings
        from .backlog import load_backlog
        bl = load_backlog(Path(workdir) / "BACKLOG.md")
        sd = slices_settings(workdir)["state_dir"]
        hs = []
        for s in bl.tickets:
            if s.parent == parent and s.id != t.id:
                st = SliceState(workdir, s.id, sd)
                if st.data.get("runs"):
                    hs.append(st.handoffs)
        if hs:
            out["n"] = len(hs); out["handoff_rate"] = round(sum(1 for h in hs if h > 0) / len(hs), 2)
    except Exception:
        pass
    return out


_WHOLE = ("sse", "race", "db", "index", "docs", "lint")


def _has_word(text: str, w: str) -> bool:
    """v0.80.10: the word starts at a word boundary ("auth" → authentication, not "author"-free guessing inside
    other words); short ones must be the whole word. Before, "sse" matched "assets" and "passes", so every ticket of a
    game project was "risky"."""
    k = w.strip()
    tail = r"(?:s|es)?\b" if k in _WHOLE else ""
    return re.search(r"(?<![a-z0-9])" + re.escape(k) + tail, text or "", re.I) is not None


def suggest(workdir: Path, t) -> dict:
    """Rule-based tier suggestion for a backlog ticket. Returns {tier, reasons[], confidence,
    manual, floor} — `floor` is the lowest tier the rules may ever suggest for this ticket."""
    text = _ticket_text(t)
    reasons: list[str] = []
    score = 0            # > 0 → heavier, < 0 → lighter
    heavy_hits = sorted({w.strip() for w in HEAVY if _has_word(text, w)})
    light_hits = sorted({w.strip() for w in LIGHT if _has_word(text, w)})
    if heavy_hits:
        score += 2; reasons.append("risky words: " + ", ".join(heavy_hits[:4]))
    kind = (getattr(t, "kind", "") or "").lower()
    if kind in ("bug", "hotfix"):
        score += 1; reasons.append(f"kind: {kind}")
    if kind in ("chore", "docs"):
        score -= 1; reasons.append(f"kind: {kind}")
    ac = [ln for ln in (getattr(t, "detail", "") or "").splitlines() if ln.strip().startswith(("-", "*", "•"))]
    if len(ac) >= 6:
        score += 1; reasons.append(f"{len(ac)} acceptance lines")
    elif len(ac) <= 1 and len(text) < 160:
        score -= 1; reasons.append("short ticket")
    deps = getattr(t, "deps", None) or []
    if isinstance(deps, str):
        deps = [x.strip() for x in deps.split(",")]
    deps = [d for d in deps if d and d != "-"]
    if len(deps) >= 2:
        score += 1; reasons.append(f"{len(deps)} deps")
    if getattr(t, "final", False):
        score += 1; reasons.append("final slice of the epic")
    if light_hits and not heavy_hits:
        score -= 2; reasons.append("narrow words: " + ", ".join(light_hits[:4]))
    if (getattr(t, "pri", "") or "").upper() == "P0":
        score += 1; reasons.append("P0")
    h = _history(workdir, t.id)
    if h.get("stuck_handoffs", 0) >= 1:   # v0.80.54 only handoffs that made no progress (a planned one is the plan working)
        score += 1; reasons.append(f"{h['stuck_handoffs']} handoff(s) without progress")
    if h["last_gate_blocks"] or h["last_checks_ok"] is False:
        score += 1; reasons.append("last run failed a check")
    sib = _sibling_stats(workdir, t)
    if sib["n"] >= 2 and (sib["handoff_rate"] or 0) >= 0.5:
        score += 1; reasons.append(f"siblings hand off often ({int(sib['handoff_rate'] * 100)}%)")
    tier = "full" if score >= 2 else "light" if score <= -2 else "standard"
    crit = sorted({w for w in CRITICAL if _has_word(text, w) and not (w == "auth" and not re.search(r"(?<![a-z0-9])auth(?!or)", text, re.I))})
    if crit and tier != "full":   # v0.80.57 with standard as the default, a short ticket about auth / payments still goes full
        tier = "full"; reasons.append("security-sensitive: " + ", ".join(crit[:4]))
    manual = _manual_tier(t)
    current = manual or ticket_tier(getattr(t, "detail", "") or "")
    floor = None
    if h["thumbs_down"]:
        # a 👎 ticket is never suggested below where it already is
        floor = current
        if TIERS.index(tier) > TIERS.index(current):
            tier = current; reasons.append("👎 verdict: never below current tier")
    confidence = min(1.0, 0.4 + 0.15 * abs(score))
    return {"tier": tier, "score": score, "reasons": reasons, "confidence": round(confidence, 2),
            "manual": manual, "current": current, "floor": floor, "history": h}


_UI_MODULES = {"web", "ui", "frontend", "client", "app", "site", "dashboard", "mobile"}
_UI_WORDS = re.compile(r"\b(page|browser|ui|screen|frontend|component|widget|form|button|layout|css|html|dom)\b", re.I)


def ui_floor(workdir: Path, t) -> str:
    """v0.29.5: a UI ticket with many acceptance items runs on the full tier ('' = no floor). On the benchmark the
    full tier caught a keyboard-focus bug that the standard tier (before and after the v0.28 changes) missed.
    `router.ui_full_min_items` (default 5; 0 = off)."""
    try:
        from .config_file import load_config
        n = int(((load_config(workdir).get("router") or {}).get("ui_full_min_items", 5)) or 0)
    except Exception:
        n = 5
    if n <= 0:
        return ""
    detail = getattr(t, "detail", "") or ""
    ac = [ln for ln in detail.splitlines() if ln.strip().startswith(("-", "*", "•"))]
    module = (getattr(t, "module", "") or "").lower()
    kind = (getattr(t, "kind", "") or "").lower()
    ui = module in _UI_MODULES or kind in ("ui", "frontend") or bool(_UI_WORDS.search(f"{getattr(t, 'title', '')} {detail}"))
    return f"UI ticket with {len(ac)} acceptance items (router.ui_full_min_items {n})" if ui and len(ac) >= n else ""


def escalation(workdir: Path, ticket_id: str, history: dict | None = None) -> dict:
    """The ladder level for a ticket's NEXT run, from hard signals only."""
    h = history or _history(workdir, ticket_id)
    triggers = 0; why: list[str] = []
    stuck = int(h.get("stuck_handoffs", h.get("handoffs", 0)) or 0)   # v0.80.54 handoffs with no new commit only
    if stuck >= 2:
        triggers += stuck - 1; why.append(f"{stuck} handoffs without progress")
    if h["last_gate_blocks"] or h["last_checks_ok"] is False or (h["last_outcome"] == "blocked" and stuck > 0):
        triggers += 1; why.append("last run failed a check / gate")
    level = min(triggers, 3)
    return {"level": level, "why": why, "tier_steps": 0 if level < 2 else (1 if level == 2 else 2),
            "effort_shift": 0 if level == 0 else (1 if level < 3 else 2), "force_full": level >= 3}


def decide(workdir: Path, ticket_id: str | None, mode: str = "auto", escalate: bool = True, record: bool = True) -> dict:
    """Runtime decision for a run of `ticket_id` (None → defaults, source 'default')."""
    base = {"tier": "full", "effort_shift": 0, "source": "default", "manual": None, "suggested": None,
            "reasons": [], "escalation": None, "mode": mode}
    if not ticket_id:
        return base
    try:
        from .backlog import load_backlog
        t = load_backlog(Path(workdir) / "BACKLOG.md").get(ticket_id)
    except Exception:
        t = None
    if t is None:
        return base
    sg = suggest(workdir, t)
    manual = sg["manual"]
    from .model_routing import DEFAULT_TIER
    tier = manual or DEFAULT_TIER; source = "manual" if manual else "default"   # v0.80.57 standard, not full
    if mode == "auto" and not manual:
        tier = sg["tier"]; source = "auto"
    uf = ui_floor(workdir, t)
    if uf and tier != "full":
        tier = "full"; source = "ui-floor"; sg["reasons"] = sg["reasons"] + [uf]
    esc = escalation(workdir, ticket_id, sg["history"]) if escalate else {"level": 0, "why": [], "tier_steps": 0, "effort_shift": 0, "force_full": False}
    shift = 0
    if esc["level"]:
        if esc["force_full"]:
            tier = "full"
        elif esc["tier_steps"]:
            tier = tier_up(tier, esc["tier_steps"])
        shift = esc["effort_shift"]
        source = "escalated"
    me = re.search(r"^\s*effort\s*:\s*([+-]?\d)\b", getattr(t, "detail", "") or "", re.I | re.M)   # v0.34 per-ticket effort
    if me:
        shift = max(-1, min(2, shift + int(me.group(1))))
    out = {"tier": tier, "effort_shift": shift, "source": source, "manual": manual, "suggested": sg["tier"],
           "suggest_reasons": sg["reasons"], "confidence": sg["confidence"], "escalation": esc, "mode": mode,
           "ticket": ticket_id}
    if not record:
        return out
    try:
        p = _state_path(workdir); p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": time.time(), **{k: v for k, v in out.items() if k != "escalation"},
                                 "esc_level": esc["level"], "esc_why": esc["why"]}, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return out


def backlog_view(workdir: Path, mode: str = "shadow", statuses=("todo", "handoff", "blocked", "in_progress")) -> list[dict]:
    """Suggestions for every open ticket — what the dashboard's queue shows in shadow mode."""
    out = []
    try:
        from .backlog import load_backlog
        bl = load_backlog(Path(workdir) / "BACKLOG.md")
    except Exception:
        return out
    for t in bl.tickets:
        if t.status not in statuses or getattr(t, "derived", False) or (t.slices and not t.parent):
            continue
        sg = suggest(workdir, t)
        esc = escalation(workdir, t.id, sg["history"])
        out.append({"ticket": t.id, "status": t.status, "title": t.title[:80], "manual": sg["manual"], "current": sg["current"],
                    "suggested": sg["tier"], "agree": (sg["manual"] or "full") == sg["tier"], "reasons": sg["reasons"],
                    "confidence": sg["confidence"], "esc_level": esc["level"], "esc_why": esc["why"],
                    "handoffs": sg["history"]["handoffs"], "thumbs_down": sg["history"]["thumbs_down"]})
    order = {"handoff": 0, "blocked": 1, "todo": 2, "in_progress": 3}
    out.sort(key=lambda r: (-r["esc_level"], r["agree"], order.get(r["status"], 9), r["ticket"]))
    return out


def agreement(workdir: Path, limit: int = 500) -> dict:
    """How often the suggestion matched the hand-set tier (shadow-mode scorecard)."""
    p = _state_path(workdir)
    rows = []
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                rows.append(json.loads(ln))
            except Exception:
                pass
    with_manual = [r for r in rows if r.get("manual")]
    agree = sum(1 for r in with_manual if r.get("manual") == r.get("suggested"))
    heavier = sum(1 for r in with_manual if TIERS.index(r["suggested"]) < TIERS.index(r["manual"]))
    return {"decisions": len(rows), "with_manual": len(with_manual), "agree": agree,
            "agree_pct": round(100 * agree / len(with_manual)) if with_manual else None,
            "suggested_heavier": heavier, "suggested_lighter": len(with_manual) - agree - heavier,
            "escalated": sum(1 for r in rows if r.get("esc_level"))}
