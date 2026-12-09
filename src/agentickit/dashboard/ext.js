/* afkLite v0.62.1 — how a dashboard page lets plugins in (loaded first on every page).
 *
 *   AFK.on(name, fn)        a plugin hooks in; fn's return value is used by html() / first()
 *   AFK.emit(name, ...a)    core calls every hook (errors are logged, never break the page)
 *   AFK.html(name, ...a)    core inserts what the hooks return (strings joined)
 *   AFK.first(name, ...a)   the first hook result that is not undefined
 *   AFK.ready               a promise: every ON plugin's scripts for this page have run
 *
 * Hook names core emits: settings.html (tab) · settings.after (tab, pane) · newticket.modes · newticket.mode (mode) ·
 * newticket.submit (mode, ctx) · brain.toolbar (status) · plugins.ready
 * A page with no plugins behaves exactly as before; AFKID below is the stand-in the identity plugin replaces. */
(function () {
  const H = {};
  const AFK = window.AFK = window.AFK || {};
  AFK.on = (n, f) => { (H[n] = H[n] || []).push(f); };
  AFK.emit = (n, ...a) => (H[n] || []).map(f => { try { return f(...a); } catch (e) { console.warn('[plugin]', n, e); return undefined; } });
  AFK.html = (n, ...a) => AFK.emit(n, ...a).filter(x => typeof x === 'string').join('');
  AFK.first = (n, ...a) => AFK.emit(n, ...a).find(x => x !== undefined);
  AFK.has = (n) => !!(H[n] && H[n].length);
  const page = document.currentScript && document.currentScript.dataset.page || 'index';
  AFK.ready = (async () => {
    let d; try { const r = await fetch('/api/plugins/ui?page=' + page, { cache: 'no-store' }); if (!r.ok) return; d = await r.json(); } catch (e) { return; }
    for (const href of d.css || []) { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; document.head.appendChild(l); }
    for (const src of d.js || []) {
      await new Promise(res => { const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = res; document.head.appendChild(s); });
    }
    AFK.emit('plugins.ready');
  })();
  // without the named-approvers plugin: decisions are plain POSTs and nobody signs in
  window.AFKID = window.AFKID || {
    me: null, enabled: false, people: [], boot() {}, paint() {}, async ask() { return null; }, async load() { return {}; },
    post: (url, body, method) => fetch(url, { method: method || 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }),
  };
})();
