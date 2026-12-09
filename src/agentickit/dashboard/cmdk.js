/* v0.65.2 ⌘K / Ctrl+K: one box to reach anything — pages, Settings tabs, tickets, panels and the bar's actions.
   Works on every page (dashboard, governance, data, brain, reactor). Actions press the real buttons, so nothing is
   duplicated and a button that is hidden in "⋯" or off-screen is still one keystroke away. A destructive action
   (stop all) asks for Enter a second time. Loaded after afkbar.js. */
(function () {
  if (window.AFKCMD) return;
  const onDash = typeof window.openSettings === 'function';
  const here = location.pathname.replace(/\/+$/, '') || '/';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const go = (url) => { location.href = url; };
  const click = (id) => { const e = document.getElementById(id); if (e) e.click(); };
  const live = (id) => { const e = document.getElementById(id); return !!e && !e.classList.contains('hidden') && !e.hidden; };

  let tabs = null, tickets = null;
  async function loadData() {
    if (!tabs) { try { const r = await fetch('/api/settings', { cache: 'no-store' }); if (r.ok) tabs = ((await r.json()).schema || {}).tabs || []; } catch (e) { tabs = []; } }
    if (!tickets) { try { const r = await fetch('/api/backlog', { cache: 'no-store' }); if (r.ok) { const d = await r.json(); tickets = (d.tickets || []).filter(t => t.status !== 'done'); } } catch (e) { tickets = []; } }
  }
  function items() {
    const out = [];
    const add = (group, label, run, hint, opts) => out.push({ group, label, run, hint: hint || '', ...(opts || {}) });
    // pages: whatever the bar links to (plugins add theirs)
    document.querySelectorAll('header.afkbar .afk-nav a, .afk-menu a.np').forEach(a => {
      const h = a.getAttribute('href'); if (!h || out.some(x => x.href === h)) return;
      const lbl = a.textContent.trim(); add('Pages', lbl.charAt(0) + lbl.slice(1).toLowerCase(), () => go(h), h === here ? 'you are here' : h, { href: h });
    });
    // actions: the real buttons, when they are there
    const A = [['btn-new-task', 'New task', 'n'], ['btn-resume', 'Resume the queue'], ['btn-pause', 'Pause the queue'], ['btn-automerge', 'Auto-merge on / off'],
      ['btn-autocont', 'Auto-continue on / off'], ['b-pause', 'Pause the queue'], ['b-resume', 'Resume the queue'], ['b-voice', 'Voice on / off'], ['b-sound', 'Sound on / off'],
      ['b-org', 'Agents (org chart)'], ['b-calm', 'Calm motion on / off'], ['b-full', 'Fullscreen'], ['b-sync', 'Sync the shared brain'], ['btn-fallback', 'Switch back from the fallback endpoint']];
    for (const [id, lbl] of A) if (live(id)) add('Actions', lbl, () => click(id));
    if (live('btn-kill')) add('Actions', 'Stop all runs', () => click('btn-kill'), 'pauses the queue and stops every run — asks first', { danger: true });
    if (document.getElementById('view-switch')) { add('Actions', 'Deck view', () => window.setView && setView('deck')); add('Actions', 'Calm view', () => window.setView && setView('calm')); }
    add('Actions', 'Light / dark', () => { const b = document.getElementById('btn-theme') || document.getElementById('b-theme'); if (b) b.click(); else { const l = !document.documentElement.classList.contains('light'); try { localStorage.setItem('af-theme', l ? 'light' : 'dark'); } catch (e) {} location.reload(); } });
    // panels (dashboard dock)
    if (typeof window.openDock === 'function') document.querySelectorAll('#dtabs .dtab').forEach(b => add('Panels', b.textContent.trim().replace(/^./, c => c.toUpperCase()), () => openDock(b.dataset.tab), 'panel'));
    else add('Panels', 'Needs you', () => go('/#needs'), 'on the dashboard');
    // Settings tabs
    for (const t of tabs || []) add('Settings', t.title, () => onDash ? openSettings(t.id) : go('/#settings/' + t.id), 'Settings');
    // tickets
    for (const t of tickets || []) add('Tickets', `${t.id} · ${t.title}`, () => onDash && window.openTicketModal ? openTicketModal(t) : go('/#ticket/' + t.id), t.status, { mono: true });
    return out;
  }
  function score(q, s) {   // all words in order-free substring match; earlier = better
    if (!q) return 1; s = s.toLowerCase(); let sc = 0;
    for (const w of q.toLowerCase().split(/\s+/).filter(Boolean)) { const i = s.indexOf(w); if (i < 0) return 0; sc += 10 - Math.min(9, i); }
    return sc;
  }

  const box = document.createElement('div'); box.id = 'cmdk'; box.hidden = true; box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', 'go to');
  box.innerHTML = '<div class="ck-card"><input id="ck-q" type="text" placeholder="Go to a page, ticket, Settings tab or action…" autocomplete="off" spellcheck="false" aria-controls="ck-list"><div id="ck-list" role="listbox"></div><div class="ck-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div></div>';
  document.body.appendChild(box);
  const q = box.querySelector('#ck-q'), list = box.querySelector('#ck-list');
  let all = [], shown = [], sel = 0, armed = null;
  function render() {
    const qq = q.value.trim();
    shown = all.map(x => ({ x, s: score(qq, x.label + ' ' + x.group + ' ' + (x.hint || '')) })).filter(o => o.s > 0)
      .sort((a, b) => b.s - a.s || 0).slice(0, qq ? 40 : 60).map(o => o.x);
    if (!qq) { const order = ['Actions', 'Pages', 'Panels', 'Settings', 'Tickets']; shown.sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group)); }
    sel = Math.min(sel, Math.max(0, shown.length - 1));
    let last = '';
    list.innerHTML = shown.length ? shown.map((x, i) => { const g = x.group !== last ? `<div class="ck-g">${esc(x.group)}</div>` : ''; last = x.group;
      return g + `<div class="ck-i${i === sel ? ' on' : ''}${x.danger ? ' danger' : ''}" role="option" aria-selected="${i === sel}" data-i="${i}"><span class="${x.mono ? 'ck-mono' : ''}">${esc(x.label)}</span><span class="ck-h">${esc(armed === x ? 'press Enter again to stop everything' : x.hint)}</span></div>`; }).join('')
      : '<div class="ck-none">nothing matches</div>';
    const on = list.querySelector('.ck-i.on'); if (on) on.scrollIntoView({ block: 'nearest' });
  }
  function run(x) {
    if (!x) return;
    if (x.danger && armed !== x) { armed = x; render(); return; }
    close(); setTimeout(() => x.run(), 0);
  }
  async function open() {
    if (!box.hidden) return;
    box.hidden = false; q.value = ''; sel = 0; armed = null; all = items(); render(); q.focus();
    await loadData(); if (!box.hidden) { all = items(); render(); }
  }
  function close() { box.hidden = true; armed = null; }
  q.addEventListener('input', () => { sel = 0; armed = null; render(); });
  q.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(shown.length - 1, sel + 1); armed = null; render(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); armed = null; render(); }
    else if (e.key === 'Enter') { e.preventDefault(); run(shown[sel]); }
    else if (e.key === 'Escape') { e.preventDefault(); close(); }
  });
  list.addEventListener('click', (e) => { const i = e.target.closest('.ck-i'); if (i) { sel = +i.dataset.i; run(shown[sel]); } });
  box.addEventListener('mousedown', (e) => { if (e.target === box) close(); });
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); box.hidden ? open() : close(); }
  }, true);

  // a search button in the bar (it steps into "⋯" first when space is short)
  const acts = document.querySelector('header.afkbar .afk-acts');
  if (acts && !document.getElementById('btn-cmdk')) {
    const b = document.createElement('button'); b.type = 'button'; b.id = 'btn-cmdk'; b.className = 'tb-btn tb sm afk-ic'; b.dataset.p = '8';
    const mac = /Mac|iPhone|iPad/.test(navigator.platform || '');
    b.title = `go to anything (${mac ? '⌘' : 'Ctrl+'}K)`; b.setAttribute('aria-label', 'go to anything');
    b.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>';
    b.onclick = open;
    const gear = document.getElementById('btn-settings'), more = acts.querySelector('.afk-more');
    acts.insertBefore(b, more || gear || acts.querySelector('[data-p="1"]') || null);
    if (window.AFKBAR) AFKBAR.fit();
  }
  // deep links from other pages: /#ticket/E1-T2 · /#settings/<tab> · /#needs
  if (onDash) {
    const h = decodeURIComponent(location.hash.slice(1));
    const m = h.match(/^(ticket|settings)\/(.+)$/);
    if (m || h === 'needs') {
      history.replaceState(null, '', location.pathname);
      setTimeout(async () => {
        if (h === 'needs' && window.openDock) openDock('needs');
        else if (m[1] === 'settings') openSettings(m[2]);
        else { await loadData(); const t = (tickets || []).find(x => x.id === m[2]); if (t && window.openTicketModal) openTicketModal(t); }
      }, 400);
    }
  }
  // motion: a headline number that changes rises into place once (reduced motion: no movement)
  const TICK = ['stat-needs', 'sp-pay', 'core-live', 'h-live', 'h-gates', 'h-cost', 'dkb-needs'];
  const tick = new MutationObserver((ms) => { for (const m of ms) { const el = m.target.nodeType === 3 ? m.target.parentElement : m.target; const t = el && el.closest('[id]'); if (t && TICK.includes(t.id)) { t.classList.remove('k-tick'); void t.offsetWidth; t.classList.add('k-tick'); } } });
  for (const id of TICK) { const el = document.getElementById(id); if (el) tick.observe(el, { childList: true, characterData: true, subtree: true }); }
  window.AFKCMD = { open, close };
})();
