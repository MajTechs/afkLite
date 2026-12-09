"""uicheck — measure the dashboard pages in a headless browser and report design inconsistencies.

    python3 tools/uicheck.py http://127.0.0.1:7811 [--json out.json] [--widths 1280,1440,1920]

Checks (each finding has a rule id; allow-list deliberate exceptions in tools/uicheck_allow.txt as
`rule selector-substring`):
  bar-style    every progress bar (a track with a %-width fill) has the same height, radius and track colour
  card-accent  every card's top accent line has the same width, height and position
  card-pad     every card has the same padding
  tile-pad     every tile inside a card has the same top/side padding and radius
  font-scale   every visible text uses a size from the type scale
  runover      one-line text wider than its box, painted over its neighbour
  clip         text cut off without an ellipsis (content wider than its box, overflow hidden)
  overlap      two visible text boxes in the same card overlap
  spill        an element sticks out of its card
  button       every button has the kit's 8 px corner and a visible border (or is filled), 22–32 px tall
  cut          a card or tile hides overflow without a scroller, and its content is taller than it
Exit 1 when there are findings that are not allow-listed. Dev tool: needs playwright (not a runtime dependency).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SCALE = [11, 12, 13, 14, 16, 20, 24, 32]

MEASURE = r"""
(scale) => {
  const F = [];
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity !== 0 && !e.closest('[hidden],.hidden,[aria-hidden=true] svg'); };
  const path = (e) => { const p = []; for (let x = e; x && x !== document.body && p.length < 4; x = x.parentElement) p.unshift(x.id ? '#' + x.id : x.tagName.toLowerCase() + [...x.classList].slice(0, 2).map(c => '.' + c).join('')); return p.join(' > '); };
  const px = (v) => Math.round(parseFloat(v) * 10) / 10;
  // cards
  const cards = [...document.querySelectorAll('[data-card]')].filter(vis);
  // card-pad + card-accent
  const pads = {}, acc = {};
  for (const c of cards) { const s = getComputedStyle(c); const k = [s.paddingTop, s.paddingRight, s.paddingBottom, s.paddingLeft].map(px).join('/');
    (pads[k] = pads[k] || []).push(path(c));
    const b = getComputedStyle(c, '::before'); const on = b.content !== 'none' && b.display !== 'none' && parseFloat(b.height) > 0;
    const ka = on ? [px(b.width), px(b.height), px(b.left), px(b.top)].join('/') : 'none'; (acc[ka] = acc[ka] || []).push(path(c)); }
  const odd = (m, rule, what) => { const ks = Object.keys(m); if (ks.length < 2) return; const main = ks.sort((a, b) => m[b].length - m[a].length)[0];
    for (const k of ks) if (k !== main) for (const p of m[k]) F.push({ rule, where: p, got: k, want: main, what }); };
  odd(pads, 'card-pad', 'card padding t/r/b/l'); odd(acc, 'card-accent', 'top accent line w/h/left/top');
  const tp = {}; for (const t of [...document.querySelectorAll('[data-tile]')].filter(vis)) { const s = getComputedStyle(t);
    const k = [s.paddingTop, s.paddingRight, s.paddingLeft].map(px).join('/') + ' r' + px(s.borderTopLeftRadius); (tp[k] = tp[k] || []).push(path(t)); }
  odd(tp, 'tile-pad', 'inner tile padding t/r/l + radius');
  // bars: a fill whose inline width is a percentage, inside a track
  const bars = {};
  for (const f of document.querySelectorAll('[style*="width"]')) { if (!/width:\s*[\d.]+%/.test(f.getAttribute('style') || '') || !vis(f)) continue;
    const t = f.parentElement; if (!t) continue; const r = t.getBoundingClientRect(); if (r.height > 14 || r.height < 1 || r.width < 3 * r.height) continue;
    const s = getComputedStyle(t); const k = [px(r.height), px(s.borderTopLeftRadius), s.backgroundColor].join(' · ');
    (bars[k] = bars[k] || []).push(path(t)); }
  // bars have one canonical style (the plan card's): 8 px, radius 4, track rgba(255,255,255,.07)
  const CANON = '8 · 4 · rgba(255, 255, 255, 0.07)';
  for (const k of Object.keys(bars)) if (k !== CANON) for (const p of bars[k]) F.push({ rule: 'bar-style', where: p, got: k, want: CANON, what: 'bar track height · radius · colour' });
  // cut: a card or tile that hides overflow without scrolling, and its content is taller than it
  for (const b of [...document.querySelectorAll('[data-card],[data-tile]')].filter(vis)) { const bs = getComputedStyle(b);
    if ((bs.overflowY === 'hidden' || bs.overflow === 'hidden') && b.scrollHeight > b.clientHeight + 2) {
      let inner = false; for (const d of b.querySelectorAll('*')) { const ds = getComputedStyle(d); if ((ds.overflowY === 'auto' || ds.overflowY === 'scroll') && d.scrollHeight > d.clientHeight) { inner = true; break; } }
      if (!inner) F.push({ rule: 'cut', where: path(b), got: b.scrollHeight + '>' + b.clientHeight, want: 'content fits or scrolls inside', what: '' }); } }
  // buttons: one shape — a pill with a border you can see (or a filled primary), 22–32 px tall
  const SKIP = '.kc2, .hbtn, .sreset, #stabs button, #view-switch button, .dk, .dtab, [data-ui-skip], [data-ui-skip] *';   // cards, info icons, tab strips, multi-line answer suggestions
  const eff = (c) => { const cs = c.match(/color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)(?: \/ ([\d.]+))?\)/);   // color-mix() computes to color(srgb …)
    if (cs) { const a = cs[4] !== undefined ? +cs[4] : 1; return Math.max(...[cs[1], cs[2], cs[3]].map(x => a * x * 255 + (1 - a) * 8)); }
    const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return 0; const v = m[1].split(',').map(Number); const a = v.length > 3 ? v[3] : 1; return Math.max(...v.slice(0, 3).map(x => a * x + (1 - a) * 8)); };
  for (const e of document.querySelectorAll('button, a.sm, a.btn, .btn, .tb-btn')) { if (!vis(e) || e.matches(SKIP)) continue; const r = e.getBoundingClientRect(); if (r.height > 40) continue;
    const s = getComputedStyle(e); const rad = parseFloat(s.borderTopLeftRadius), bw = parseFloat(s.borderTopWidth);
    const filled = eff(s.backgroundColor) > 120, seen = bw >= 1 && eff(s.borderTopColor) >= 70;
    // v0.65 the kit (kit.css): every control is 8 px rounded; a round icon button or a pill chip is fine too
    const bad = []; if (!(rad >= 6 && rad <= 10) && rad < r.height / 2 - 1) bad.push('radius ' + Math.round(rad)); if (!filled && !seen) bad.push('border hard to see ' + s.borderTopColor);
    if (r.height < 22 || r.height > 32) bad.push('height ' + Math.round(r.height));
    if (bad.length) F.push({ rule: 'button', where: path(e), got: bad.join(', '), want: '8 px corner · visible border · 22–32 px', what: (e.textContent || '').trim().slice(0, 24) }); }
  // text checks
  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  while (walker.nextNode()) { const n = walker.currentNode; if (!n.nodeValue.trim()) continue; const e = n.parentElement; if (!e || seen.has(e) || !vis(e) || e.closest('script,style,svg,canvas,option,select,textarea,[role=tooltip]')) continue;
    seen.add(e); texts.push(e); }
  for (const e of texts) { const s = getComputedStyle(e); const fs = Math.round(parseFloat(s.fontSize));
    if (!scale.includes(fs)) F.push({ rule: 'font-scale', where: path(e), got: fs + 'px', want: scale.join('/'), what: e.textContent.trim().slice(0, 40) });
    // runover: one-line text wider than its own box, drawn over whatever sits next to it
    if (s.whiteSpace === 'nowrap' && s.overflowX === 'visible' && s.display !== 'inline' && e.scrollWidth > e.clientWidth + 2 && e.clientWidth > 0)
      F.push({ rule: 'runover', where: path(e), got: e.scrollWidth + '>' + e.clientWidth, want: 'ellipsis or wrap', what: e.textContent.trim().slice(0, 40) });
    // clip: the element or the box that clips it
    for (let x = e, i = 0; x && i < 3; x = x.parentElement, i++) { const xs = getComputedStyle(x);
      if ((xs.overflowX === 'hidden' || xs.overflow === 'hidden') && x.scrollWidth > x.clientWidth + 1 && xs.textOverflow !== 'ellipsis' && xs.whiteSpace === 'nowrap') {
        F.push({ rule: 'clip', where: path(x), got: x.scrollWidth + '>' + x.clientWidth, want: 'fits or ellipsis', what: x.textContent.trim().slice(0, 40) }); break; } } }
  // overlap + spill per card
  for (const c of cards) { const cr = c.getBoundingClientRect(); const cs = getComputedStyle(c);
    // the element's own text, each line box clipped to the nearest box that hides overflow (ellipsis text is not an overlap)
    const clipBox = (e) => { for (let x = e; x && x !== c; x = x.parentElement) { const xs = getComputedStyle(x); if (xs.overflowX !== 'visible' || xs.overflow !== 'visible') return x.getBoundingClientRect(); } return null; };
    const T = texts.filter(e => c.contains(e)).map(e => { const cb = clipBox(e); const rs = [];
      for (const tn of e.childNodes) { if (tn.nodeType !== 3 || !tn.nodeValue.trim()) continue; const rg = document.createRange(); rg.selectNode(tn);
        for (const r of rg.getClientRects()) { const q = cb ? { left: Math.max(r.left, cb.left), right: Math.min(r.right, cb.right), top: Math.max(r.top, cb.top), bottom: Math.min(r.bottom, cb.bottom) } : r;
          if (q.right - q.left > 0 && q.bottom - q.top > 0) rs.push(q); } }
      return { e, rs }; });
    for (let i = 0; i < T.length; i++) for (let j = i + 1; j < T.length; j++) { if (T[i].e.contains(T[j].e) || T[j].e.contains(T[i].e)) continue;
      let hit = false; for (const a of T[i].rs) { for (const b of T[j].rs) { const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (w > 2 && h > 2) { hit = true; break; } } if (hit) break; }
      if (hit) F.push({ rule: 'overlap', where: path(T[i].e) + '  ×  ' + path(T[j].e), got: 'overlapping text', want: 'no overlap', what: (T[i].e.textContent.trim().slice(0, 20) + ' / ' + T[j].e.textContent.trim().slice(0, 20)) }); }
    const clipped = (d) => { for (let x = d.parentElement; x && x !== c; x = x.parentElement) { const xs = getComputedStyle(x); if (xs.overflowX !== 'visible' || xs.overflowY !== 'visible') return true; } return false; };
    if (cs.overflow === 'visible') for (const d of c.querySelectorAll('*')) { if (!vis(d) || getComputedStyle(d).position === 'fixed' || clipped(d)) continue; const r = d.getBoundingClientRect();
      if (r.right > cr.right + 2 || r.bottom > cr.bottom + 2 || r.left < cr.left - 2) { F.push({ rule: 'spill', where: path(d), got: 'outside its card', want: 'inside ' + path(c), what: d.textContent.trim().slice(0, 30) }); break; } } }
  return F;
}
"""


def run(base: str, widths: list[int], pages: list[str], fixtures: dict | None = None) -> list[dict]:
    from playwright.sync_api import sync_playwright
    out = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        for w in widths:
            for page in pages:
                pg = b.new_page(viewport={"width": w, "height": 1000})
                pg.add_init_script("try { localStorage.setItem('af-tour', 'done'); sessionStorage.setItem('afk-signin-later', '1'); } catch (e) {}")   # no first-run tour over the page
                for pat, body in (fixtures or {}).items():
                    pg.route(pat, lambda r, _req=None, body=body: r.fulfill(status=200, content_type="application/json", body=json.dumps(body)))
                path, _, extra = page.partition("#")
                pg.goto(base.rstrip("/") + path + (f"#{extra}" if extra and extra not in ("settings", "drawer") else ""))
                pg.wait_for_timeout(5000)
                if extra == "settings":   # the settings modal, opened on its first tab
                    pg.evaluate("openSettings && openSettings()")
                    pg.wait_for_timeout(1500)
                if extra == "drawer":     # the side drawer with needs-you cards
                    pg.evaluate("openDock && openDock('needs')")
                    pg.wait_for_timeout(1500)
                for f in pg.evaluate(MEASURE, SCALE):
                    f.update(page=page, width=w)
                    out.append(f)
                pg.close()
        b.close()
    # one finding per (rule, where, page) — widths merged
    seen, uniq = {}, []
    for f in out:
        k = (f["rule"], f["where"], f["page"])
        if k in seen:
            seen[k]["width"] = f"{seen[k]['width']},{f['width']}"
            continue
        seen[k] = f
        uniq.append(f)
    return uniq


def allowed(f: dict, allow: list[tuple[str, str]]) -> bool:
    return any(f["rule"] == r and s in f["where"] for r, s in allow)


PLAN_FIXTURE = {"available": True, "subscription": "max", "fetched_at": "x",
                "worst": {"pct": 65, "sev": "amber", "resets_at": "2026-11-02T08:00:00Z"},
                "windows": [{"key": "5h", "label": "5 h", "pct": 46, "resets_at": "2026-10-28T15:30:00Z"},
                            {"key": "7d", "label": "7 d", "pct": 65, "resets_at": "2026-11-02T08:00:00Z"},
                            {"key": "7d:fable", "label": "Fable 7 d", "pct": 25, "resets_at": "2026-11-02T08:00:00Z"}],
                "breakdown": [{"key": "cc", "label": "Claude Code", "pct": 41}, {"key": "ch", "label": "Chats", "pct": 4}, {"key": "cw", "label": "Cowork", "pct": 55}],
                "forecast": None, "settings": {"auto_pause": True, "pause_pct": 95}, "paused_by_plan": False}


def _rich() -> dict:
    """Busy data for the brain card, so long lists are measured (the demo vault is quiet)."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    agents = ["kit", "researcher", "architect", "security-auditor", "ux-reviewer", "reviewer", "qa"]
    acc = [{"t": (now - timedelta(minutes=3 * i)).isoformat(), "task": "t", "ticket": f"E20-T{i % 9}", "agent": agents[i % 7],
            "op": ["READ", "WRITE", "SEARCH"][i % 3], "path": f"wiki/notes/note-{i}.md", "count": 1 + i % 3} for i in range(14)]
    return {"**/api/brain/live*": {"access": acc, "clashes": [], "vitals": {"notes": 571, "links": 1240, "orphans": 30}}}


