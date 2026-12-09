/* v0.72 docs → plan (plugin): the dashboard's setup card and Settings → Project docs.
   Add docs (drop, pick or a path) → draft a plan → read the report, untick → add to BACKLOG.md. */
(function () {
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const kb = n => n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' kB';
  const LS = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }, set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} } };
  let S = null, timer = null, off = new Set(), noteOpen = false, busy = '', queueOn = false;
  const post = async (url, body) => {
    const r = await AFKID.post(url, body || {});
    let d = {}; try { d = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error(d.detail || ('HTTP ' + r.status));
    return d;
  };
  const toast = (m, k) => { if (window.toast) window.toast(m, k); else console.log('[setup]', m); };

  function md(t) {   // the report: headings, lists, paragraphs, `code`, **bold** — nothing else is rendered
    const inl = s => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
    let out = '', list = false, tab = false;
    for (const raw of String(t || '').split(/\r?\n/)) {
      const l = raw.trimEnd();
      const h = l.match(/^(#{1,4})\s+(.*)$/), li = l.match(/^\s*[-*]\s+(.*)$/), row = /^\s*\|.*\|\s*$/.test(l);
      if (!li && list) { out += '</ul>'; list = false; }
      if (!row && tab) { out += '</table>'; tab = false; }
      if (row) {   // a markdown table: header, rule, rows
        if (/^\s*\|[\s:|-]+\|\s*$/.test(l)) continue;
        const cells = l.trim().slice(1, -1).split('|').map(c => inl(c.trim()));
        out += (tab ? '' : '<table class="pd-tab">') + '<tr>' + cells.map(c => `<td>${c}</td>`).join('') + '</tr>'; tab = true; continue;
      }
      if (h) out += `<h3>${inl(h[2])}</h3>`;
      else if (li) { if (!list) { out += '<ul>'; list = true; } out += `<li>${inl(li[1])}</li>`; }
      else if (l.trim()) out += `<p>${inl(l)}</p>`;
    }
    return out + (list ? '</ul>' : '') + (tab ? '</table>' : '');
  }

  function docsHTML(d) {
    const rows = (d.docs || []).map(x => {
      const seg = x.where === 'repo' ? `<span class="pd-seg"><button class="on" disabled>use in place</button></span>`
        : `<span class="pd-seg"><button data-where="docs" data-p="${esc(x.path)}" class="${x.where === 'docs' ? 'on' : ''}">commit to docs/</button><button data-where="private" data-p="${esc(x.path)}" class="${x.where === 'private' ? 'on' : ''}">keep private</button></span>`;
      return `<div class="pd-row"><span class="n" title="${esc(x.path)}">${esc(x.name)}<span class="pd-pill">${esc(x.kind || '')} · ${kb(x.size || 0)}</span></span>
        <span class="o" title="${esc(x.origin || '')}">${esc(x.where === 'repo' ? x.path : x.origin === 'upload' ? 'upload → ' + x.path : x.path)}</span>${seg}
        <button class="x" data-rm="${esc(x.path)}" title="remove from the list">✕</button></div>`;
    }).join('');
    const found = (d.found || []).map(x => `<div class="pd-row"><span class="n">${esc(x.name)}<span class="pd-pill">${esc(x.kind)} · ${kb(x.size || 0)}</span></span>
        <span class="o">found in the repo</span><span class="pd-seg"><button class="on" disabled>use in place</button></span><span></span></div>`).join('');
    const n = (d.docs || []).length + (d.found || []).length;
    return `<div class="pd-drop" data-drop><b>Drop files or a folder here</b><span>BRD, PRD, TRD, specs, notes · ${esc((d.types || []).map(t => t.slice(1)).filter(t => ['md', 'txt', 'pdf', 'docx', 'pptx'].includes(t)).join(', '))} and more · up to ${d.max_mb || 25} MB each · or click to pick</span>
      <input type="file" multiple hidden data-pick></div>
      <div class="pd-path"><label>or a path on this PC</label><input data-path placeholder="D:\\work\\specs  or  ~/projects/shop/docs" spellcheck="false"><button class="tb-btn" data-addpath>add</button></div>
      ${n ? `<div class="pd-list"><div class="hl2" style="margin:8px 0 2px">${n} document${n === 1 ? '' : 's'}</div>${rows}${found}</div>
      <div class="pd-hint">commit to docs/ — copied into the repo, agents always find it, versioned with the code · keep private — copied into .agentickit/docs (never committed)</div>` : ''}`;
  }

  function cardHTML() {
    const d = S || {}, st = d.draft || {};
    if (st.state === 'drafting') {
      const pr = (st.progress || []).slice(-4);
      const secs = Math.max(0, Math.round(Date.now() / 1000 - (st.started_at || Date.now() / 1000)));
      return `<div class="d1sh"><span class="t">00 · drafting a plan from ${st.docs || ''} document${st.docs === 1 ? '' : 's'}</span><span class="note">${Math.floor(secs / 60)} min ${secs % 60} s</span><button class="tb-btn ghost" data-stop>stop</button></div>
        <div class="pd-bar"><i></i></div><div class="pd-prog">${pr.map((x, i) => i === pr.length - 1 ? `<b>${esc(x)}…</b>` : esc(x)).join(' · ') || 'starting…'}</div>`;
    }
    if (st.state === 'ready') return reviewHTML(st);
    if (st.state === 'applied' && st.applied && LS.get('afk-setup-seen') !== String(st.applied_at)) {
      const a = st.applied;
      return `<div class="d1sh"><span class="t">00 · set up from your docs</span><button class="tb-btn ghost" data-seen style="margin-left:auto">close</button></div>
        <div class="pd-done">✓ added ${a.added} ticket${a.added === 1 ? '' : 's'} to BACKLOG.md (${a.todo} todo · ${a.done} done)${a.files && a.files.length ? ' · wrote ' + esc(a.files.join(', ')) : ''}${a.commit ? ' · commit ' + esc(a.commit) : ''}</div>
        ${a.questions ? `<div class="pd-hint">${a.questions} question${a.questions === 1 ? '' : 's'} in NEEDS YOU — the tickets they hold up start once you answer.</div>` : ''}
        ${st.suggested_test ? `<div class="pd-hint">Your docs name a test command: <code>${esc(st.suggested_test)}</code> — set it in Settings → Checks &amp; security → pre-merge checks.</div>` : ''}`;
    }
    return `<div class="d1sh"><span class="t">00 · set up from your docs</span><span class="pd-sub">the kit reads them, writes a plan, and adds nothing until you say so</span></div>
      ${docsHTML(d)}${st.state === 'failed' ? `<div class="pd-err">The last draft failed: ${esc(st.error || 'unknown')}</div>` : ''}
      <div class="pd-foot"><button class="tb-btn primary" data-draft ${(d.docs || []).length + (d.found || []).length ? '' : 'disabled'}>read them and draft a plan</button>
        ${st.backlog_tickets ? '' : `<button class="tb-btn ghost" data-skip>skip — I'll write tickets myself</button>`}
        <span class="pd-hint">one Claude Code session · roughly $0.40–1.50 · ${st.backlog_tickets ? 'adds only what your ' + st.backlog_tickets + ' tickets miss' : 'nothing in BACKLOG.md changes yet'}</span></div>`;
  }

  function reviewHTML(st) {
    const p = st.plan || {}, tk = p.tickets || [];
    const qT = new Set((p.questions || []).flatMap(q => q.tickets || []));
    const left = tk.filter(t => !off.has(t.id)).length, done = tk.filter(t => String(t.status).toLowerCase() === 'done').length;
    const eps = (p.epics || []).map(e => {
      const ts = tk.filter(t => t.epic === e.id);
      if (!ts.length) return '';
      return `<div class="pd-ep">${esc(e.id)} — ${esc(e.name)} <span>· ${esc(e.source || '')}</span></div>` + ts.map(t => `<label class="pd-tk ${off.has(t.id) ? 'off' : ''}">
        <input type="checkbox" data-tk="${esc(t.id)}" ${off.has(t.id) ? '' : 'checked'}><span class="id">${esc(t.id)}</span>
        <span><span class="t">${esc(t.title)}</span><span class="pd-pill">${String(t.status).toLowerCase() === 'done' ? 'done' : esc(t.pri || 'P1')}</span>${qT.has(t.id) ? ' <span class="pd-warn">· waits on a question</span>' : ''}
        <span class="s">${esc(t.source || '')}</span></span></label>`).join('');
    }).join('');
    return `<div class="d1sh"><span class="t">plan from your docs</span><span class="pd-sub">read it, untick anything wrong, then add</span><span class="note">.agentickit/bootstrap/report.md · $${Number(st.cost || 0).toFixed(2)}</span></div>
      ${(st.outside_changes || []).length ? `<div class="pd-err">The session changed files outside its folder: ${esc(st.outside_changes.slice(0, 6).join(', '))} — check them before you add.</div>` : ''}
      <div class="pd-grid"><div class="pd-rep">${md(st.report) || '<p>(no report)</p>'}
        ${(p.questions || []).length ? `<h3 class="pd-warn">Questions for you · ${p.questions.length}</h3>` + p.questions.map(q => `<div class="pd-q">${esc(q.text)}<span class="pd-hint" style="display:block;margin:2px 0 0">${esc(q.source || '')}${(q.tickets || []).length ? ' · holds up ' + esc(q.tickets.join(', ')) : ''}</span></div>`).join('') : ''}</div>
        <div><div class="d1sh" style="margin:0"><span class="t">${tk.length} tickets · ${(p.epics || []).length} epics</span><span class="note">${tk.length - done} todo · ${done} done</span></div>${eps}</div></div>
      ${noteOpen ? `<div style="margin-top:12px"><textarea class="pd-note" data-note placeholder="What should change? e.g. split E2 into web and admin; Apple Pay is phase 2"></textarea></div>` : ''}
      <div class="pd-foot"><button class="tb-btn primary" data-apply ${left ? '' : 'disabled'}>add ${left} ticket${left === 1 ? '' : 's'} to BACKLOG.md</button>
        <label class="pd-hint" style="margin:0;display:inline-flex;gap:6px;align-items:center;cursor:pointer"><input type="checkbox" data-queue ${queueOn ? 'checked' : ''}> also queue them for auto-continue</label>
        <button class="tb-btn" data-revise>${noteOpen ? 'draft again with this note' : 'revise with a note…'}</button><button class="tb-btn ghost" data-discard>discard</button>
        <span class="pd-hint">existing tickets are never changed · questions go to NEEDS YOU</span></div>`;
  }

  async function load() {
    try { const r = await fetch('/api/setup', { cache: 'no-store' }); if (!r.ok) return; S = await r.json(); } catch (e) { return; }
    paint();
    clearTimeout(timer);
    if ((S.draft || {}).state === 'drafting') timer = setTimeout(load, 2000);
  }

  function wanted() {
    const st = (S && S.draft) || {};
    if (['drafting', 'ready', 'failed'].includes(st.state)) return true;
    if (st.state === 'applied') return LS.get('afk-setup-seen') !== String(st.applied_at);
    return !st.backlog_tickets && LS.get('afk-setup-skip') !== '1';
  }

  function paint() {
    let el = document.getElementById('sec-setup');
    const calm = document.getElementById('calmv');
    const inCalm = !!(calm && calm.offsetParent !== null);           // calm view (the phone's default): top of it
    const anchor = inCalm ? calm.firstElementChild : document.getElementById('sec-fleet');
    if (!wanted() || !anchor) { if (el) el.remove(); return; }
    if (el && el.nextElementSibling !== anchor) { el.remove(); el = null; }
    if (!el) { anchor.insertAdjacentHTML('beforebegin', `<section class="d1p" id="sec-setup" data-card${inCalm ? ' style="margin:0 0 18px"' : ''}></section>`); el = document.getElementById('sec-setup'); wire(el); }
    const note = el.querySelector('[data-note]'); const keep = note ? note.value : '';
    el.innerHTML = cardHTML();
    const n2 = el.querySelector('[data-note]'); if (n2 && keep) n2.value = keep;
    paintSettings();
  }

  async function addFiles(files, scope) {
    const list = [...files];
    for (const f of list) {
      if (f.size > 25 * 1048576) { toast(`${f.name}: over 25 MB`, 'err'); continue; }
      const data = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(String(r.result).split(',')[1] || ''); r.onerror = rej; r.readAsDataURL(f); });
      try { S = Object.assign(S || {}, await post('/api/setup/docs/upload', { name: f.name, data, where: 'docs' })); } catch (e) { toast(e.message, 'err'); }
    }
    await load();
  }

  function wire(root) {
    root.addEventListener('click', async ev => {
      const b = ev.target.closest('button, [data-drop], label.pd-tk');
      if (!b || busy) return;
      try {
        if (b.matches('[data-drop]')) { if (!ev.target.closest('input')) b.querySelector('[data-pick]').click(); return; }
        if (b.dataset.where) { busy = 'w'; await post('/api/setup/docs/where', { path: b.dataset.p, where: b.dataset.where }); }
        else if (b.dataset.rm) { busy = 'r'; await post('/api/setup/docs/remove', { path: b.dataset.rm }); }
        else if (b.matches('[data-addpath]')) {
          const i = root.querySelector('[data-path]'); if (!i.value.trim()) return;
          busy = 'p'; const d = await post('/api/setup/docs/path', { path: i.value.trim(), where: 'docs' });
          (d.problems || []).slice(0, 3).forEach(x => toast(x, 'err'));
        }
        else if (b.matches('[data-draft]')) { busy = 'd'; off = new Set(); noteOpen = false; await post('/api/setup/draft', {}); }
        else if (b.matches('[data-stop]')) { busy = 's'; await post('/api/setup/stop', {}); }
        else if (b.matches('[data-skip]')) { LS.set('afk-setup-skip', '1'); }
        else if (b.matches('[data-seen]')) { LS.set('afk-setup-seen', String(((S || {}).draft || {}).applied_at)); }
        else if (b.matches('[data-discard]')) { busy = 'x'; off = new Set(); noteOpen = false; await post('/api/setup/discard', {}); }
        else if (b.matches('[data-revise]')) {
          if (!noteOpen) { noteOpen = true; paint(); const n = root.querySelector('[data-note]'); if (n) n.focus(); return; }
          const n = root.querySelector('[data-note]'); if (!n || !n.value.trim()) { toast('write what should change first', 'err'); return; }
          busy = 'v'; await post('/api/setup/draft', { feedback: n.value.trim(), use_found: false }); noteOpen = false; off = new Set();
        }
        else if (b.matches('[data-apply]')) {
          busy = 'a'; const r = await post('/api/setup/apply', { exclude: [...off], queue: queueOn });
          toast(`added ${r.added} ticket(s) to BACKLOG.md${(r.queued || []).length ? ' · ' + r.queued.length + ' queued for auto-continue' : ''}${r.questions ? ' · ' + r.questions + ' question(s) in NEEDS YOU' : ''}`, 'ok');
          if (window.refresh) try { window.refresh(); } catch (e) {}
        }
        else return;
      } catch (e) { toast(e.message, 'err'); }
      finally { busy = ''; }
      await load();
    });
    root.addEventListener('change', ev => {
      const c = ev.target;
      if (c.matches('[data-pick]') && c.files && c.files.length) { addFiles(c.files); c.value = ''; return; }
      if (c.matches('[data-tk]')) { c.checked ? off.delete(c.dataset.tk) : off.add(c.dataset.tk); paint(); }
      if (c.matches('[data-queue]')) queueOn = c.checked;
    });
    root.addEventListener('keydown', ev => { if (ev.key === 'Enter' && ev.target.matches('[data-path]')) { ev.preventDefault(); root.querySelector('[data-addpath]').click(); } });
    root.addEventListener('dragover', ev => { const d = ev.target.closest('[data-drop]'); if (d) { ev.preventDefault(); d.classList.add('over'); } });
    root.addEventListener('dragleave', ev => { const d = ev.target.closest('[data-drop]'); if (d) d.classList.remove('over'); });
    root.addEventListener('drop', async ev => {
      const d = ev.target.closest('[data-drop]'); if (!d) return;
      ev.preventDefault(); d.classList.remove('over');
      const files = [];
      const walk = async (entry) => {   // a dropped folder: its document files (the server filters types too)
        if (entry.isFile) await new Promise(r => entry.file(f => { files.push(f); r(); }, r));
        else if (entry.isDirectory && !/^(\.git|node_modules|\.venv|dist|build)$/.test(entry.name)) {
          const rd = entry.createReader(); let batch;
          do { batch = await new Promise(r => rd.readEntries(r, () => r([]))); for (const e of batch) await walk(e); } while (batch.length);
        }
      };
      const items = [...(ev.dataTransfer.items || [])].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
      if (items.length) for (const e of items) await walk(e); else files.push(...(ev.dataTransfer.files || []));
      const docs = files.filter(f => /\.(md|markdown|txt|rst|adoc|pdf|docx|pptx|html?|json|ya?ml|csv|org|tex)$/i.test(f.name)).slice(0, 60);
      if (!docs.length) { toast('no document files in what you dropped', 'err'); return; }
      addFiles(docs);
    });
  }

  // Settings → Project docs: the same list and button, any time (also after the card is gone)
  let SP = null;
  function paintSettings() {
    if (!SP || !document.body.contains(SP)) return;
    let box = SP.querySelector('#pd-settings');
    if (!box) {   // under the tab's blurb, above its fields
      const first = SP.firstElementChild;
      (first ? first : SP).insertAdjacentHTML(first ? 'afterend' : 'afterbegin', '<div id="pd-settings" style="margin:4px 0 16px"></div>');
      box = SP.querySelector('#pd-settings'); wire(box);
    }
    const st = (S && S.draft) || {};
    box.innerHTML = docsHTML(S || {}) + `<div class="pd-foot"><button class="tb-btn primary" data-draft ${((S || {}).docs || []).length + ((S || {}).found || []).length ? '' : 'disabled'}>${st.state === 'ready' ? 'draft again' : 'draft a plan from them'}</button>
      <span class="pd-hint">${st.state === 'drafting' ? 'drafting now — see the dashboard' : st.state === 'ready' ? 'a plan is waiting for you on the dashboard' : 'the plan shows on the dashboard for you to review; nothing is added before that'}</span></div>`;
    if (st.state === 'ready' || st.state === 'drafting') LS.set('afk-setup-skip', '');
  }
  AFK.on('settings.after', (tab, pane) => { if (tab !== 'setup') return; SP = pane; if (S) paintSettings(); load(); });

  if (typeof window.setView === 'function' && !window.setView.__pd) {   // deck ↔ calm: move the card with the view
    const sv = window.setView; window.setView = function (...a) { const r = sv.apply(this, a); setTimeout(paint, 50); return r; }; window.setView.__pd = 1;
  }
  load();
  setInterval(() => { if (!document.hidden && (!S || (S.draft || {}).state !== 'drafting')) load(); }, 30000);
})();
