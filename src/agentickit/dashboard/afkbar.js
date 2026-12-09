/* v0.64.1 one header for every page — see afkbar.css. Loaded after the header markup.
   data-p on a bar control: 1 = always in the bar (+ new task) … 9 = first into "⋯" (default 6).
   .afk-opt in .afk-mid: page status that steps aside first (it is shown elsewhere on the page too).
   Nothing is moved: a control that doesn't fit is hidden in the bar and "⋯" lists a stand-in that clicks the real one,
   so ids, handlers and state updates keep working. */
(function () {
  const bar = document.querySelector('header.afkbar');
  if (!bar) return;
  const acts = bar.querySelector('.afk-acts'), nav = bar.querySelector('.afk-nav'), mid = bar.querySelector('.afk-mid');
  const GEAR = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg>';   // Lucide 'settings' (ISC)

  function markNav() {
    const here = (location.pathname.replace(/\/+$/, '') || '/');
    document.querySelectorAll('.afkbar .afk-nav a, .afk-menu a.np').forEach(a => {
      const on = ((a.getAttribute('href') || '').replace(/\/+$/, '') || '/') === here;
      a.classList.toggle('on', on); if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
  }

  // Settings: a gear on every page (the dashboard opens the window; the other pages go there)
  if (acts && !document.getElementById('btn-settings')) {
    const dash = typeof window.openSettings === 'function';
    const g = document.createElement(dash ? 'button' : 'a');
    g.id = 'btn-settings'; g.className = 'tb-btn tb sm afk-ic'; g.title = 'Settings'; g.setAttribute('aria-label', 'Settings'); g.dataset.p = '3'; g.innerHTML = GEAR;
    if (dash) { g.type = 'button'; g.onclick = () => window.openSettings(); } else g.href = '/#settings';
    acts.insertBefore(g, acts.querySelector('[data-p="1"]') || null);
  }
  const more = document.createElement('span'); more.className = 'afk-more'; more.hidden = true;
  more.innerHTML = '<button type="button" class="tb-btn tb sm afk-ic" aria-haspopup="menu" aria-expanded="false" title="more" aria-label="more">⋯</button>';
  const mbtn = more.firstChild;
  acts.insertBefore(more, document.getElementById('btn-settings') && acts.contains(document.getElementById('btn-settings')) ? document.getElementById('btn-settings') : (acts.querySelector('[data-p="1"]') || null));
  const menu = document.createElement('div'); menu.className = 'afk-menu'; menu.hidden = true; menu.setAttribute('role', 'menu');
  document.body.appendChild(menu);

  const visible = (e) => !e.hidden && !e.classList.contains('hidden') && getComputedStyle(e).display !== 'none';
  const over = () => bar.scrollWidth > bar.clientWidth + 1;
  const label = (e) => (e.getAttribute('aria-label') && e.classList.contains('afk-ic') ? e.getAttribute('aria-label') : (e.innerText || e.textContent || e.title || '').trim()) || e.title || '…';

  function standIn(e) {
    const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'menuitem');
    b.className = (e.className || '').replace(/\bafk-ic\b|\bhidden\b/g, '').trim(); b.textContent = label(e); if (e.title) b.title = e.title;
    if (e.disabled) b.disabled = true;
    b.onclick = () => { if (e.tagName === 'A' && e.href) location.href = e.href; else e.click(); setTimeout(schedule, 30); };
    return b;
  }
  function render(outActs, navOut) {
    menu.innerHTML = '';
    if (navOut) {
      const l = document.createElement('div'); l.className = 'afk-mlab'; l.textContent = 'pages'; menu.appendChild(l);
      nav.querySelectorAll('a').forEach(a => { const c = document.createElement('a'); c.className = 'np'; c.href = a.getAttribute('href'); c.textContent = a.textContent.trim(); menu.appendChild(c); });
      if (outActs.length) { const l2 = document.createElement('div'); l2.className = 'afk-mlab'; l2.textContent = 'actions'; menu.appendChild(l2); }
    }
    outActs.slice().reverse().forEach(e => menu.appendChild(standIn(e)));
  }

  let busy = false, t = 0;
  function fit() {
    if (busy) return; busy = true; obs.disconnect();
    try {
      bar.querySelectorAll('[data-afk-off]').forEach(e => e.removeAttribute('data-afk-off'));
      more.hidden = true;
      const outActs = []; let navOut = false;
      if (over() && mid) {
        for (const o of [...mid.querySelectorAll('.afk-opt')].sort((a, b) => (b.dataset.p || 6) - (a.dataset.p || 6))) { if (!over()) break; o.setAttribute('data-afk-off', ''); }
      }
      if (over()) {
        more.hidden = false;
        const cands = [...acts.children].filter(e => e !== more && e.dataset.p !== '1' && visible(e)).sort((a, b) => (b.dataset.p || 6) - (a.dataset.p || 6));
        for (const c of cands) { if (!over()) break; c.setAttribute('data-afk-off', ''); outActs.push(c); }
        if (over() && nav) { nav.setAttribute('data-afk-off', ''); navOut = true; }
        if (!outActs.length && !navOut) more.hidden = true;
      }
      render(outActs, navOut);
      if (menu.hidden === false && more.hidden) menu.hidden = true;
      markNav();
    } finally { busy = false; attach(); }
  }
  const obs = new MutationObserver((ms) => { if (ms.some(m => !(m.type === 'attributes' && m.attributeName === 'data-afk-off'))) schedule(); });
  function attach() { obs.observe(bar, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden', 'style', 'disabled'] }); }
  function schedule() { clearTimeout(t); t = setTimeout(fit, 16); }   // a timer, not a frame: also runs in a background tab
  new ResizeObserver(schedule).observe(bar);
  addEventListener('resize', schedule);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(schedule);
  if (window.AFK && AFK.ready) AFK.ready.then(() => setTimeout(schedule, 60));

  function place() { const r = mbtn.getBoundingClientRect(); menu.style.top = Math.round(r.bottom + 6) + 'px'; menu.style.right = Math.max(8, Math.round(innerWidth - r.right)) + 'px'; }
  function close() { menu.hidden = true; mbtn.setAttribute('aria-expanded', 'false'); }
  mbtn.addEventListener('click', (e) => { e.stopPropagation(); if (menu.hidden) { place(); menu.hidden = false; mbtn.setAttribute('aria-expanded', 'true'); const f = menu.querySelector('button, a'); if (f) f.focus(); } else close(); });
  document.addEventListener('click', (e) => { if (!menu.hidden && !e.target.closest('.afk-menu')) close(); });
  menu.addEventListener('click', (e) => { if (e.target.closest('button, a')) close(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !menu.hidden) { close(); mbtn.focus(); } });
  fit();
  window.AFKBAR = { fit: schedule };
})();
