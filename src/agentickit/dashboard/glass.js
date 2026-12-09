// v0.35 glass background: one blob per brain folder colour, drifting; Glass.react(paths) brightens the blob of a
// folder an agent is reading (same folder → colour rule as the brain web, web3d.js SEM). No deps, no network.
(function () {
  const SEM = [[/decision/, 'decisions'], [/rule|system/, 'rules'], [/learn/, 'learnings'], [/^runs|\/runs/, 'runs'], [/module|code|architect/, 'modules'], [/brief|epic/, 'briefs'], [/shared/, 'shared']];
  const FOLDERS = ['rules', 'modules', 'decisions', 'shared', 'briefs', 'learnings', 'runs'];
  const hot = {};   // folder -> ms it was last read
  function folderOf(path) { const p = String(path || '').toLowerCase(); for (const [rx, f] of SEM) if (rx.test(p)) return f; return ''; }
  function mount() {
    if (document.getElementById('glass-bg')) return;
    const bg = document.createElement('div'); bg.id = 'glass-bg'; bg.setAttribute('aria-hidden', 'true');
    for (const f of FOLDERS) { const i = document.createElement('i'); i.dataset.f = f; bg.appendChild(i); }
    document.body.prepend(bg);
  }
  function paint() {
    const now = Date.now();
    document.querySelectorAll('#glass-bg i').forEach(i => i.classList.toggle('on', (now - (hot[i.dataset.f] || 0)) < 90000));
  }
  // paths: brain note paths (strings) or access rows ({path, t}) — reads in the last 90 s light their folder's blob
  function react(rows) {
    const now = Date.now();
    for (const r of rows || []) {
      const path = typeof r === 'string' ? r : (r && r.path) || '';
      const t = (r && r.t) ? new Date(r.t).getTime() : now;
      if (!path || now - t > 90000) continue;
      const f = folderOf(path); if (f) hot[f] = Math.max(hot[f] || 0, t);
    }
    paint();
  }
  window.Glass = { mount, react, folderOf, FOLDERS };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
  setInterval(paint, 15000);
})();
