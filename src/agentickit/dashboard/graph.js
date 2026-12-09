// v0.27.1 — a small Obsidian-style note graph on a <canvas>: live physics (notes repel, links pull, all drift to the
// middle and settle), hover lights a note's links and dims the rest, drag a note (its neighbours follow), drag the
// background to pan, scroll to zoom, click to select. No dependencies. Used by the dashboard's brain tile.
//   const g = new NoteGraph(canvas, { color: (cssExpr) => 'rgb(..)', nodeColor(n, hot), onSelect(id), onHover(n, ev) });
//   g.setData({ nodes: [{id,label,deg}], links: [[a, b, kind]] }); g.setHot({ path: {op, agent} });
(function () {
  class NoteGraph {
    constructor(canvas, opts) {
      this.c = canvas; this.o = opts || {}; this.nodes = []; this.byId = new Map(); this.links = []; this.adj = new Map();
      this.alpha = 0; this.cam = { s: 1, x: 0, y: 0 }; this.hover = null; this.sel = null; this.drag = null; this.hot = {}; this.fitted = false; this.raf = 0;
      const c = canvas;
      c.addEventListener('pointermove', (ev) => {
        if (this.drag) { const b = c.getBoundingClientRect();
          if (this.drag.node) { const [wx, wy] = this.toWorld(ev.clientX - b.left, ev.clientY - b.top); this.drag.node.x = wx; this.drag.node.y = wy; this.alpha = Math.max(this.alpha, .3); }
          else { this.cam.x = this.drag.x0 + ev.clientX - this.drag.cx; this.cam.y = this.drag.y0 + ev.clientY - this.drag.cy; }
          if (Math.abs(ev.clientX - this.drag.cx) + Math.abs(ev.clientY - this.drag.cy) > 3) this.drag.moved = true; this.kick(); return; }
        const n = this.hit(ev); c.style.cursor = n ? 'pointer' : 'grab'; if ((n && n.id) !== this.hover) { this.hover = n ? n.id : null; this.kick(); }
        if (this.o.onHover) this.o.onHover(n, ev, this); });
      c.addEventListener('pointerenter', () => { this.over = true; this.kick(); });
      c.addEventListener('pointerleave', () => { this.over = false; this.kick(); if (!this.drag) { this.hover = null; if (this.o.onHover) this.o.onHover(null, null, this); this.kick(); } });
      c.addEventListener('pointerdown', (ev) => { const n = this.hit(ev); c.setPointerCapture(ev.pointerId); this.drag = { node: n, cx: ev.clientX, cy: ev.clientY, x0: this.cam.x, y0: this.cam.y, moved: false }; if (this.o.onHover) this.o.onHover(null, null, this); });
      c.addEventListener('pointerup', () => { const d = this.drag; this.drag = null; if (d && !d.moved) { this.sel = d.node ? d.node.id : null; if (this.o.onSelect) this.o.onSelect(this.sel, this); } this.kick(); });
      c.addEventListener('wheel', (ev) => { ev.preventDefault(); const b = c.getBoundingClientRect(); const kz = b.width ? this.c.clientWidth / b.width : 1, sx = (ev.clientX - b.left) * kz, sy = (ev.clientY - b.top) * kz; const [wx, wy] = this.toWorld(sx, sy);
        this.cam.s = Math.min(8, Math.max(.08, this.cam.s * (ev.deltaY > 0 ? 1 / 1.15 : 1.15))); this.cam.x = sx - wx * this.cam.s; this.cam.y = sy - wy * this.cam.s; this.kick(); }, { passive: false });
      c.addEventListener('dblclick', () => this.fit());
      if (window.ResizeObserver) new ResizeObserver(() => this.kick()).observe(c);
      document.addEventListener('visibilitychange', () => this.kick());
    }
    nbrs(id) { return this.adj.get(id) || new Set(); }
    rad(n) { return 3 + Math.sqrt(this.nbrs(n.id).size) * 1.6; }
    setData(g) {
      const old = this.byId; const L = g.links || [];
      this.nodes = (g.nodes || []).map((n, i) => { const o = old.get(n.id); if (o) { Object.assign(o, n); return o; }
        const nb = L.find(l => (l[0] === n.id && old.get(l[1])) || (l[1] === n.id && old.get(l[0]))); const p = nb ? old.get(nb[0] === n.id ? nb[1] : nb[0]) : null;
        const a = i * 2.39996, r = 10 * Math.sqrt(i + 1); return { ...n, x: p ? p.x + Math.cos(a) * 18 : Math.cos(a) * r, y: p ? p.y + Math.sin(a) * 18 : Math.sin(a) * r, vx: 0, vy: 0 }; });
      this.byId = new Map(this.nodes.map(n => [n.id, n]));
      this.links = L.filter(l => this.byId.has(l[0]) && this.byId.has(l[1])).map(l => ({ a: this.byId.get(l[0]), b: this.byId.get(l[1]), k: l[2] || 'link' }));
      this.adj = new Map(); for (const l of this.links) { for (const [p, q] of [[l.a.id, l.b.id], [l.b.id, l.a.id]]) { if (!this.adj.has(p)) this.adj.set(p, new Set()); this.adj.get(p).add(q); } }
      this.alpha = Math.max(this.alpha, .9); this.kick();
    }
    setHot(h) { this.hot = h || {}; this.kick(); }
    tick() {
      const N = this.nodes, k = 30, a = this.alpha, cell = 160, grid = new Map();
      for (const n of N) { const key = Math.floor(n.x / cell) + ',' + Math.floor(n.y / cell); if (!grid.has(key)) grid.set(key, []); grid.get(key).push(n); }
      for (const n of N) { const cx = Math.floor(n.x / cell), cy = Math.floor(n.y / cell);
        for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) { const cl = grid.get((cx + dx) + ',' + (cy + dy)); if (!cl) continue;
          for (const m of cl) { if (m === n) continue; let x = n.x - m.x, y = n.y - m.y, d2 = x * x + y * y; if (d2 > cell * cell) continue; if (d2 < .01) { x = Math.random() - .5; y = Math.random() - .5; d2 = .25; }
            const f = k * k / d2 * a * .05; n.vx += x * f; n.vy += y * f; } } }
      for (const l of this.links) { const x = l.b.x - l.a.x, y = l.b.y - l.a.y, d = Math.sqrt(x * x + y * y) || 1, rest = l.k === 'ticket' ? 60 : 44, f = (d - rest) / d * (l.k === 'link' ? .09 : .05) * a;
        l.a.vx += x * f; l.a.vy += y * f; l.b.vx -= x * f; l.b.vy -= y * f; }
      for (const n of N) { const g = this.nbrs(n.id).size ? .007 : .025; n.vx -= n.x * g * a; n.vy -= n.y * g * a; if (this.drag && this.drag.node === n) { n.vx = n.vy = 0; continue; }
        n.vx *= .62; n.vy *= .62; n.x += n.vx; n.y += n.vy; }
      this.alpha *= .985; if (this.alpha < .01) this.alpha = 0;
    }
    toScreen(x, y) { return [x * this.cam.s + this.cam.x, y * this.cam.s + this.cam.y]; }
    toWorld(sx, sy) { return [(sx - this.cam.x) / this.cam.s, (sy - this.cam.y) / this.cam.s]; }
    fit() { const c = this.c; if (!this.nodes.length || !c.clientWidth) return; let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const n of this.nodes) { x0 = Math.min(x0, n.x); y0 = Math.min(y0, n.y); x1 = Math.max(x1, n.x); y1 = Math.max(y1, n.y); }
      const s = Math.min(3, Math.min((c.clientWidth - 40) / Math.max(1, x1 - x0), (c.clientHeight - 36) / Math.max(1, y1 - y0)));
      this.cam = { s, x: c.clientWidth / 2 - (x0 + x1) / 2 * s, y: c.clientHeight / 2 - (y0 + y1) / 2 * s }; this.kick(); }
    hit(ev) { const b = this.c.getBoundingClientRect(); const kz = b.width ? this.c.clientWidth / b.width : 1, sx = (ev.clientX - b.left) * kz, sy = (ev.clientY - b.top) * kz; let best = null, bd = 1e9;
      for (const n of this.nodes) { const [x, y] = this.toScreen(n.px ?? n.x, n.py ?? n.y); const r = this.rad(n) * this.cam.s + 5; const d = (x - sx) ** 2 + (y - sy) ** 2; if (d < r * r && d < bd) { bd = d; best = n; } } return best; }
    still() { return document.documentElement.classList.contains('calm') || matchMedia('(prefers-reduced-motion: reduce)').matches; }
    kick() { if (!this.raf) this.raf = requestAnimationFrame((t) => this.frame(t)); }
    // idle sway: alive when nobody is touching it, still the moment the pointer is on the graph (and in calm mode)
    swayOn() { return !this.over && !this.drag && !this.hover && !this.still() && !document.hidden; }
    sway(t) { const want = this.swayOn() ? 1 : 0; this.amp = (this.amp || 0) + (want - (this.amp || 0)) * .06; const A = this.amp * 5.5, T = (t || 0) / 1000;
      this.nodes.forEach((n, i) => { const ph = i * 1.71; n.px = n.x + Math.sin(T * 1.25 + ph) * A; n.py = n.y + Math.cos(T * 1.05 + ph * 1.3) * A; }); }
    frame(t) { this.raf = 0; if (this.alpha > 0) { this.tick(); if (!this.fitted && this.alpha < .35) { this.fitted = true; this.fit(); } }
      this.draw(t); if (this.alpha > 0 || this.drag || this.swayOn() || (this.amp || 0) > .01 || (!this.still() && Object.keys(this.hot).length && !document.hidden)) this.raf = requestAnimationFrame((tt) => this.frame(tt)); }
    draw(t) {
      this.sway(t);
      const c = this.c, col = this.o.color || ((v) => v); const dpr = devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight; if (!W || !H) return;
      if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
      const x = c.getContext('2d'); x.setTransform(dpr, 0, 0, dpr, 0, 0); x.clearRect(0, 0, W, H);
      const P = this.o.palette ? this.o.palette() : { line: '#33505e', link: '#5ce1ff', ticket: '#ffb547', text: '#e4eef3', mute: '#6fa8bd', bg: '#000', sel: '#ffb547', node: '#6fa8bd' };
      if (!this.nodes.length) { x.fillStyle = P.mute; x.font = '11px Geist Mono, monospace'; x.textAlign = 'center'; x.fillText(this.o.empty || 'no notes yet', W / 2, H / 2); return; }
      const focus = this.hover || this.sel; const nb = focus ? this.nbrs(focus) : null; const s = this.cam.s;
      x.save(); x.translate(this.cam.x, this.cam.y); x.scale(s, s);
      for (const l of this.links) { const lit = focus && (l.a.id === focus || l.b.id === focus);
        x.globalAlpha = focus ? (lit ? .95 : .06) : (l.k === 'ticket' ? .35 : l.k === 'mention' ? .55 : .7);
        x.strokeStyle = lit ? (l.k === 'ticket' ? P.ticket : P.link) : l.k === 'ticket' ? P.ticket : P.line; x.lineWidth = (lit ? 1.5 : 1) / s; x.setLineDash(l.k === 'mention' ? [4 / s, 4 / s] : []);
        x.beginPath(); x.moveTo(l.a.px, l.a.py); x.lineTo(l.b.px, l.b.py); x.stroke(); }
      x.setLineDash([]);
      for (const n of this.nodes) { const r = this.rad(n); const h = this.hot[n.id]; const cc = this.o.nodeColor ? this.o.nodeColor(n, h, this) : P.node; const dim = nb && n.id !== focus && !nb.has(n.id);
        x.globalAlpha = dim ? .12 : 1;
        if (h && !dim && !this.still()) { const ph = ((t || 0) / 1600 + (Math.abs(n.x) % 1)) % 1; x.globalAlpha = (1 - ph) * .8; x.strokeStyle = cc; x.lineWidth = 1.4 / s; x.beginPath(); x.arc(n.px, n.py, r + 2 + ph * 10, 0, 7); x.stroke(); x.globalAlpha = 1; }
        x.fillStyle = n.id === focus ? P.text : cc; x.beginPath(); x.arc(n.px, n.py, r, 0, 7); x.fill();
        if (n.id === this.sel) { x.strokeStyle = P.sel; x.lineWidth = 2 / s; x.beginPath(); x.arc(n.px, n.py, r + 3, 0, 7); x.stroke(); } }
      x.restore();
      if (this.__topKey !== this.nodes.length + ':' + this.links.length) { this.__topKey = this.nodes.length + ':' + this.links.length; this.__top = new Set(this.nodes.slice().sort((a, b) => this.nbrs(b.id).size - this.nbrs(a.id).size).slice(0, this.o.topLabels || 6).map(n => n.id)); }
      x.font = '10px Geist Mono, monospace'; x.textAlign = 'center'; x.lineWidth = 3; x.strokeStyle = P.bg; const zoomA = Math.max(0, Math.min(1, (s - 1.3) / .8));
      for (const n of this.nodes) { const show = nb ? (n.id === focus || nb.has(n.id)) : (this.__top.has(n.id) || this.hot[n.id] || zoomA > 0); if (!show) continue;
        const [sx, sy] = this.toScreen(n.px, n.py); if (sx < -60 || sy < -20 || sx > W + 60 || sy > H + 20) continue; const r = this.rad(n) * s;
        x.globalAlpha = nb || this.__top.has(n.id) || this.hot[n.id] ? 1 : zoomA; const lb = n.label.length > 26 ? n.label.slice(0, 25) + '…' : n.label;
        x.strokeText(lb, sx, sy - r - 4); x.fillStyle = n.id === focus ? P.text : P.mute; x.fillText(lb, sx, sy - r - 4); }
      x.globalAlpha = 1;
    }
  }
  window.NoteGraph = NoteGraph;
})();
