/* afkLite reactor core (v0.31) — the locked P2 design, drawn on a canvas from live data.
 *
 *   new ReactorCore(canvas, { mode: 'full' | 'mini' | 'calm', map, onHover, onClick })
 *   core.setData(D)      // see EMPTY below for the shape; missing fields draw as empty
 *   core.setCalm(bool)   // nothing moves; the frame is redrawn only when data or hover change
 *   core.replayBoot()
 *
 * full  the reactor page: backlog orbit (dependency chords on hover), queue band, KPI ring, shell with the
 *       focused run's gates, runs as satellites (lit sector + comet tail), prompt-cache gauge, agent blocks
 *       filled by today's work, swarm, gear + heartbeat, HUD cards, boot sequence.
 * mini  the dashboard header: gear, swarm, live runs as comets.   calm  the same, larger, with run labels.
 * `map` (optional) rewrites every colour the canvas is given — the light theme passes its hex table.
 * Nothing here talks to the network; the page feeds it.
 */
(function () {
  'use strict';
  const TAU = Math.PI * 2, TOP = -Math.PI / 2;
  const COL = { cy: '#5ce1ff', a: '#ffb547', pu: '#c79bff', rd: '#ff7a5c', ye: '#e8c97a', gr: '#86c9a6', mu: '#29424f', kit: '#7d8a92', ice: '#9eefff' };
  const FAM = { opus: COL.a, sonnet: COL.pu, haiku: COL.cy, fable: '#ff9cc7', mythos: '#ff9cc7', kit: COL.kit };
  const EMPTY = { tickets: [], queue: [], focus: null, runs: [], agents: [], cache: null, kpis: [], mix: [], tokText: '', routedOff: '',
    burn: null, plan: [], planNote: '', brain: null, counts: { live: 0, eps: 0, done: 0, total: 0, waiting: 0, autoc: false }, tele: {}, boot: [] };
  const ease = (x) => 1 - Math.pow(1 - Math.max(0, Math.min(1, x)), 3);
  // v0.56.4: the kit's one bar — 8 px, radius 4, faint track, each segment a gradient of its colour, 2 px between segments
  function kbar(c, x, y, w, segs, h) { h = h || 8; const r = h / 2; const path = () => { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); };
    c.save(); path(); c.fillStyle = 'rgba(255,255,255,0.07)'; c.fill(); c.clip(); let px = x; const n = segs.filter(s => s.f > 0).length; let i = 0;
    for (const s of segs) { const sw = Math.max(0, w * Math.min(1, s.f)); if (!sw) continue; i++; const ww = Math.max(0, sw - (i < n ? 2 : 0));
      const g = c.createLinearGradient(px, 0, px + Math.max(ww, 1), 0); g.addColorStop(0, hx(s.col, (s.a == null ? 1 : s.a) * 0.45)); g.addColorStop(1, hx(s.col, s.a == null ? 1 : s.a));
      c.fillStyle = g; c.fillRect(px, y, ww, h); px += sw; }
    c.restore(); }
  function hx(h, a) { if (!h || h[0] !== '#') return h; const v = parseInt(h.slice(1, 7), 16); return 'rgba(' + (v >> 16) + ',' + ((v >> 8) & 255) + ',' + (v & 255) + ',' + Math.max(0, Math.min(1, a)).toFixed(3) + ')'; }
  const gbox = (c, x, y, w, h, r) => { c.beginPath(); c.moveTo(x + r, y); c.lineTo(x + w - r, y); c.arcTo(x + w, y, x + w, y + r, r); c.lineTo(x + w, y + h - r); c.arcTo(x + w, y + h, x + w - r, y + h, r); c.lineTo(x + r, y + h); c.arcTo(x, y + h, x, y + h - r, r); c.lineTo(x, y + r); c.arcTo(x, y, x + r, y, r); c.closePath(); c.save(); c.globalAlpha = 0.55; c.fillStyle = '#071015'; c.fill(); c.globalAlpha = 0.14; c.strokeStyle = '#ffffff'; c.lineWidth = 1; c.stroke(); c.restore(); };
  const famCol = (f) => FAM[String(f || '').toLowerCase()] || COL.ice;

  function wrapCtx(c, map) {   // light theme: every colour handed to the context goes through `map`
    if (!map || c.__mapped) return c; c.__mapped = true; const P = CanvasRenderingContext2D.prototype;
    for (const k of ['fillStyle', 'strokeStyle', 'shadowColor']) { const d = Object.getOwnPropertyDescriptor(P, k);
      Object.defineProperty(c, k, { get() { return d.get.call(c); }, set(v) { d.set.call(c, typeof v === 'string' ? map(v) : v); } }); }
    for (const k of ['createLinearGradient', 'createRadialGradient']) { const f = P[k];
      c[k] = function () { const g = f.apply(c, arguments); const add = g.addColorStop.bind(g); g.addColorStop = (o, col) => add(o, map(col)); return g; }; }
    return c;
  }

  class ReactorCore {
    static speed(runs, eps) { if (!runs) return 0.35; const n = Math.min(runs, 5), act = Math.max(0.3, Math.min(1, eps / (1.5 * n)));
      return 1 + 4 * (n / 5) * act; }
    constructor(cv, opts) {
      this.cv = cv; this.o = opts || {}; this.mode = this.o.mode || 'full'; this.D = Object.assign({}, EMPTY);
      this.reduce = !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches);
      this.calm = this.reduce; this.rot = 0; this.last = performance.now(); this.boot = (this.reduce || this.mode !== 'full') ? -1e6 : this.last;
      this.born = {}; this.tails = {}; this.sTail = {}; this.FL = []; this.mouse = null; this.hit = null; this.dirty = true; this.fps = 60; this.hold = false;
      this.SW = []; const n = this.mode === 'full' ? 336 : (this.mode === 'calm' ? 260 : 120);
      for (let i = 0; i < n; i++) this.SW.push({ a: Math.random() * TAU, u: Math.random(), v: 0.14 + Math.random() * 0.26, w: (Math.random() - 0.5) * 0.9, o: Math.random() < 0.22 });
      const r2s = (e) => { const r = cv.getBoundingClientRect(), k = r.width ? cv.clientWidth / r.width : 1, [ox, oy, s] = this.xf || [0, 0, 1]; return [((e.clientX - r.left) * k - ox) / s, ((e.clientY - r.top) * k - oy) / s]; };
      this._mm = (e) => { this.mouse = r2s(e); this.dirty = true; this._hover(e); };
      this._ml = (e) => { this.mouse = null; this.dirty = true; if (this.hit) { this.hit = null; this.hold = false; this.o.onHover && this.o.onHover(null, e); } };
      this._ck = (e) => { this.mouse = r2s(e); const h = this.hitTest(); this.o.onClick && this.o.onClick(h, e); };
      this._dk = (e) => { this.mouse = r2s(e); const h = this.hitTest(); this.o.onDblClick && this.o.onDblClick(h, e); };
      cv.addEventListener('mousemove', this._mm); cv.addEventListener('mouseleave', this._ml); cv.addEventListener('click', this._ck); cv.addEventListener('dblclick', this._dk);
      this._ro = typeof ResizeObserver === 'function' ? new ResizeObserver(() => { this.dirty = true; }) : null; if (this._ro) this._ro.observe(cv);
      this.loop = (now) => { this.raf = requestAnimationFrame(this.loop); this.frame(now); };
      this.raf = requestAnimationFrame(this.loop);
    }
    destroy() { cancelAnimationFrame(this.raf); if (this._ro) this._ro.disconnect(); const cv = this.cv; cv.removeEventListener('mousemove', this._mm); cv.removeEventListener('mouseleave', this._ml); cv.removeEventListener('click', this._ck); cv.removeEventListener('dblclick', this._dk); }
    setData(D) { this.D = Object.assign({}, EMPTY, D || {}); const now = performance.now();
      for (const r of this.D.runs) if (!(r.key in this.born)) this.born[r.key] = this.boot > now - 1500 ? this.boot + 1400 : now;
      this.dirty = true; }
    setCalm(b) { this.calm = !!b || this.reduce; this.dirty = true; }
    replayBoot() { if (this.reduce || this.mode !== 'full') return; this.boot = performance.now(); this.born = {}; this.setData(this.D); }
    _hover(e) { const h = this.hitTest(); const key = h ? h.kind + ':' + (h.id || h.key || h.name || (h.lines && h.lines[0] && h.lines[0][0]) || '') : '';
      this.hold = !!(h && h.kind !== 'zone'); this.cv.style.cursor = h && (h.kind === 'ticket' || h.kind === 'run') ? 'pointer' : 'default';
      if (this.o.onHover) this.o.onHover(h, e, key !== this._hk); this._hk = key; this.hit = h; }
    hitTest() { const m = this.mouse, G = this.geo; if (!m || !G) return null;
      for (const t of G.tickets) if ((t.x - m[0]) ** 2 + (t.y - m[1]) ** 2 < 81) return { kind: 'ticket', id: t.id };
      for (const s of G.sats) if (Math.hypot(m[0] - s.x, m[1] - s.y) < s.r + 8) return { kind: 'run', key: s.key, id: s.id };
      const X = G.X, Y = G.Y, d = Math.hypot(m[0] - X, m[1] - Y);
      if (this.mode !== 'full') return d < G.coreR ? { kind: 'core' } : null;
      if (d < 60) return { kind: 'core' };
      if (d > 100 && d < 140 && G.agents.length) { let a = Math.atan2(m[1] - Y, m[0] - X) - TOP - G.agRot; a = ((a % TAU) + TAU) % TAU; const i = Math.round(a / (TAU / G.agents.length)) % G.agents.length; return { kind: 'agent', name: G.agents[i].name }; }
      const ang = Math.atan2(m[1] - Y, m[0] - X);
      for (const z of G.zones) { if (Math.abs(d - z[0]) > z[4]) continue; const span = z[2] - z[1], rel = (((ang - z[1]) % TAU) + TAU) % TAU; if (span >= TAU - 0.01 || rel <= span) return { kind: 'zone', lines: z[3], z: z }; }
      return null; }

    frame(now) {
      const cv = this.cv; if (!cv.isConnected) return; let dt = Math.min(0.05, (now - this.last) / 1000); this.last = now; if (dt > 0) this.fps = this.fps * 0.95 + (1 / Math.max(dt, 0.001)) * 0.05;
      const bt = (now - this.boot) / 1000, booting = bt < 3.8; const live = !this.calm;
      if (!live && !this.dirty && !booting) return;
      const d = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight; if (!W || !H) return;
      if (cv.width !== Math.round(W * d) || cv.height !== Math.round(H * d)) { cv.width = Math.round(W * d); cv.height = Math.round(H * d); }
      const c = wrapCtx(cv.getContext('2d'), this.o.map); c.setTransform(d, 0, 0, d, 0, 0); c.clearRect(0, 0, W, H);
      // v0.76.4 the spin says how busy the fleet is: 0.35× idle, +0.8× per live run up to 5× at 5 runs, scaled by real
      // activity (a run with no events — quiet or stuck — counts for 30 %); eased so it never jumps
      if (!live) dt = 0; const tgt = ReactorCore.speed(this.D.runs.length, (this.D.counts || {}).eps || 0);
      this.spd = this.spd == null ? tgt : this.spd + (tgt - this.spd) * Math.min(1, dt * 1.5); this.rot += this.hold ? 0 : dt * this.spd;
      this.dirty = false;
      if (this.mode === 'full') this.drawFull(c, W, H, this.rot, this.hold ? 0 : dt, live, bt, now);
      else this.drawSmall(c, W, H, this.rot, dt, live, now);
    }

    // ---------------- swarm + gear + heartbeat (shared) ----------------
    swarm(c, X, Y, r0, r1, dt, al0, glow) {
      for (const p of this.SW) { p.u += p.v * dt; p.a += p.w * dt * (1.2 - p.u); if (p.u > 1) { p.u = 0; p.a = Math.random() * TAU; }
        const r = r0 + p.u * (r1 - r0), x = X + Math.cos(p.a) * r, y = Y + Math.sin(p.a) * r, al = 0.8 * Math.pow(1 - p.u, 1.6) * al0, sz = (2.3 - 1.5 * p.u) * Math.max(0.7, (r1 - r0) / 44);
        if (al < 0.02) continue; const col = p.o ? '#ffbe64' : '#aaf0ff';
        if (glow && p.u < 0.25) { c.save(); c.shadowColor = col; c.shadowBlur = 4.8; }
        c.fillStyle = hx(col, al); c.fillRect(x - sz / 2, y - sz / 2, sz, sz); if (glow && p.u < 0.25) c.restore(); } }
    gear(c, X, Y, R, t, k, ign, bt) {
      c.save(); c.translate(X, Y); c.rotate(t * 0.35);
      for (let i = 0; i < 24; i++) { if (!this.reduce && bt != null && i / 24 > bt / 0.7) continue; c.save(); c.rotate(i * TAU / 24); c.globalAlpha = 0.85 * ign; c.fillStyle = i % 4 ? COL.ice : COL.a;
        const h = [9, 6, 12, 7, 10, 6][i % 6] * k, w = 1.5 * k; c.beginPath(); c.moveTo(-w, -R + w); c.arcTo(-w, -R, 0, -R, w); c.arcTo(w, -R, w, -R + w, w); c.lineTo(w, -R + h); c.lineTo(-w, -R + h); c.closePath(); c.fill(); c.restore(); }
      c.restore(); }
    heart(c, X, Y, t, k, ign) {
      c.strokeStyle = hx('#bff3ff', 0.85 * ign); c.lineWidth = 1.4; c.beginPath(); c.arc(X, Y, 50 * k, 0, TAU); c.stroke();
      c.strokeStyle = hx('#bff3ff', 0.25 * ign); c.lineWidth = 1; c.beginPath(); c.arc(X, Y, 53 * k, 0, TAU); c.stroke();
      const b = (t * 1.2) % 1, m = b < 0.15 ? 1 + 0.25 * Math.sin(b / 0.15 * Math.PI) : 1;
      c.fillStyle = hx('#e6fbff', 0.12); c.beginPath(); c.arc(X, Y, 15 * k * m, 0, TAU); c.fill(); c.fillStyle = hx('#e6fbff', 0.9); c.beginPath(); c.arc(X, Y, 7 * k * m, 0, TAU); c.fill(); }

    // ---------------- mini / calm ----------------
    drawSmall(c, W, H, t, dt, live, now) {
      const X = W / 2, Y = H / 2, R = Math.min(W, H) / 2, calm = this.mode === 'calm', s = calm ? R / 200 : R / 64, D = this.D;
      this.xf = [0, 0, 1];
      const g = c.createRadialGradient(X, Y, 0, X, Y, (calm ? 130 : 46) * s * (calm ? 1 : 0.95)); g.addColorStop(0, hx('#ffffff', 0.35)); g.addColorStop(0.38, hx(COL.cy, 0.24)); g.addColorStop(1, hx(COL.cy, 0)); c.fillStyle = g; c.beginPath(); c.arc(X, Y, (calm ? 130 : 46) * s, 0, TAU); c.fill();
      this.swarm(c, X, Y, (calm ? 60 : 22) * s, (calm ? 124 : 46) * s, dt, 1, false);
      c.save(); c.strokeStyle = hx(COL.ice, 0.7); c.lineWidth = calm ? 1.6 : 1.2; c.setLineDash(calm ? [40, 12, 6, 12] : [16, 6, 3, 6]); c.lineDashOffset = -t * (calm ? 12 : 8); c.beginPath(); c.arc(X, Y, (calm ? 128 : 48) * s, 0, TAU); c.stroke(); c.restore();
      if (calm) { c.save(); c.strokeStyle = '#2a6b84'; c.setLineDash([22, 3, 2, 3]); c.lineDashOffset = t * 9; c.beginPath(); c.arc(X, Y, 138 * s, 0, TAU); c.stroke(); c.restore(); }
      c.save(); c.translate(X, Y); c.rotate(t * 0.35); const n = calm ? 24 : 16;
      for (let i = 0; i < n; i++) { c.rotate(TAU / n); c.fillStyle = i % 4 ? COL.ice : COL.a; if (calm) c.fillRect(-1.5 * s, -50 * s, 3 * s, [12, 8, 16, 9, 14, 8][i % 6] * s); else c.fillRect(-1 * s, -19 * s, 2 * s, (i % 3 ? 5 : 7) * s); }
      c.restore();
      c.strokeStyle = hx('#bff3ff', 0.85); c.lineWidth = calm ? 1.4 : 1; c.beginPath(); c.arc(X, Y, (calm ? 30 : 11) * s, 0, TAU); c.stroke();
      const k = (t * 1.2) % 1 < 0.15 ? 1.25 : 1; if (calm) { c.fillStyle = hx('#e6fbff', 0.12); c.beginPath(); c.arc(X, Y, 18 * s * k, 0, TAU); c.fill(); }
      c.fillStyle = hx('#e6fbff', 0.9); c.beginPath(); c.arc(X, Y, (calm ? 8 : 4) * s * k, 0, TAU); c.fill();
      const OR = (calm ? 172 : 58) * s; c.strokeStyle = hx(COL.cy, 0.17); c.lineWidth = 1; c.beginPath(); c.arc(X, Y, OR, 0, TAU); c.stroke();
      const sats = []; const runs = D.runs.slice(0, 12);
      runs.forEach((r, i) => { const a = (i * TAU / Math.max(1, runs.length)) + t * (0.18 + (i % 3) * 0.04) * (calm ? 1 : 1.6), col = r.flag === 'needs' || r.flag === 'stuck' ? COL.rd : r.col;
        const nq = calm ? 14 : 8; for (let q = 0; q < nq; q++) { const aa = a - q * (calm ? 0.03 : 0.05); c.fillStyle = hx(col, (1 - q / nq) * 0.85); c.beginPath(); c.arc(X + Math.cos(aa) * OR, Y + Math.sin(aa) * OR, q ? (calm ? 2.4 - q * 0.12 : 1.6) : (calm ? 4 : 2.6), 0, TAU); c.fill(); }
        const x = X + Math.cos(a) * OR, y = Y + Math.sin(a) * OR; sats.push({ x, y, r: calm ? 8 : 5, key: r.key, id: r.id });
        if (calm) { c.fillStyle = col; c.font = '600 11px "Geist Mono", monospace'; c.textAlign = 'center'; c.fillText(r.id || '', X + Math.cos(a) * (OR + 20 * s), Y + Math.sin(a) * (OR + 20 * s) + 4); } });
      this.geo = { X, Y, coreR: OR + 6, tickets: [], sats, zones: [], agents: [], agRot: 0 };
    }

    // ---------------- full reactor (P2) ----------------
    drawFull(c, W, H, t, dt, live, bt, now) {
      const D = this.D, X = 450, Y = 410, s = Math.min(W / 900, H / 820), ox = W / 2 - X * s, oy = H / 2 - Y * s; this.xf = [ox, oy, s];
      const R = this.reduce || bt > 4;
      const rp = (r) => R ? 1 : ease((bt - 0.35 - r / 340 * 1.5) / 0.55);
      const ign = R ? 1 : ease(bt / 0.9), ringP = R ? 1 : ease((bt - 0.6) / 0.9), lab = R ? 1 : ease((bt - 1.3) / 0.6);
      const { cy: CY, a: A, pu: PU, rd: RD, ye: YE, gr: GR, mu: MU } = COL;
      const arc = (r, a0, a1, col, w, dash, off) => { const bp = rp(r); if (bp <= 0) return; a1 = a0 + (a1 - a0) * bp; c.save(); if (dash) { c.setLineDash(dash); c.lineDashOffset = off || 0; } c.strokeStyle = col; c.lineWidth = w; c.beginPath(); c.arc(X, Y, r, a0, a1); c.stroke(); c.restore(); };
      const ring = (r, col, w, dash, off) => arc(r, 0, TAU, col, w, dash, off);
      const arc2 = (x, y, r, a0, a1, col, w) => { c.strokeStyle = col; c.lineWidth = w; c.beginPath(); c.arc(x, y, r, a0, a1); c.stroke(); };
      const ftxt = (str, x, y, al, align) => { c.textAlign = align || 'left'; c.font = '500 8px "Geist Mono", monospace'; c.fillStyle = hx('#6fa8bd', (al || 0.28) * lab); c.fillText(str, x, y); };
      const atxt = (str, r, a, al) => ftxt(str, X + Math.cos(a) * r, Y + Math.sin(a) * r + 3, al, 'center');
      const sp = (str) => String(str).toUpperCase().split('').join(' ');
      const mx = this.mouse ? this.mouse[0] : -1e4, my = this.mouse ? this.mouse[1] : -1e4;
      const ZN = []; const zone = (r, a0, a1, lines, tol) => ZN.push([r, a0, a1, lines, tol || 8]);
      const geo = { X, Y, tickets: [], sats: [], zones: ZN, agents: [], agRot: 0, coreR: 60 };
      c.save(); c.translate(ox, oy); c.scale(s, s);

      // ---------- backlog orbit (r 340): one dot per ticket; dependency chords on hover ----------
      const TK = D.tickets, N = Math.max(1, TK.length), byId = {}; TK.forEach(k => { byId[k.id] = k; });
      const tcol = k => k.st === 'needs' ? RD : k.st === 'gate' ? YE : k.st === 'live' ? CY : k.st === 'done' ? PU : k.st === 'handoff' ? A : k.st === 'in_progress' ? '#2a8fb0' : MU;
      const BR = 340, orot = -t * 0.006, done = TK.filter(k => k.st === 'done').length;
      ring(BR, '#10222c', 1); ring(BR, hx(CY, 0.5 * ringP), 3, [2, 34], -t * 6); ring(BR + 12, hx('#6fa8bd', 0.10), 1, [90, 14, 4, 14], t * 5);
      atxt('ORBIT · ' + TK.length + ' TICKETS · ' + done + ' LANDED', BR + 22, -2.62 + t * 0.012, 0.3); if (TK.length) atxt('DEP GRAPH · HOVER', BR + 22, 0.55 + t * 0.012, 0.22);
      const tp = TK.map((k, i) => { const a = TOP + i * TAU / N + orot; return [X + Math.cos(a) * BR, Y + Math.sin(a) * BR]; });
      TK.forEach((k, i) => geo.tickets.push({ id: k.id, x: tp[i][0], y: tp[i][1] }));
      const hid = this.hit && this.hit.kind === 'ticket' ? this.hit.id : (this.o.selTicket ? this.o.selTicket() : null);
      const hov = hid ? TK.findIndex(k => k.id === hid) : -1; const rel = new Set();
      if (hov >= 0) { const k = TK[hov]; rel.add(k.id);
        const chord = (a, b, col, w) => { const [x1, y1] = tp[a], [x2, y2] = tp[b], qx = X + ((x1 + x2) / 2 - X) * 0.35, qy = Y + ((y1 + y2) / 2 - Y) * 0.35;
          c.save(); c.shadowColor = col; c.shadowBlur = 6; c.strokeStyle = hx(col, 0.9); c.lineWidth = w; c.setLineDash([5, 4]); c.lineDashOffset = -t * 20; c.beginPath(); c.moveTo(x1, y1); c.quadraticCurveTo(qx, qy, x2, y2); c.stroke(); c.restore(); };
        const idx = {}; TK.forEach((q, j) => { idx[q.id] = j; });
        (k.deps || []).forEach(d => { const j = idx[d]; if (j != null) { chord(j, hov, byId[d].st === 'done' ? GR : A, 1.6); rel.add(d); } });
        TK.forEach((o, j) => { if ((o.deps || []).includes(k.id)) { chord(hov, j, CY, 1.2); rel.add(o.id); } }); }
      const blinkOn = Math.sin(performance.now() / 1000 * 6) < 0;
      TK.forEach((k, i) => { if (i / N > rp(340)) return; const [x, y] = tp[i], big = k.st === 'live' || k.st === 'needs' || k.st === 'gate', dim = hov >= 0 && !rel.has(k.id), blink = k.st === 'needs' && live && blinkOn;
        c.save(); if (big && !dim) { c.shadowColor = tcol(k); c.shadowBlur = 8; } c.globalAlpha = dim ? 0.25 : (blink ? 0.3 : 1);
        c.fillStyle = tcol(k); c.beginPath(); c.arc(x, y, i === hov ? 6 : (big ? 4.5 : 3.5), 0, TAU); c.fill(); c.restore();
        if (i === hov) { c.strokeStyle = '#e6fbff'; c.lineWidth = 1.2; c.beginPath(); c.arc(x, y, 9, 0, TAU); c.stroke(); } });
      { const a0 = -t * 0.25 % TAU; const g = c.createLinearGradient(X + Math.cos(a0 - 0.75) * BR, Y + Math.sin(a0 - 0.75) * BR, X + Math.cos(a0) * BR, Y + Math.sin(a0) * BR); g.addColorStop(0, hx(CY, 0)); g.addColorStop(1, '#e6fbff'); arc(BR, a0 - 0.75, a0, g, 2.5); }

      // ---------- queue band (r 300) ----------
      ring(300, '#0f2630', 10, [1, 11], -t * 4);
      atxt('QUEUE · ' + D.queue.length + ' WAITING', 286, 2.55 - t * 0.02, 0.26); atxt(D.counts.autoc ? 'AUTO-CONTINUE ON' : 'AUTO-CONTINUE OFF', 286, -0.7 - t * 0.02, 0.2);
      const qrot = t * 0.02;
      D.queue.slice(0, 5).forEach((q, qi) => { const s0 = qrot + 0.55 + qi * 1.2, len = q.tier === 'light' ? 0.55 : 0.85, nxt = qi === 0, pul = nxt ? 0.55 + 0.45 * Math.sin(t * 3) : 0;
        c.save(); if (nxt) { c.shadowColor = A; c.shadowBlur = 10 * pul; } arc(300, s0, s0 + len * ringP, nxt ? hx(A, 0.5 + 0.45 * pul) : hx(A, 0.55), 1.5, nxt ? null : [6, 4]); c.restore();
        const nt = q.tier === 'light' ? 4 : 6; for (let i = 0; i < nt; i++) { const a = s0 + i / (nt - 1) * len; c.strokeStyle = nxt ? hx(A, 0.75) : hx('#557280', 0.8); c.lineWidth = 1.2; c.beginPath(); c.moveTo(X + Math.cos(a) * 295, Y + Math.sin(a) * 295); c.lineTo(X + Math.cos(a) * 305, Y + Math.sin(a) * 305); c.stroke(); }
        zone(300, s0, s0 + len, [[(nxt ? 'NEXT · ' : 'queued · ') + q.id, nxt ? A : CY], ['tier     ' + (q.tier || 'standard'), '#cfe4ec'], [q.title ? q.title : (nxt ? 'starts when a slot frees' : 'position ' + (qi + 1) + ' in queue'), '#7d9aa6']]); });
      ring(250, '#12252f', 1, [4, 8], t * 8); ring(254, hx('#6fa8bd', 0.12), 1, [2, 60], -t * 10); atxt('R-250 · TRANSIT', 262, 3.8 + t * 0.03, 0.2);

      // ripple rings while runs are live
      if (D.runs.length) for (let k = 0; k < 3; k++) { const u = ((t / 3) + k / 3) % 1; ring(80 + 140 * u, hx([CY, A, COL.ice][k], (0.6 - k * 0.1) * (1 - u) * ign), k ? 1 : 1.5); }
      { const g = c.createRadialGradient(X, Y, 0, X, Y, 200), p = 0.85 + 0.15 * Math.sin(t * 2); g.addColorStop(0.55, hx(CY, 0)); g.addColorStop(0.8, hx(CY, 0.12 * p)); g.addColorStop(1, hx(CY, 0)); c.fillStyle = g; c.beginPath(); c.arc(X, Y, 200, 0, TAU); c.fill(); }

      // ---------- KPI ring (r 222): five gauge arcs ----------
      ring(222, hx(CY, 0.14 * ringP), 1, [70, 5], -t * 7); atxt('KPI · ' + (D.kpiDays || 14) + 'D', 210, -0.25 + t * 0.02, 0.24); ring(226, hx(CY, 0.06 * ringP), 4, [1, 7], t * 3);
      { const K = D.kpis.length ? D.kpis : [], nK = 5, seg = TAU / nK, gp = 0.12;
        for (let i = 0; i < nK; i++) { const k = K[i], s0 = TOP + i * seg + gp / 2 + 0.6 + t * 0.02, len = (seg - gp) * ringP;
          arc(222, s0, s0 + len, hx('#6fa8bd', 0.18), 4); if (!k) continue;
          if (k.frac != null && k.frac > 0) { c.save(); c.shadowColor = k.col; c.shadowBlur = 8; arc(222, s0, s0 + len * Math.min(1, k.frac + 0.01 * Math.sin(t + i)), hx(k.col, 0.9), 4); c.restore(); }
          zone(222, s0, s0 + len, [[k.label, k.col], [k.value, '#ffffff'], [k.sub || '', '#7d9aa6']]); } }

      // ---------- shell (r 176): the focused run's gates as notches ----------
      const F = D.focus;
      ring(168, hx(CY, 0.35), 1, [120, 6, 2, 6], -t * 6); atxt('SHELL · ' + (F ? 'FOCUS ' + F.id : 'NO FOCUS') + ' · ' + D.runs.length + ' RUN' + (D.runs.length === 1 ? '' : 'S'), 188, 1.25 - t * 0.035, 0.3); ring(176, hx(CY, 0.4), 6, [1, 5]);
      if (F && F.gates && F.gates.length > 1) {
        const tl = this.tails[F.key] = this.tails[F.key] || []; const s0 = -t * 0.035 + 3.5, len = 2.6, n = F.gates.length, seg = len / (n - 1), pull = 0.035 * Math.sin(t * 0.8), e = s0 + len * ringP + pull;
        c.save(); c.shadowColor = A; c.shadowBlur = 9; arc(176, s0, e, hx(A, 0.9), 2); c.restore();
        let doneTo = 0; F.gates.forEach((g, i) => { if (g.w >= 1 && i === doneTo) doneTo = i + 1; else if (g.w > 0 && i === doneTo) doneTo = i + g.w; });
        arc(176, s0, s0 + Math.max(0, doneTo - 0.5) * seg * ringP, hx(GR, 0.85), 3);
        F.gates.forEach((g, i) => { const a = s0 + i * seg, act = i === F.at, col = g.w >= 1 ? GR : (act ? g.col : '#3c5663'), h = act ? 9 : 5;
          c.save(); if (act) { c.shadowColor = col; c.shadowBlur = 12; } c.strokeStyle = col; c.lineWidth = act ? 2.4 : 1.4; c.beginPath(); c.moveTo(X + Math.cos(a) * (176 - h), Y + Math.sin(a) * (176 - h)); c.lineTo(X + Math.cos(a) * (176 + h), Y + Math.sin(a) * (176 + h)); c.stroke(); c.restore();
          if (act && lab > 0) { c.textAlign = 'center'; c.fillStyle = hx('#ffffff', lab); c.font = '500 9px "Geist Mono", monospace'; c.fillText(g.name, X + Math.cos(a) * 194, Y + Math.sin(a) * 194 + 3); } });
        if (F.at >= 0 && F.at < n) { this.ou = ((this.ou || 0) + dt * 0.3) % 1; const col = F.gates[F.at].col, a = s0 + (F.at + this.ou * 0.9) * seg, x = X + Math.cos(a) * 176, y = Y + Math.sin(a) * 176;
          if (dt > 0) { tl.push([x, y]); if (tl.length > 18) tl.shift(); }
          for (let q = 1; q < tl.length; q++) { const al = q / tl.length; c.strokeStyle = hx(col, al * 0.8); c.lineWidth = 1 + al * 2.5; c.beginPath(); c.moveTo(tl[q - 1][0], tl[q - 1][1]); c.lineTo(tl[q][0], tl[q][1]); c.stroke(); }
          c.save(); c.shadowColor = col; c.shadowBlur = 12; c.fillStyle = '#ffffff'; c.beginPath(); c.arc(x, y, 3.2, 0, TAU); c.fill(); c.restore(); }
        [s0, e].forEach(q => { c.fillStyle = A; c.beginPath(); c.arc(X + Math.cos(q) * 176, Y + Math.sin(q) * 176, 3, 0, TAU); c.fill(); });
        const cur = F.gates[F.at] || {}; zone(176, s0, e, [[F.id + '  ·  ' + (F.tier || ''), A], ['now      ' + (cur.name || '—'), cur.col || '#cfe4ec'], ['done     ' + (F.gates.filter(g => g.w >= 1).map(g => g.name).join(', ') || '—'), GR], ['next     ' + (F.gates.slice(F.at + 1).map(g => g.name).join(', ') || '—'), '#9fb7c2']], 10);
        if (lab > 0) { const lx = X + Math.cos(s0 - 0.2) * 214, ly = Y + Math.sin(s0 - 0.2) * 214; c.textAlign = 'center'; c.fillStyle = hx(A, lab); c.font = '600 10px "Geist Mono", monospace'; c.fillText(F.id + ' · ' + (F.tier || ''), lx, ly + 3); } }

      // ---------- runs as satellites: lit sector + comet tail, no lines ----------
      { const runs = D.runs.slice(0, 12), NS = Math.max(runs.length, 6), SR = 250, rs = NS > 8 ? 12 : 15, srt = t * 0.012;
        runs.forEach((p, i) => { const lp = this.reduce ? 1 : ease((now - (this.born[p.key] || now)) / 600); if (lp <= 0) return;
          const a = TOP + 0.28 + i * TAU / NS + srt, SRb = 150 + (SR - 150) * lp, x = X + Math.cos(a) * SRb, y = Y + Math.sin(a) * SRb, col = p.col, prog = p.n > 1 ? p.idx / (p.n - 1) : 0;
          const w2 = 0.07, r0 = 182, r1 = SRb - rs - 4; if (r1 > r0) { const g = c.createRadialGradient(X, Y, r0, X, Y, r1); g.addColorStop(0, hx(col, 0)); g.addColorStop(1, hx(col, 0.14 + 0.06 * Math.sin(t * 3 + i))); c.fillStyle = g;
            c.beginPath(); c.arc(X, Y, r1, a - w2, a + w2); c.arc(X, Y, r0, a + w2, a - w2, true); c.closePath(); c.fill(); }
          for (let q = 0; q < 14; q++) { const aa = a - (q + 1) * 0.018; c.fillStyle = hx(col, 0.6 * (1 - q / 14)); c.beginPath(); c.arc(X + Math.cos(aa) * SRb, Y + Math.sin(aa) * SRb, 2.2 - q * 0.12, 0, TAU); c.fill(); }
          c.save(); c.shadowColor = col; c.shadowBlur = 8; c.strokeStyle = hx(col, 0.8); c.lineWidth = 2.5; c.beginPath(); c.arc(X, Y, 176, a - 0.04, a + 0.04); c.stroke(); c.restore();
          const alert = p.flag === 'needs' || p.flag === 'stuck', ring2 = p.flag === 'gate' ? PU : col, foc = F && F.key === p.key;
          if (alert || p.flag === 'gate') { const u = (t / 2 + i * 0.3) % 1; c.strokeStyle = hx(alert ? RD : PU, 0.7 * (1 - u)); c.lineWidth = 1.6; c.beginPath(); c.arc(x, y, rs + u * 14, 0, TAU); c.stroke(); }
          c.save(); c.globalAlpha = 0.5; c.fillStyle = '#061019'; c.beginPath(); c.arc(x, y, rs, 0, TAU); c.fill(); c.restore(); c.strokeStyle = alert ? RD : ring2; c.lineWidth = foc ? 2.4 : 1.6; c.stroke();
          c.save(); c.setLineDash([2, 3]); c.lineDashOffset = -t * 6; c.strokeStyle = hx(col, 0.55); c.lineWidth = 1; c.beginPath(); c.arc(x, y, rs + 5, 0, TAU); c.stroke(); c.restore();
          c.strokeStyle = hx(GR, 0.9); c.lineWidth = 2; c.beginPath(); c.arc(x, y, rs + 5, TOP, TOP + TAU * prog * ringP); c.stroke();
          const sa = t * (1.2 + (i % 3) * 0.3) * (i % 2 ? -1 : 1); c.fillStyle = col; c.beginPath(); c.arc(x + Math.cos(sa) * (rs + 5), y + Math.sin(sa) * (rs + 5), 2.6, 0, TAU); c.fill();
          c.textAlign = 'center'; c.fillStyle = '#e4eef3'; c.font = '600 ' + (NS > 8 ? 7.5 : 8.5) + 'px "Geist Mono", monospace'; c.fillText(String(p.id || '').slice(0, 8), x, y + 3);
          geo.sats.push({ x, y, r: rs, key: p.key, id: p.id }); });
        if (D.runs.length > 12) atxt('+' + (D.runs.length - 12) + ' MORE RUNS', 268, 1.57, 0.35); }

      // ---------- prompt cache gauge (r 155) ----------
      { const CA = D.cache, a0 = TOP + 0.2, span = TAU - 0.4, HIT = CA ? CA.hit || 0 : 0, WR = CA ? CA.write || 0 : 0;
        arc(155, a0, a0 + span * ringP, hx('#0f202a', 0.5), 11);
        if (CA) { c.save(); c.shadowColor = CY; c.shadowBlur = 14; arc(155, a0, a0 + span * HIT * ringP, hx(CY, 0.95), 7); c.restore();
          arc(155, a0 + span * HIT * ringP, a0 + span * (HIT + WR) * ringP, hx(A, 0.9), 7); arc(155, a0 + span * (HIT + WR) * ringP, a0 + span * ringP, hx(RD, 0.9), 7); }
        for (let i = 0; i <= 40; i++) { const a = a0 + span * i / 40; c.strokeStyle = hx('#030507', 0.55); c.lineWidth = 1.6; c.beginPath(); c.moveTo(X + Math.cos(a) * 149, Y + Math.sin(a) * 149); c.lineTo(X + Math.cos(a) * 161, Y + Math.sin(a) * 161); c.stroke(); }
        if (CA && live && Math.random() < dt * 6 * Math.min(1, (D.counts.eps || 0) / 4 + 0.15)) this.FL.push({ u: Math.random(), life: 0.5 });
        for (const f of this.FL) { f.life -= dt; const a = a0 + span * f.u, q = Math.max(0, f.life / 0.5); c.strokeStyle = f.u < HIT ? hx('#e6fbff', q) : hx('#ffc8aa', q); c.lineWidth = 2; c.beginPath(); c.moveTo(X + Math.cos(a) * 146, Y + Math.sin(a) * 146); c.lineTo(X + Math.cos(a) * 164, Y + Math.sin(a) * 164); c.stroke(); }
        this.FL = this.FL.filter(f => f.life > 0);
        if (CA) { const na = a0 + span * HIT; c.save(); c.shadowColor = '#ffffff'; c.shadowBlur = 8; c.strokeStyle = '#ffffff'; c.lineWidth = 2; c.beginPath(); c.moveTo(X + Math.cos(na) * 143, Y + Math.sin(na) * 143); c.lineTo(X + Math.cos(na) * 167, Y + Math.sin(na) * 167); c.stroke(); c.restore(); }
        zone(155, TOP, TOP + TAU, CA ? [['prompt cache · today', CY], ['hit ' + Math.round(HIT * 100) + '% · write ' + Math.round(WR * 100) + '% · miss ' + Math.round((CA.miss || 0) * 100) + '%', '#ffffff'], ['saved $' + (CA.saved || 0).toFixed(2) + ' vs no cache', GR]] : [['prompt cache', CY], ['no agent turns today', '#9fb7c2']], 9);
        gbox(c, X - 30, Y - 165, 60, 22, 6); c.strokeStyle = hx(CY, 0.6); c.lineWidth = 1; c.stroke();
        c.textAlign = 'center'; c.fillStyle = '#ffffff'; c.font = '600 14px "Geist Mono", monospace'; c.fillText(CA ? Math.round(HIT * 100) + '%' : '—', X, Y - 149);
        c.fillStyle = hx(CY, 0.9); c.font = '600 8px "Rajdhani", sans-serif'; c.fillText('C A C H E', X, Y - 169);
        if (lab > 0) { const bx = 718, by = 18; gbox(c, bx, by, 170, 92, 10);
          // v0.54.1: text that would run past the card shrinks to fit instead of spilling out
          const fitT = (txt, x, y, maxW, size, wt, fam) => { let z = size; c.font = `${wt} ${z}px ${fam}`; while (c.measureText(txt).width > maxW && z > 6) { z -= 0.5; c.font = `${wt} ${z}px ${fam}`; } c.fillText(txt, x, y); };
          c.textAlign = 'left'; c.fillStyle = '#6fa8bd'; c.font = '600 10px "Rajdhani", sans-serif'; c.fillText('P R O M P T   C A C H E', bx + 10, by + 16);
          c.fillStyle = CY; c.font = '600 24px "Geist Mono", monospace'; const hitT = CA ? Math.round(HIT * 100) + '%' : '—'; c.fillText(hitT, bx + 10, by + 44); const hitW = c.measureText(hitT).width;
          if (CA) { c.fillStyle = GR; fitT('$' + (CA.saved || 0).toFixed(2) + ' saved', bx + 18 + hitW, by + 42, 170 - 28 - hitW, 14, 600, '"Geist Mono", monospace');
            c.fillStyle = '#9fb7c2'; fitT('writes 5m ' + (CA.w5mText || '0') + ' · 1h ' + (CA.w1hText || '0'), bx + 10, by + 62, 150, 10, 500, '"Geist Mono", monospace');
            kbar(c, bx + 10, by + 70, 150, [{ f: HIT, col: CY }, { f: WR, col: A }, { f: Math.max(0, 1 - HIT - WR), col: RD }]); }
          c.fillStyle = '#7d9aa6'; c.font = '500 9px "Geist Mono", monospace'; c.fillText(CA ? 'hit · write · miss · today' : 'no agent turns today', bx + 10, by + 87); } }

      // ---------- disk + agent blocks (filled by today's work) ----------
      c.save(); c.globalAlpha = 0.28; c.fillStyle = '#061019'; c.beginPath(); c.arc(X, Y, 140, 0, TAU); c.fill(); c.restore(); ring(140, '#1e4252', 2); for (let k = 0; k < 4; k++) { const a = t * 0.15 + k * 1.5708; arc(144, a, a + 0.22, hx(CY, 0.45), 1.5); }
      { const AG = D.agents, NA = Math.max(1, AG.length), bw = Math.max(10, Math.min(18, 160 / NA)), rot0 = t * 0.01; geo.agents = AG; geo.agRot = rot0;
        const hovA = this.hit && this.hit.kind === 'agent' ? this.hit.name : null;
        const rr = (x, y, ww, hh, r) => { c.beginPath(); c.moveTo(x + r, y); c.lineTo(x + ww - r, y); c.arcTo(x + ww, y, x + ww, y + r, r); c.lineTo(x + ww, y + hh - r); c.arcTo(x + ww, y + hh, x + ww - r, y + hh, r); c.lineTo(x + r, y + hh); c.arcTo(x, y + hh, x, y + hh - r, r); c.lineTo(x, y + r); c.arcTo(x, y, x + r, y, r); c.closePath(); };
        AG.forEach((g, i) => { if (i / NA >= rp(120) * 1.0001) return; const col = g.col, act = !!g.run, w = Math.max(0, Math.min(1, g.w || 0)), a = i * TAU / NA + rot0;
          c.save(); c.translate(X, Y); c.rotate(a); rr(-bw / 2, -136, bw, 34, 3); c.globalAlpha = 0.45; c.fillStyle = '#0d2a38'; c.fill(); c.globalAlpha = 1;
          const fw = act ? Math.max(0.2, Math.min(1, w + 0.04 * Math.sin(t * 2.5 + i))) : w, pul = act ? 0.75 + 0.25 * Math.sin(t * 4 + i) : 1;
          if (fw > 0) { const fh = 26 * fw; c.save(); if (act) { c.shadowColor = col; c.shadowBlur = 14 * pul; }
            const g2 = c.createLinearGradient(0, -106, 0, -132); g2.addColorStop(0, hx(col, act ? 0.95 : 0.5)); g2.addColorStop(1, hx(col, act ? 0.65 : 0.32)); c.fillStyle = g2;
            rr(-bw / 2 + 4, -106 - fh, bw - 8, fh, 2); c.fill(); if (act) { c.fillStyle = '#ffffff'; c.fillRect(-bw / 2 + 4, -106 - fh, bw - 8, 1.6); } c.restore(); }
          else { c.fillStyle = hx(col, 0.6); c.fillRect(-1.5, -110, 3, 4); }
          rr(-bw / 2, -136, bw, 34, 3); c.strokeStyle = hx(col, act ? 1 : (w >= 1 ? 0.6 : 0.4)); c.lineWidth = g.name === hovA ? 2 : 1; c.stroke(); c.restore(); }); }

      // ---------- sweeps + inner rings ----------
      { const a = t * 0.9; arc(64, a, a + 0.75, hx('#bff3ff', 0.8), 1.6); c.fillStyle = '#bff3ff'; c.beginPath(); c.arc(X + Math.cos(a + 0.75) * 64, Y + Math.sin(a + 0.75) * 64, 2.2, 0, TAU); c.fill();
        const b = -t * 0.7 + 2; arc(70, b, b + 0.55, hx(A, 0.75), 1.4); c.fillStyle = A; c.beginPath(); c.arc(X + Math.cos(b) * 70, Y + Math.sin(b) * 70, 2, 0, TAU); c.fill(); }
      ring(96, '#2a6b84', 1, [22, 3, 2, 3], t * 9); c.save(); c.globalAlpha = 0.8; ring(88, COL.ice, 2, [40, 16, 6, 16], -t * 14); c.restore();

      // ---------- swarm, gear, heartbeat ----------
      { const g = c.createRadialGradient(X, Y, 0, X, Y, 74), p = (D.runs.length ? 0.4 : 0.26) * (0.85 + 0.15 * Math.sin(t * 2.2)); g.addColorStop(0, hx('#ffffff', p)); g.addColorStop(0.22, hx('#d4f7ff', p)); g.addColorStop(0.5, hx(CY, 0.85 * p)); g.addColorStop(0.8, hx('#1a8fc0', 0.25 * p)); g.addColorStop(1, hx('#030507', 0)); c.fillStyle = g; c.beginPath(); c.arc(X, Y, 74, 0, TAU); c.fill(); }
      this.swarm(c, X, Y, 40, 84, dt * (D.runs.length ? 1 : 0.4), ringP, true);
      this.gear(c, X, Y, 34, t, 1, ign, R ? null : bt); this.heart(c, X, Y, t, 1, ign);

      // ---------- captions ----------
      if (lab > 0) { c.textAlign = 'center'; c.font = '600 10px "Rajdhani", sans-serif'; c.fillStyle = hx('#6fa8bd', lab);
        c.fillText(sp('backlog orbit') + '   ·   ' + sp(done + ' / ' + TK.length) + (TK.length ? '   ·   ' + sp('hover a ticket for links') : ''), X, 36);
        c.fillStyle = hx(COL.ice, lab); const e = D.counts.eps || 0; c.fillText(sp('core') + '   ·   ' + sp(D.runs.length ? D.runs.length + ' live' : 'idle') + '   ·   ' + sp((e < 10 ? e.toFixed(1) : Math.round(e)) + ' ev/s'), X, 790); }

      // ---------- HUD cards ----------
      if (lab > 0) {
        const box = (x, y, w, h, title) => { gbox(c, x, y, w, h, 10);
          c.strokeStyle = hx(CY, 0.5); c.beginPath(); c.moveTo(x + w - 26, y); c.lineTo(x + w - 6, y); c.stroke(); c.textAlign = 'left'; c.fillStyle = '#6fa8bd'; c.font = '600 10px "Rajdhani", sans-serif'; c.fillText(title, x + 10, y + 16); };
        const fitL = (txt, x, y, maxW) => { const f0 = c.font, m = /(\d+(?:\.\d+)?)px/.exec(f0); let z = m ? +m[1] : 9; while (c.measureText(txt).width > maxW && z > 6) { z -= 0.5; c.font = f0.replace(/\d+(?:\.\d+)?px/, z + 'px'); } c.fillText(txt, x, y); c.font = f0; };
        { const x = 718, y = 118; box(x, y, 170, 66, sp('model mix') + '   ·   ' + sp('today'));
          const mix = D.mix; kbar(c, x + 10, y + 26, 150, mix.map(m => ({ f: m.share, col: famCol(m.fam) })));
          c.font = '500 9px "Geist Mono", monospace'; let lx = x + 10; mix.slice(0, 3).forEach(m => { c.fillStyle = famCol(m.fam); const tx = m.fam + ' ' + Math.round(m.share * 100) + '%'; c.fillText(tx, lx, y + 46); lx += c.measureText(tx).width + 8; });
          c.fillStyle = '#7d9aa6'; fitL(mix.length ? (D.tokText || '') + (D.routedOff ? ' · ' + D.routedOff + ' routed off ' + (D.heavy || 'opus') : '') : 'no agent turns today', x + 10, y + 59, 150); }
        { const x = 718, y = 686, w = 170, B = D.burn || { rate: 0, spark: [], spent: 0, forecast: 0 }; box(x, y, w, 120, sp('burn') + '   ·   ' + sp('forecast'));
          c.fillStyle = '#ffffff'; c.font = '600 20px "Geist Mono", monospace'; const rt = '$' + (B.rate || 0).toFixed(2); c.fillText(rt, x + 10, y + 42); const rw = c.measureText(rt).width; c.fillStyle = '#7d9aa6'; c.font = '500 10px "Geist Mono", monospace'; c.fillText('/min now', x + 16 + rw, y + 42);
          const spk = (B.spark || []).slice(-30), smx = Math.max(0.01, ...spk); c.strokeStyle = hx(A, 0.9); c.lineWidth = 1.3; c.beginPath(); spk.forEach((v, i) => { const px = x + 10 + i * 5, py = y + 66 - (v / smx) * 16; i ? c.lineTo(px, py) : c.moveTo(px, py); }); if (spk.length > 1) c.stroke();
          const top = Math.max(B.ceiling || 0, B.forecast || 0, B.spent || 0, 0.01), spf = (B.spent || 0) / top, fcf = (B.forecast || 0) / top;
          kbar(c, x + 10, y + 79, 150, [{ f: spf, col: A }, { f: Math.max(0, fcf - spf), col: A, a: 0.35 }]);
          c.fillStyle = '#ffffff'; c.fillRect(x + 10 + 150 * fcf, y + 77, 1.5, 12);
          c.font = '500 9px "Geist Mono", monospace'; c.fillStyle = '#cfe4ec'; fitL('$' + (B.spent || 0).toFixed(2) + ' today → $' + (B.forecast || 0).toFixed(2) + ' by 23:59', x + 10, y + 100, 150);
          c.fillStyle = '#7d9aa6'; fitL(B.ceiling ? 'run ceilings $' + B.ceiling.toFixed(0) + ' · ' + Math.round((B.spent || 0) / B.ceiling * 100) + '%' : 'priced from logged turns', x + 10, y + 112, 150); }
        { const x = 12, y = 686, w = 172; box(x, y, w, 120, sp('plan limits'));
          const G3 = D.plan.slice(0, 3); if (!G3.length) { c.fillStyle = '#7d9aa6'; c.font = '500 10px "Geist Mono", monospace'; c.fillText('plan windows not available', x + 10, y + 60); }
          G3.forEach((g, i) => { const gx = x + 32 + i * 54, gy = y + 66, r = 20, a0 = Math.PI * 0.8, a1 = Math.PI * 2.2, warn = g.frac > (D.planAlert || 0.6) ? YE : [A, CY, PU][i];
            arc2(gx, gy, r, a0, a1, '#0f1d26', 4); c.save(); c.shadowColor = warn; c.shadowBlur = 6; arc2(gx, gy, r, a0, a0 + (a1 - a0) * Math.min(1, g.frac), warn, 4); c.restore();
            const pa = a0 + (a1 - a0) * (D.planPause || 0.95); c.strokeStyle = RD; c.lineWidth = 1.2; c.beginPath(); c.moveTo(gx + Math.cos(pa) * (r - 4), gy + Math.sin(pa) * (r - 4)); c.lineTo(gx + Math.cos(pa) * (r + 4), gy + Math.sin(pa) * (r + 4)); c.stroke();
            c.textAlign = 'center'; c.fillStyle = '#ffffff'; c.font = '600 11px "Geist Mono", monospace'; c.fillText(Math.round(g.frac * 100) + '%', gx, gy + 4); c.fillStyle = '#7d9aa6'; c.font = '500 9px "Geist Mono", monospace'; c.fillText(String(g.label).slice(0, 8), gx, gy + 30); });
          c.textAlign = 'left'; c.fillStyle = '#7d9aa6'; c.font = '500 9px "Geist Mono", monospace'; c.fillText(D.planNote || '', x + 10, y + 112); }
      }
      // faint corner telemetry
      const T = D.tele || {}; ftxt('SYS.REACTOR // 450.410', 200, 22, 0.22); ftxt('Δt ' + Math.round(1000 / Math.max(1, this.fps)) + 'ms · ' + Math.round(this.fps) + 'fps', 200, 34, 0.18);
      ftxt('BACKLOG ' + done + '/' + TK.length + (D.counts.waiting ? ' · ' + D.counts.waiting + ' NEED YOU' : ''), 610, 800, 0.2); ftxt('SSE ' + (T.sse || '—') + (T.lat != null ? ' · ' + T.lat + 'ms' : ''), 200, 800, 0.2);
      for (const [ax, lbl] of [[TOP, '000'], [0, '090'], [-TOP, '180'], [Math.PI, '270']]) { const r0 = 356; c.strokeStyle = hx('#6fa8bd', 0.3); c.lineWidth = 1; c.beginPath(); c.moveTo(X + Math.cos(ax) * r0, Y + Math.sin(ax) * r0); c.lineTo(X + Math.cos(ax) * (r0 + 10), Y + Math.sin(ax) * (r0 + 10)); c.stroke(); atxt(lbl, r0 + 20, ax, 0.32); }
      // hovered zone outline
      if (this.hit && this.hit.kind === 'zone') { const z = this.hit.z; c.save(); c.strokeStyle = hx('#e6fbff', 0.35); c.lineWidth = 1; c.setLineDash([2, 3]); c.beginPath(); c.arc(X, Y, z[0] + z[4], z[1], z[2]); c.stroke(); c.restore(); }
      if (D.brain && lab > 0) this.miniGlobe(c, t, dt, live, D.brain);
      c.restore();
      this.geo = geo;

      // ---------- boot: ignition flash + boot log, then gone ----------
      if (!this.reduce && bt < 3.6) { const cxs = ox + X * s, cys = oy + Y * s;
        if (bt < 1.1) { const u = bt / 1.1, g = c.createRadialGradient(cxs, cys, 0, cxs, cys, (30 + u * 260) * s); g.addColorStop(0, hx('#e6fbff', 0.55 * (1 - u))); g.addColorStop(1, hx(CY, 0)); c.fillStyle = g; c.beginPath(); c.arc(cxs, cys, (30 + u * 260) * s, 0, TAU); c.fill();
          c.strokeStyle = hx(COL.ice, 0.7 * (1 - u)); c.lineWidth = 1.5; c.beginPath(); c.arc(cxs, cys, (20 + u * 380) * s, 0, TAU); c.stroke(); }
        const LOG = D.boot && D.boot.length ? D.boot : ['INIT CORE ............ OK'], fo = bt > 2.8 ? 1 - (bt - 2.8) / 0.8 : 1;
        c.textAlign = 'left'; c.font = '500 10px "Geist Mono", monospace';
        LOG.forEach((l, i) => { const st = 0.15 + i * 0.32, n = Math.floor(Math.max(0, Math.min(1, (bt - st) / 0.28)) * l.length); if (n <= 0) return; c.fillStyle = hx(COL.ice, 0.75 * fo); c.fillText(l.slice(0, n), cxs - 120 * s, cys + (300 + i * 13) * s); }); }
      // scan line, top to bottom
      if (live || bt < 1.6) { const u = (!this.reduce && bt < 1.6) ? bt / 1.6 : (t / 7) % 1, y = u * H, g = c.createLinearGradient(0, y - 46, 0, y); g.addColorStop(0, hx(CY, 0)); g.addColorStop(1, hx(CY, 0.07));
        c.fillStyle = g; c.fillRect(0, y - 46, W, 46); c.fillStyle = hx(COL.ice, 0.35); c.fillRect(0, y, W, 1); }
    }
    miniGlobe(c, t, dt, live, B) {
      if (!this.GL) { this.GL = []; const n = 150, ga = Math.PI * (3 - Math.sqrt(5)); for (let i = 0; i < n; i++) { const y = 1 - (i / (n - 1)) * 2, r = Math.sqrt(1 - y * y), a = i * ga; this.GL.push({ x: Math.cos(a) * r, y: y, z: Math.sin(a) * r, k: i % 4, f: 0 }); }
        this.GE = []; for (let i = 0; i < n; i++) { let b = -1, bd = 9; for (let j = 0; j < n; j++) { if (j === i) continue; const p = this.GL[i], q = this.GL[j], d = (p.x - q.x) ** 2 + (p.y - q.y) ** 2 + (p.z - q.z) ** 2; if (d < bd) { bd = d; b = j; } } this.GE.push([i, b]); } }
      if (B.fire && B.fire !== this._fire) { const k = Math.min(6, (B.fire - (this._fire || B.fire)) || 1); for (let i = 0; i < k; i++) this.GL[(Math.random() * this.GL.length) | 0].f = 1; this._fire = B.fire; }
      const cx = 74, cy = 88, R = 46, a = t * 0.25, ca = Math.cos(a), sa = Math.sin(a), ct = Math.cos(0.35), st = Math.sin(0.35), cols = [COL.cy, COL.pu, COL.gr, COL.a];
      const P = this.GL.map(p => { const x = p.x * ca + p.z * sa, z0 = -p.x * sa + p.z * ca, y = p.y * ct - z0 * st, z = p.y * st + z0 * ct; return { x: cx + x * R, y: cy + y * R, z: z }; });
      gbox(c, 14, 14, 170, 146, 10);
      c.textAlign = 'left'; c.fillStyle = '#6fa8bd'; c.font = '600 10px "Rajdhani", sans-serif'; c.fillText('B R A I N   ·   ' + String(B.notes || 0).split('').join(' ') + '   N O T E S', 24, 30);
      c.strokeStyle = hx(COL.cy, 0.10); c.beginPath(); c.arc(cx, cy, R, 0, TAU); c.stroke();
      for (const [i, j] of this.GE) { const p = P[i], q = P[j]; c.strokeStyle = hx('#7fb3e6', 0.05 + 0.18 * ((p.z + q.z) / 2 + 1) / 2); c.beginPath(); c.moveTo(p.x, p.y); c.lineTo(q.x, q.y); c.stroke(); }
      this.GL.forEach((g, i) => { const p = P[i], d = (p.z + 1) / 2; g.f = Math.max(0, g.f - dt * 0.8); c.fillStyle = hx(cols[g.k], 0.25 + d * 0.65); c.beginPath(); c.arc(p.x, p.y, 0.8 + d + g.f * 3, 0, TAU); c.fill();
        if (g.f > 0) { c.strokeStyle = hx('#ffffff', g.f); c.beginPath(); c.arc(p.x, p.y, 4 + (1 - g.f) * 10, 0, TAU); c.stroke(); } });
      c.font = '500 9px "Geist Mono", monospace'; (B.lines || []).slice(0, 5).forEach((l, i) => { c.fillStyle = l[1] || '#9fb7c2'; c.fillText(String(l[0]).length > 10 ? String(l[0]).slice(0, 9) + '…' : String(l[0]), 128, 70 + i * 13 + (i ? 3 : 0)); });
    }
  }
  ReactorCore.FAM = FAM; ReactorCore.famCol = famCol; ReactorCore.COL = COL;
  window.ReactorCore = ReactorCore;
})();
