/* afkLite brain web (v0.31) — the locked W1 design: the vault as a 3D cosmic web, drawn from /api/brain/graph.
 *
 *   const w = new BrainWeb(canvas, { mini, onSelect(node|null), onHover(node|null, ev) });
 *   w.setGraph({ nodes: [{ id, label, deg, group }], links: [[a, b, kind]] });
 *   w.setHot({ path: { op, agent, t } });   w.signal(path, op);   w.focus(id);   w.reset();
 *   w.setStyle('fibre' | 'fog' | 'weave');   w.setGlow(0..1);   w.setAuto(bool);   w.setCalm(bool);
 *
 * Folders are hubs; each note sits near its folder, nudged toward the notes it links to; every link is a bundle
 * of 3D bezier strands, brightest near its two notes. Drag rotates, wheel zooms, double-click resets, hovering a
 * note holds the rotation and lights its links; click flies the camera to it. Signals (light running along a link)
 * are only drawn for real reads / writes / searches the page hands in — nothing is invented.
 */
(function () {
  'use strict';
  const TAU = Math.PI * 2;
  const PAL = ['#5ce1ff', '#ffb547', '#86c9a6', '#c79bff', '#e8c97a', '#ff9cc7', '#7fb3e6', '#7d8a92', '#2dd4bf'];
  const SEM = [[/decision/, '#ffb547'], [/rule|system/, '#5ce1ff'], [/learn/, '#86c9a6'], [/^runs|\/runs/, '#7d8a92'], [/module|code/, '#c79bff'], [/brief|epic/, '#e8c97a'], [/shared/, '#2dd4bf']];
  const OPC = { READ: '#5ce1ff', WRITE: '#ffb547', SEARCH: '#c79bff' };
  let LT = false; // light theme: colours are darkened (ink on paper) and drawn normally instead of added as light
  function hx(h, a) { const v = parseInt(h.slice(1, 7), 16); let r = v >> 16, g = (v >> 8) & 255, b = v & 255; if (LT) { r = Math.round(r * 0.55); g = Math.round(g * 0.55); b = Math.round(b * 0.55); a *= 1.5; } return 'rgba(' + r + ',' + g + ',' + b + ',' + Math.max(0, Math.min(1, a)).toFixed(3) + ')'; }
  function hash(s) { let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; }
  function rng(seed) { let s = (seed % 2147483646) + 1; return () => { s = (s * 16807) % 2147483647; return s / 2147483647; }; }
  const groupOf = (id) => { const p = String(id).split('/'); return p.length > 2 ? p[0] + '/' + p[1] : p.length > 1 ? p[0] : 'root'; };

  class BrainWeb {
    constructor(cv, opts) {
      this.cv = cv; this.o = opts || {}; this.mini = !!this.o.mini;
      this.reduce = !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches); this.calm = this.reduce;
      this.st = 'fibre'; this.glow = 0.6; this.auto = !this.reduce; this.N = []; this.L = []; this.byId = new Map(); this.hot = {}; this.sig = []; this.fl = [];
      this.home = this.mini ? { yaw: 0.5, pitch: -0.28, dist: 1150, tx: 0, ty: 0, tz: 0 } : { yaw: 0.5, pitch: -0.28, dist: 1450, tx: 0, ty: 0, tz: 0 };
      this.cam = Object.assign({}, this.home); this.camT = Object.assign({}, this.home); this.hov = -1; this.sel = -1; this.last = performance.now(); this.t0 = this.last;
      const r0 = rng(7), g = () => { let u = 0; for (let i = 0; i < 4; i++) u += r0(); return u / 2 - 1; };
      this.D = []; for (let i = 0; i < (this.mini ? 260 : 900); i++) { const v = [g(), g(), g()], l = Math.hypot(v[0], v[1], v[2]) || 1, r = 250 + r0() * 1100; this.D.push([v[0] / l * r, v[1] / l * r, v[2] / l * r, r0()]); }
      const pos = (e) => { const r = cv.getBoundingClientRect(), k = r.width ? cv.clientWidth / r.width : 1; return [(e.clientX - r.left) * k, (e.clientY - r.top) * k]; };
      cv.addEventListener('pointerdown', (e) => { this.drag = { x: e.clientX, y: e.clientY, moved: false }; try { cv.setPointerCapture(e.pointerId); } catch (x) {} });
      cv.addEventListener('pointermove', (e) => { this.mouse = pos(e); this.lastEv = e;
        if (this.drag) { const dx = e.clientX - this.drag.x, dy = e.clientY - this.drag.y; if (Math.abs(dx) + Math.abs(dy) > 3) this.drag.moved = true; this.drag.x = e.clientX; this.drag.y = e.clientY;
          this.camT.yaw += dx * 0.006; this.camT.pitch = Math.max(-1.35, Math.min(1.35, this.camT.pitch + dy * 0.006)); } });
      cv.addEventListener('pointerup', () => { const d = this.drag; this.drag = null; if (d && !d.moved) { if (this.hov >= 0) this.focus(this.N[this.hov].id, true); else if (!this.mini && this.sel >= 0) { this.select(-1); } } });
      cv.addEventListener('pointerleave', () => { this.mouse = null; if (this.hov >= 0) { this.hov = -1; this.o.onHover && this.o.onHover(null); } });
      cv.addEventListener('wheel', (e) => { if (this.mini) return; e.preventDefault(); this.camT.dist = Math.max(160, Math.min(3200, this.camT.dist * (e.deltaY > 0 ? 1.12 : 1 / 1.12))); }, { passive: false });
      cv.addEventListener('dblclick', () => this.reset());
      this.loop = (now) => { this.raf = requestAnimationFrame(this.loop); this.frame(now); };
      this.raf = requestAnimationFrame(this.loop);
    }
    destroy() { cancelAnimationFrame(this.raf); }
    setStyle(s) { this.st = s; } setGlow(g) { this.glow = +g; } setAuto(b) { this.auto = !!b; } setCalm(b) { this.calm = !!b || this.reduce; }
    folders() { return (this.H || []).map((h, i) => ({ name: h.name, col: h.col, n: h.n, idx: i, id: h.id })); }
    colorOf(id) { const n = this.byId.get(id); return n ? n.col : PAL[0]; }

    setGraph(g) {
      const nodes = (g && g.nodes) || [], links = (g && g.links) || [];
      const key = nodes.map(n => n.id).join('|') + '#' + links.length; if (key === this.key) { nodes.forEach(n => { const o = this.byId.get(n.id); if (o) o.deg = n.deg; }); return; } this.key = key;
      const keepSel = this.sel >= 0 ? this.N[this.sel].id : null; const prev = this.byId || new Map(), first = !this.N || !this.N.length;
      // hubs: the busiest folders (up to 8); the rest share one "other" hub
      const cnt = {}; for (const n of nodes) { const gname = groupOf(n.id); cnt[gname] = (cnt[gname] || 0) + 1; }
      let groups = Object.keys(cnt).sort((a, b) => cnt[b] - cnt[a]); const maxH = this.mini ? 7 : 8; const other = groups.length > maxH ? groups.slice(maxH - 1) : [];
      if (other.length) groups = groups.slice(0, maxH - 1).concat(['other']);
      const gi = {}; groups.forEach((gname, i) => { gi[gname] = i; }); other.forEach(gname => { gi[gname] = groups.length - 1; });
      const used = new Set(); this.H = groups.map((gname, i) => { let col = null; for (const [re, c] of SEM) if (re.test(gname) && !used.has(c)) { col = c; break; } if (!col) col = PAL.find(c => !used.has(c)) || PAL[i % PAL.length]; used.add(col);
        return { name: gname === 'other' ? 'other folders' : gname, col, n: gname === 'other' ? other.reduce((a, x) => a + cnt[x], 0) : cnt[gname] }; });
      const H = this.H.length, R = this.mini ? 330 : 420, WX = this.mini ? 1 : 1.35, ga = Math.PI * (3 - Math.sqrt(5));   // v0.54.1: the full page spreads wider
      const N = this.H.map((h, i) => { const y = H > 1 ? 1 - (i / (H - 1)) * 2 : 0, rr = Math.sqrt(Math.max(0, 1 - y * y)), a = i * ga; h.id = '__hub:' + h.name;
        return { id: h.id, x: Math.cos(a) * rr * R * WX, y: y * R * 0.9, z: Math.sin(a) * rr * R, g: i, hub: true, path: h.name + '/', label: h.name, col: h.col, deg: 0 }; });
      for (const n of nodes) { const g2 = gi[groupOf(n.id)], h = N[g2], r = rng(hash(n.id)), gs = () => { let u = 0; for (let i = 0; i < 4; i++) u += r(); return u / 2 - 1; };
        const v = [gs(), gs(), gs()], l = Math.hypot(v[0], v[1], v[2]) || 1, rad = this.mini ? 90 + r() * 200 : 110 + r() * 240;
        N.push({ rk: N.length - H, id: n.id, x: h.x + v[0] / l * rad * WX, y: h.y + v[1] / l * rad * 0.85, z: h.z + v[2] / l * rad, g: g2, hub: false, path: n.id, label: n.label || String(n.id).split('/').pop(), col: h.col, deg: n.deg || 0, seed: r() }); }
      const idx = new Map(N.map((n, i) => [n.id, i])); N.forEach(n => { n.nb = []; n.kinds = {}; });
      const L = [], seen = new Set(), add = (a, b, kind) => { if (a === b || a == null || b == null) return; const k = a < b ? a + ':' + b : b + ':' + a; if (seen.has(k)) return; seen.add(k); L.push({ a, b, kind }); N[a].nb.push(b); N[b].nb.push(a); };
      const cross = {}; const real = [];
      for (const [a, b, kind] of links) { const ia = idx.get(a), ib = idx.get(b); if (ia == null || ib == null) continue; real.push([ia, ib, kind || 'link']); const ga2 = N[ia].g, gb = N[ib].g; if (ga2 !== gb) { const k = Math.min(ga2, gb) + ':' + Math.max(ga2, gb); cross[k] = (cross[k] || 0) + 1; } }
      // one relaxation pass: a note leans 25% toward the notes it links to, so related notes sit together
      const pull = N.map(n => [0, 0, 0, 0]); for (const [ia, ib] of real) { for (const [p, q] of [[ia, ib], [ib, ia]]) { const P = pull[p], Q = N[q]; P[0] += Q.x; P[1] += Q.y; P[2] += Q.z; P[3]++; } }
      N.forEach((n, i) => { const P = pull[i]; if (n.hub || !P[3]) return; n.x += (P[0] / P[3] - n.x) * 0.25; n.y += (P[1] / P[3] - n.y) * 0.25; n.z += (P[2] / P[3] - n.z) * 0.25; });
      for (const k of Object.keys(cross)) { const [a, b] = k.split(':').map(Number); add(a, b, 'hub'); }
      for (let i = H; i < N.length; i++) add(N[i].g, i, 'folder');
      for (const [ia, ib, kind] of real) { add(ia, ib, kind); N[ia].kinds[kind] = (N[ia].kinds[kind] || 0) + 1; N[ib].kinds[kind] = (N[ib].kinds[kind] || 0) + 1; }
      // strands: 3D bezier bundles
      const S = 18, heavy = L.length > 600, r2 = rng(99), gauss = () => { let u = 0; for (let i = 0; i < 4; i++) u += r2(); return u / 2 - 1; };
      for (const l of L) { const A = N[l.a], B = N[l.b], hubL = A.hub && B.hub, d = [B.x - A.x, B.y - A.y, B.z - A.z], len = Math.hypot(d[0], d[1], d[2]) || 1;
        const perp = () => { let v = [gauss(), gauss(), gauss()]; const k = (v[0] * d[0] + v[1] * d[1] + v[2] * d[2]) / (len * len); v = [v[0] - d[0] * k, v[1] - d[1] * k, v[2] - d[2] * k]; const m = Math.hypot(v[0], v[1], v[2]) || 1; return [v[0] / m, v[1] / m, v[2] / m]; };
        const p1 = perp(), p2 = perp(), bend = len * 0.22;
        const c1 = [A.x + d[0] * 0.33 + p1[0] * bend * (r2() - 0.5), A.y + d[1] * 0.33 + p1[1] * bend * (r2() - 0.5), A.z + d[2] * 0.33 + p1[2] * bend * (r2() - 0.5)];
        const c2 = [A.x + d[0] * 0.66 + p2[0] * bend * (r2() - 0.5), A.y + d[1] * 0.66 + p2[1] * bend * (r2() - 0.5), A.z + d[2] * 0.66 + p2[2] * bend * (r2() - 0.5)];
        const P = [[A.x, A.y, A.z], c1, c2, [B.x, B.y, B.z]], bez = (u, k) => { const v = 1 - u; return v * v * v * P[0][k] + 3 * v * v * u * P[1][k] + 3 * v * u * u * P[2][k] + u * u * u * P[3][k]; };
        l.core = new Float32Array(3 * (S + 1)); for (let q = 0; q <= S; q++) for (let k = 0; k < 3; k++) l.core[q * 3 + k] = bez(q / S, k);
        const nS = hubL ? (this.mini ? 8 : 16) : (heavy || this.mini ? 3 : (l.kind === 'folder' ? 5 : 7)), spread = (hubL ? 26 : 11) + len * 0.04; l.str = [];
        for (let s2 = 0; s2 < nS; s2++) { const o = perp(), amp = (r2() - 0.5) * 2 * spread, fr = 1.5 + r2() * 3, ph = r2() * TAU, arr = new Float32Array(3 * (S + 1));
          for (let q = 0; q <= S; q++) { const u = q / S, env = Math.sin(Math.PI * u) * (0.6 + 0.4 * Math.sin(u * fr * TAU + ph)); for (let k = 0; k < 3; k++) arr[q * 3 + k] = l.core[q * 3 + k] + o[k] * amp * env + (r2() - 0.5) * 3; }
          l.str.push(arr); }
        l.hubL = hubL; }
      // v0.37 stream-in: hubs first, then notes newest → oldest, each fading in while its links grow out of it.
      // A refresh only animates notes that are new since the last graph.
      { const t0 = performance.now(), nNotes = Math.max(1, N.length - H), step = Math.min(14, 1500 / nNotes);
        for (const n of N) { const o = prev.get(n.id); n.born = this.calm || this.reduce ? 0 : (!first && o) ? (o.born && o.born > t0 - 3000 ? o.born : 0) : n.hub ? t0 : t0 + (first ? 180 + n.rk * step : 0); } }
      this.N = N; this.L = L; this.byId = new Map(N.map(n => [n.id, n])); this.idx = idx; this.links = real.length;
      this.sel = keepSel != null && idx.has(keepSel) ? idx.get(keepSel) : -1; this.hov = -1;
    }
    setHot(h) { this.hot = h || {}; }
    signal(id, op) { const i = this.idx ? this.idx.get(id) : null; if (i == null || this.calm) return; const n = this.N[i];
      const cand = this.L.filter(l => l.a === i || l.b === i); if (!cand.length) return; const l = cand.find(x => x.kind === 'folder') || cand[0];
      this.sig.push({ l, u: 0, rev: l.a === i, col: OPC[op] || OPC.READ, to: i }); if (this.sig.length > 60) this.sig.shift(); n._sigAt = performance.now(); }
    select(i) { this.sel = i; if (this.o.onSelect) this.o.onSelect(i >= 0 ? this.N[i] : null); }
    focus(id, fromClick) { const i = this.idx ? this.idx.get(id) : null; if (i == null) return false; const n = this.N[i]; this.auto = false;
      if (!this.mini) { this.camT.tx = n.x; this.camT.ty = n.y; this.camT.tz = n.z; this.camT.dist = n.hub ? 760 : 380; }
      this.select(i); if (this.o.onAuto) this.o.onAuto(false); return true; }
    reset() { this.camT = Object.assign({}, this.home, { yaw: this.cam.yaw, pitch: this.home.pitch }); this.select(-1); }
    frame(now) {
      const cv = this.cv; if (!cv.isConnected) return; const dt = Math.min(0.05, (now - this.last) / 1000), t = (now - this.t0) / 1000; this.last = now;
      const d = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight; if (W < 40 || H < 40) return;
      if (this.calm && !this.dirtyCalm(now)) return;
      if (cv.width !== Math.round(W * d) || cv.height !== Math.round(H * d)) { cv.width = Math.round(W * d); cv.height = Math.round(H * d); }
      LT = this.o.light != null ? !!this.o.light : document.documentElement.classList.contains('light');
      const c = cv.getContext('2d'); c.setTransform(d, 0, 0, d, 0, 0); if (this.o.transparent) { c.clearRect(0, 0, W, H); } else { c.fillStyle = '#010204'; c.fillRect(0, 0, W, H); }
      const st = this.st, G = this.glow, cam = this.cam, ct = this.camT, k = this.calm ? 1 : Math.min(1, dt * 3.2);
      if (this.auto && !this.drag && !this.calm && this.hov < 0) ct.yaw += dt * (this.mini ? 0.08 : 0.06);
      for (const key of ['yaw', 'pitch', 'dist', 'tx', 'ty', 'tz']) cam[key] += (ct[key] - cam[key]) * k;
      const cyw = Math.cos(cam.yaw), syw = Math.sin(cam.yaw), cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch), F = (this.mini ? 0.9 : 0.68) * Math.min(W * 1.0, H * 1.6), CX = W / 2, CY = H / 2 + (this.mini ? 0 : 10);
      const proj = (x, y, z, out) => { x -= cam.tx; y -= cam.ty; z -= cam.tz; const x1 = x * cyw + z * syw, z1 = -x * syw + z * cyw, y1 = y * cp - z1 * sp, z2 = y * sp + z1 * cp, zz = z2 + cam.dist;
        if (zz < 25) return false; const f = F / zz; out[0] = CX + x1 * f; out[1] = CY + y1 * f; out[2] = f; out[3] = z2; return true; };
      const tmp = [0, 0, 0, 0];
      for (const p of this.D) if (proj(p[0], p[1], p[2], tmp)) { const a = Math.min(0.5, 0.12 + tmp[2] * 0.25) * (this.calm ? 0.7 : 0.5 + 0.5 * Math.sin(t * 0.7 + p[3] * 20)); c.fillStyle = (LT ? 'rgba(50,70,110,' : 'rgba(170,205,255,') + a.toFixed(3) + ')'; const s = Math.min(2, 0.5 + tmp[2] * 0.8); c.fillRect(tmp[0], tmp[1], s, s); }
      if (!this.N.length) { c.fillStyle = '#6fa8bd'; c.font = '500 12px "Geist Mono", monospace'; c.textAlign = 'center'; c.fillText(this.empty || 'loading the vault…', W / 2, H / 2); return; }
      const vis = (i) => { const b = this.N[i].born; if (!b) return 1; const v = (now - b) / 420; return v <= 0 ? 0 : v >= 1 ? 1 : v; };
      const growing = this.N.some(n => n.born && now - n.born < 900); this._growing = growing;
      const P = this.N.map((n, i) => { if (vis(i) <= 0) return null; const o = [0, 0, 0, 0]; return proj(n.x, n.y, n.z, o) ? o : null; });
      let best = -1, bd = (this.mini ? 12 : 18) ** 2; if (this.mouse && !this.drag) P.forEach((p, i) => { if (!p) return; const dd = (p[0] - this.mouse[0]) ** 2 + (p[1] - this.mouse[1]) ** 2; if (dd < bd) { bd = dd; best = i; } });
      if (best !== this.hov) { this.hov = best; if (this.o.onHover) this.o.onHover(best >= 0 ? this.N[best] : null, this.lastEv); }
      else if (best >= 0 && this.o.onMove) this.o.onMove(this.lastEv);
      const sel = this.sel, foc = best >= 0 ? best : sel, rel = new Set(); if (foc >= 0) { rel.add(foc); this.N[foc].nb.forEach(j => rel.add(j)); }
      const fogF = (z) => st === 'fog' ? Math.max(0.12, Math.min(1.35, 1.05 - z / 700)) : 1;
      c.save(); c.globalCompositeOperation = LT ? 'source-over' : 'lighter'; c.lineCap = 'round'; const pt = [0, 0, 0, 0];
      for (const l of this.L) { const pa = P[l.a], pb = P[l.b]; if (!pa || !pb) continue; const A = this.N[l.a], B = this.N[l.b];
        const gb = Math.max(A.born || 0, B.born || 0), gr = gb ? Math.max(0, Math.min(1, (now - gb) / 520)) : 1; if (gr <= 0) continue; const qmax = gr >= 1 ? 1e9 : Math.max(2, Math.ceil(gr * 18)) * 3 + 3;
        let m = fogF((pa[3] + pb[3]) / 2) * (l.kind === 'folder' ? 0.75 : 1) * Math.min(vis(l.a), vis(l.b)); const hot = foc >= 0 && (l.a === foc || l.b === foc); if (foc >= 0) m *= hot ? 2.2 : (rel.has(l.a) && rel.has(l.b) ? 0.5 : 0.12);
        const eA = ((A.hub ? 0.34 : 0.2) + (A.hub ? 0.36 : 0.16) * G) * m, eB = ((B.hub ? 0.34 : 0.2) + (B.hub ? 0.36 : 0.16) * G) * m, mid = (st === 'weave' ? 0.06 : 0.085) * m;
        const g = c.createLinearGradient(pa[0], pa[1], pb[0], pb[1]); g.addColorStop(0, hx(A.col, eA)); g.addColorStop(0.16 + 0.1 * (1 - G), hx(A.col, mid * 1.6)); g.addColorStop(0.5, (LT ? 'rgba(40,60,95,' : 'rgba(200,225,255,') + Math.max(0, Math.min(1, mid)).toFixed(3) + ')'); g.addColorStop(0.84 - 0.1 * (1 - G), hx(B.col, mid * 1.6)); g.addColorStop(1, hx(B.col, eB));
        c.strokeStyle = g; c.lineWidth = st === 'weave' ? 0.45 : 0.6; if (l.kind === 'mention') c.setLineDash([3, 4]);
        const strands = st === 'weave' ? l.str.slice(0, 3) : l.str;
        for (const arr of strands) { c.beginPath(); let started = false; for (let q = 0; q < arr.length && q < qmax; q += 3) { if (!proj(arr[q], arr[q + 1], arr[q + 2], pt)) { started = false; continue; } if (started) c.lineTo(pt[0], pt[1]); else { c.moveTo(pt[0], pt[1]); started = true; } } c.stroke(); }
        if (l.kind === 'mention') c.setLineDash([]);
        if (st === 'weave' || hot) { const g2 = c.createLinearGradient(pa[0], pa[1], pb[0], pb[1]); g2.addColorStop(0, hx(A.col, eA * 1.5)); g2.addColorStop(0.5, hx(l.kind === 'ticket' ? '#ffb547' : A.col, 0.28 * m)); g2.addColorStop(1, hx(B.col, eB * 1.5));
          c.strokeStyle = g2; c.lineWidth = Math.max(0.8, 1.6 * (pa[2] + pb[2]) / 2); c.beginPath(); let started = false; const arr = l.core; for (let q = 0; q < arr.length; q += 3) { if (!proj(arr[q], arr[q + 1], arr[q + 2], pt)) { started = false; continue; } if (started) c.lineTo(pt[0], pt[1]); else { c.moveTo(pt[0], pt[1]); started = true; } } c.stroke(); } }
      // signals: real brain access, travelling along a link into the note
      for (const s of this.sig) { s.u += dt * 0.5; const arr = s.l.core, n = arr.length / 3 - 1;
        for (let q = 0; q < 10; q++) { const u = Math.max(0, Math.min(1, s.u - q * 0.018)), uu = s.rev ? 1 - u : u, fi = uu * n, i0 = Math.floor(fi), i1 = Math.min(n, i0 + 1), fr = fi - i0;
          const x = arr[i0 * 3] + (arr[i1 * 3] - arr[i0 * 3]) * fr, y = arr[i0 * 3 + 1] + (arr[i1 * 3 + 1] - arr[i0 * 3 + 1]) * fr, z = arr[i0 * 3 + 2] + (arr[i1 * 3 + 2] - arr[i0 * 3 + 2]) * fr;
          if (!proj(x, y, z, pt)) continue; c.fillStyle = q ? hx(s.col, (1 - q / 10) * 0.7) : (LT ? 'rgba(14,20,28,0.95)' : 'rgba(255,255,255,0.95)'); c.beginPath(); c.arc(pt[0], pt[1], Math.max(0.8, (q ? 2.2 - q * 0.15 : 2.8) * Math.min(2, pt[2])), 0, TAU); c.fill(); }
        if (s.u >= 1 && !s.done) { s.done = true; this.fl.push({ i: s.to, life: 1, col: s.col }); } }
      this.sig = this.sig.filter(s => !s.done);
      const order = P.map((p, i) => i).filter(i => P[i]).sort((a, b) => P[b][3] - P[a][3]);
      for (const i of order) { const n = this.N[i], p = P[i], f = p[2], va = vis(i); let m = fogF(p[3]) * va; if (foc >= 0 && !rel.has(i)) m *= 0.3;
        const fl = this.fl.find(x => x.i === i), boost = fl ? fl.life : 0, R = (n.hub ? 34 + 46 * G : 9 + 12 * G) * f * (1 + boost * 0.6) * (va < 1 ? 0.35 + 0.65 * (1 - (1 - va) * (1 - va)) + (1 - va) * 0.5 : 1);
        const g = c.createRadialGradient(p[0], p[1], 0, p[0], p[1], R); g.addColorStop(0, (LT ? 'rgba(18,26,36,' : 'rgba(245,252,255,') + ((n.hub ? 0.9 : 0.75) * m).toFixed(3) + ')'); g.addColorStop(0.18, hx(n.col, (n.hub ? 0.5 : 0.4) * m)); g.addColorStop(0.5, hx(n.col, 0.1 * m * (0.5 + G))); g.addColorStop(1, hx(n.col, 0));
        c.fillStyle = g; c.beginPath(); c.arc(p[0], p[1], R, 0, TAU); c.fill();
        c.fillStyle = (LT ? 'rgba(14,20,28,' + (0.85 * m).toFixed(3) + ')' : hx('#ffffff', 0.9 * m)); c.beginPath(); c.arc(p[0], p[1], Math.max(0.8, (n.hub ? 5 : 2) * f), 0, TAU); c.fill();
        const h = this.hot[n.id]; if (h && !(foc >= 0 && !rel.has(i))) { const ph = this.calm ? 0.4 : ((t / 1.6) + (n.seed || 0)) % 1; c.strokeStyle = hx(OPC[h.op] || OPC.READ, (1 - ph) * 0.8); c.lineWidth = 1.2; c.beginPath(); c.arc(p[0], p[1], (4 + ph * 12) * Math.max(0.7, f), 0, TAU); c.stroke(); } }
      for (const x of this.fl) x.life -= dt * 0.9; this.fl = this.fl.filter(x => x.life > 0);
      c.restore();
      this.cv.style.cursor = this.drag ? 'grabbing' : (best >= 0 ? 'pointer' : 'grab');
      c.textAlign = 'center';
      for (const i of order) { if (vis(i) < 0.6) continue; const n = this.N[i], p = P[i], show = (n.hub && !this.mini) || i === best || (rel.has(i) && !this.mini) || i === sel || (!this.mini && p[2] > 1.25); if (!show) continue;
        if (n.hub) { c.font = '700 ' + Math.round(Math.max(11, Math.min(18, 14 * p[2]))) + 'px "Rajdhani", sans-serif'; c.fillStyle = hx(n.col, 0.95); c.fillText(n.label.toUpperCase().split('').join(' '), p[0], p[1] + 22 + 30 * p[2]); }
        else { c.font = '500 ' + Math.round(Math.max(10, Math.min(13, 9 * p[2]))) + 'px "Geist Mono", monospace'; c.fillStyle = i === best || i === sel ? (LT ? '#0d1218' : '#ffffff') : (LT ? 'rgba(28,38,50,0.82)' : 'rgba(207,228,236,0.72)'); const lb = n.label.length > 32 ? n.label.slice(0, 31) + '…' : n.label; c.fillText(lb, p[0], p[1] - 10 - 6 * p[2]); } }
      if (sel >= 0 && P[sel]) { const p = P[sel]; c.strokeStyle = (LT ? 'rgba(20,30,40,0.7)' : 'rgba(230,251,255,0.7)'); c.setLineDash([3, 4]); c.lineWidth = 1; c.beginPath(); c.arc(p[0], p[1], (this.N[sel].hub ? 26 : 12) * Math.max(0.8, p[2]), t * 0.6, t * 0.6 + TAU); c.stroke(); c.setLineDash([]); }
      if (best >= 0 && P[best]) { const p = P[best], n = this.N[best]; c.strokeStyle = hx(n.col, 0.9); c.lineWidth = 1.2; c.beginPath(); c.arc(p[0], p[1], (n.hub ? 22 : 9) * Math.max(0.8, p[2]), 0, TAU); c.stroke();
        if (!this.mini) { c.font = '500 10px "Geist Mono", monospace'; c.fillStyle = LT ? '#4a5866' : '#9fb7c2'; c.fillText((n.hub ? n.nb.length + ' notes' : (n.nb.length - 1) + ' links') + ' · click to open', p[0], p[1] + (n.hub ? 40 : 18) + 20 * p[2]); } }
      this._drawnAt = now;
    }
    dirtyCalm(now) { // calm: redraw on interaction, camera motion or a signal; otherwise twice a second
      const moving = this._growing || this.drag || this.mouse || this.sig.length || this.fl.length || Math.abs(this.camT.dist - this.cam.dist) > 1 || Math.abs(this.camT.yaw - this.cam.yaw) > 0.001 || Math.abs(this.camT.tx - this.cam.tx) > 0.5;
      return moving || !this._drawnAt || now - this._drawnAt > 500; }
  }
  BrainWeb.groupOf = groupOf; BrainWeb.OPC = OPC;
  window.BrainWeb = BrainWeb;
})();