def _plugin_checks() -> dict:
    out = {"pages": [], "fixtures": {}}
    for f in sorted((Path(__file__).resolve().parents[1] / "src" / "agentickit" / "plugins").glob("*/ui/uicheck.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        out["pages"] += d.get("pages", []); out["fixtures"].update(d.get("fixtures", {}))
    return out


def main(argv: list[str]) -> int:
    base = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else "http://127.0.0.1:7811"
    widths = [1280, 1440, 1920]
    js = None
    if "--widths" in argv:
        widths = [int(x) for x in argv[argv.index("--widths") + 1].split(",")]
    if "--json" in argv:
        js = argv[argv.index("--json") + 1]
    pages = ["/", "/brain", "/#settings", "/#drawer"]
    if (Path(__file__).resolve().parents[1] / "src" / "agentickit" / "dashboard" / "reactor.html").exists():
        pages.insert(2, "/" + "reactor")   # v0.84.1 not in the share build
    plug = _plugin_checks()   # v0.62.1: each plugin's own pages and fixtures (plugins/<id>/ui/uicheck.json)
    pages += plug["pages"]
    if "--pages" in argv:
        pages = argv[argv.index("--pages") + 1].split(",")
    fx = {} if "--live" in argv else {"**/api/plan": PLAN_FIXTURE, **_rich(), **plug["fixtures"]}
    af = Path(__file__).with_name("uicheck_allow.txt")
    allow = [tuple(l.split(None, 1)) for l in af.read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")] if af.exists() else []
    fs = [f for f in run(base, widths, pages, fx) if not allowed(f, allow)]
    for f in fs:
        print(f"{f['rule']:<12} {f['page']:<7} @{f['width']:<14} {f['where']}\n{'':14}got {f['got']}  want {f['want']}  {('“' + f['what'] + '”') if f.get('what') else ''}")
    print(f"uicheck: {len(fs)} finding(s)")
    if js:
        Path(js).write_text(json.dumps(fs, indent=1), encoding="utf-8")
    return 1 if fs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
