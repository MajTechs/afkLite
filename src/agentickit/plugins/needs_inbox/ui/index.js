/* Needs-you inbox (plugin, v0.85.0) — the focus view's right column as one inbox.
   One count (core needsTally: merges + decisions, a group of the same question once). Three fixed sections:
   MERGE TO APPROVE, DECISIONS (most tickets unblocked first; a security / access question always on its own card),
   NOTICES (kit and tool messages, folded). Choices are short chips; the full text shows under them. Answers go in place;
   "later" folds a card away for this browser tab (it still counts — it still waits on you). Toasts move off it (CSS). */
(function () {
  const S = {};                         // per card id: sel (index | 'o'), text, open, back (send-back note open)
  const SUG = {};                       // card id -> suggested answers (Haiku), fetched once
  let showN = false, showL = false, lastSig = '', lastEl = null;
  const E = (s) => (typeof escape === 'function' ? escape(String(s == null ? '' : s)) : String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));
  const LK = 'af-nh-later';
  const later = () => { try { return new Set(JSON.parse(sessionStorage.getItem(LK) || '[]')); } catch (e) { return new Set(); } };
  const setLater = (s) => { try { sessionStorage.setItem(LK, JSON.stringify([...s])); } catch (e) {} };
  const SENS = /\b(?:secur\w*|secrets?|credentials?|passwords?|tokens?|api[ _-]?keys?|auth\w*|permissions?|access|firewall|sudo|pii|personal data)\b/i;

  // ---- pure helpers (exported for tests) ----
  function shortOpt(o) {   // "UTC — store UTC, convert on display" -> "UTC"
    let s = String(o || '').replace(/^\s*(?:\[[^\]]{1,12}\]|\(?[a-z0-9]\)|\d+[.)])\s+/i, '').trim();
    const head = s.split(/\s[—–-]\s|:\s|;\s|\.\s|\s\(/)[0].trim();
    if (head.length >= 2) s = head;
    if (s.length > 30) { const cut = s.slice(0, 30); const sp = cut.lastIndexOf(' '); s = (sp > 12 ? cut.slice(0, sp) : cut) + '…'; }
    return s;
  }
  function isSecurity(c) {
    if (c.source === 'permission' || /^(?:allow-|data-)/.test(String(c.id || ''))) return true;
    return SENS.test(c.question || '') || (c.options || []).some((o) => SENS.test(String(o)));
  }
  function sortCards(cards) {   // notices apart; one card per group (its first); security, then unblocks, then oldest
    const notices = [], dec = [], seen = new Set();
    for (const c of cards || []) {
      if (c.answered || c.dismissed) continue;
      if (c.kind === 'info' || c.source === 'escalation') { notices.push(c); continue; }
      if (c.group) { if (seen.has(c.group)) continue; seen.add(c.group); }
      dec.push(c);
    }
    const age = (c) => String(c.asked_at || c.created_at || '');
    dec.sort((a, b) => (isSecurity(b) - isSecurity(a)) || ((b.unblocks || 0) - (a.unblocks || 0)) || age(a).localeCompare(age(b)));
    return { decisions: dec, notices };
  }
  function gateLine(g) {
    const ch = g.checks || [], bad = ch.filter((c) => !c.ok), amb = ch.filter((c) => c.ok && c.warn), ok = ch.filter((c) => c.ok && !c.warn);
    if (!ch.length) return { html: 'no checks ran', bad: 0 };
    let h = `checks ${ok.length + amb.length} of ${ch.length} passed`;
    if (amb.length) h += ` · <span class="amb">${amb.length} amber: ${E(amb[0].id)}${amb[0].detail ? ' — ' + E(String(amb[0].detail).slice(0, 90)) : ''}</span>`;
    if (bad.length) h += ` · <span class="bad">${bad.length} failed: ${E(bad.map((c) => c.id).join(', '))}</span>`;
    return { html: h, bad: bad.length };
  }
  window.__finTest = { shortOpt, isSecurity, sortCards, gateLine };

  // ---- drawing ----
  const ago = (iso) => { const m = Math.max(0, (Date.now() - Date.parse(iso)) / 60000); return !isFinite(m) ? '' : m < 60 ? Math.max(1, Math.round(m)) + ' min' : m < 2880 ? Math.round(m / 60) + ' h' : Math.round(m / 1440) + ' d'; };
  const tk = (t) => `<span class="fin-tk">${E(t)}</span>`;
  const choices = (c) => (c.options && c.options.length) ? { list: c.options, sug: false } : { list: (SUG[c.id] && SUG[c.id].items) || [], sug: true };
  function suggest(c) {
    if (SUG[c.id] || (c.options && c.options.length)) return;
    SUG[c.id] = { items: [] };
    fetch(`/api/needs-human/${encodeURIComponent(c.id)}/suggest`).then((r) => r.ok ? r.json() : {}).then((r) => {
      SUG[c.id] = { items: (r && r.items) || [] };
      const st = S[c.id] = S[c.id] || {}; if (st.sel == null && SUG[c.id].items.length && !isSecurity(c)) st.sel = 0;   // Haiku's pick, never on a security card
      paint(lastEl, true);
    }).catch(() => {});
  }
  function decisionCard(c, compact) {
    const st = S[c.id] = S[c.id] || {}, sec = isSecurity(c), grp = c.group && (c.group_tickets || []).length > 1;
    const tickets = grp ? c.group_tickets : [c.ticket || c.source || 'run'];
    const ub = c.unblocks > 0 ? `<span class="fin-ub" title="tickets an answer lets run: the ones that asked and those waiting on them">unblocks ${c.unblocks}</span>` : '';
    if (compact && !st.open) return `<div class="fin-c k" role="button" tabindex="0" data-open="${E(c.id)}" title="${E(c.question)}">${tk(tickets[0])}<span class="fin-q">${E(c.question)}</span>${ub}</div>`;
    const { list, sug } = choices(c); if (sug) suggest(c);
    const chips = list.map((o, i) => `<button type="button" class="fin-ch${st.sel === i ? ' on' : ''}${sug && i === 0 ? ' sg' : ''}" data-ch="${i}" title="${E(o)}">${E(shortOpt(o))}</button>`).join('')
      + `<button type="button" class="fin-ch oth${st.sel === 'o' ? ' on' : ''}" data-ch="o">other…</button>`;
    const full = typeof st.sel === 'number' && list[st.sel] != null ? String(list[st.sel]) : '';
    const end = (t) => /[.!?…]$/.test(t) ? t : t + '.';
    const under = full && full !== shortOpt(full) ? `<div class="fin-d">${E(grp ? end(full) : full)}${grp ? ` One answer for all ${tickets.length} tickets.` : ''}</div>` : (grp ? `<div class="fin-d">One answer for all ${tickets.length} tickets.</div>` : '');
    const other = st.sel === 'o' ? `<div class="fin-r"><input class="fin-in" data-txt="${E(c.id)}" aria-label="your answer" placeholder="write your answer…" value="${E(st.text || '')}"></div>` : '';
    const can = (typeof st.sel === 'number' && full) || (st.sel === 'o' && (st.text || '').trim());
    const wait = sug && !list.length ? `<div class="fin-d">suggesting answers…</div>` : '';
    return `<div class="fin-c${grp ? ' g' : ''}${sec ? ' s' : ''}" data-fc="${E(c.id)}">
      <div class="fin-r">${tickets.map(tk).join('')}${sec ? '<span class="fin-sx">security · asked on its own</span>' : ''}${ub}</div>
      <div class="fin-q">${E(c.question)}</div>
      ${wait}<div class="fin-r">${chips}</div>${under}${other}
      <div class="fin-r"><button type="button" class="fin-go" data-ans="${E(c.id)}"${can ? '' : ' disabled'}>${grp ? `answer all ${tickets.length}` : 'answer'}</button><button type="button" class="fin-lt" data-later="${E(c.id)}" title="fold it away for now; it still waits on you">later</button></div>
    </div>`;
  }
  function mergeCard(g) {
    const st = S[g.id] = S[g.id] || {}, L = gateLine(g);
    const title = g.title || g.task_title || ((typeof findTicket === 'function' && g.ticket && findTicket(g.ticket)) || {}).title || (g.from ? g.from + ' → ' + (g.into || '') : 'merge');
    const back = st.back ? `<div class="fin-r"><input class="fin-in" data-note="${E(g.id)}" aria-label="what should change" placeholder="what should change? (goes back to its branch)" value="${E(st.text || '')}"><button type="button" class="fin-b2" data-sendback="${E(g.id)}">send back</button></div>` : '';
    return `<div class="fin-c m" data-fc="${E(g.id)}">
      <div class="fin-r">${tk(g.ticket || 'merge')}<span class="fin-t">${E(String(title).replace(/^[A-Z][A-Z0-9]*-[A-Za-z0-9.\-]+:\s*/, ''))}</span></div>
      <div class="fin-d">${L.html}${g.busy ? ' · <span class="amb">still merging in this checkout</span>' : ''}</div>
      <div class="fin-r"><button type="button" class="fin-go${L.bad ? ' warn' : ''}" data-merge="${E(g.id)}">${L.bad ? 'merge anyway' : 'merge'}</button><button type="button" class="fin-b2" data-back="${E(g.id)}" aria-expanded="${st.back ? 'true' : 'false'}">${st.back ? 'cancel' : 'send back…'}</button>${g.ticket ? `<button type="button" class="fin-lnk" data-diff="${E(g.ticket)}">see the diff</button>` : ''}</div>${back}
    </div>`;
  }
  function noticeRow(c) {
    const esc = c.source === 'escalation';
    return `<div class="fin-nt${esc ? ' e' : ''}"><span>${c.ticket ? tk(c.ticket) + ' ' : ''}${E(c.question)}</span>${esc && c.ticket ? `<button type="button" class="fin-lnk" data-reset="${E(c.ticket)}">reset handoffs</button>` : ''}<button type="button" class="fin-lt" data-dis="${E(c.id)}">dismiss</button></div>`;
  }

  function paint(el, force) {
    if (!el || !el.isConnected) return false; lastEl = el;
    const gl = (typeof state !== 'undefined' && state.gatesList) || [], cards = (typeof state !== 'undefined' && state.nhCards) || [];
    const { decisions, notices } = sortCards(cards), L = later();
    const now = decisions.filter((c) => !L.has(c.id)), held = decisions.filter((c) => L.has(c.id));
    const sig = JSON.stringify([gl.map((g) => [g.id, g.busy, (g.checks || []).map((c) => [c.id, c.ok, c.warn])]), decisions.map((c) => [c.id, c.unblocks, (c.options || []).length]), notices.map((c) => c.id), [...L], showN, showL]);
    const typing = el.contains(document.activeElement) && document.activeElement.tagName === 'INPUT';
    if (!force && (sig === lastSig || typing) && el.querySelector('.fin')) return true;
    lastSig = sig;
    const T = typeof needsTally === 'function' ? needsTally() : { n: gl.length + decisions.length };
    const ages = [...decisions.map((c) => c.asked_at || c.created_at), ...gl.map((g) => g.created_at || g.raised_at)].filter(Boolean).sort();
    const elsewhere = (typeof state !== 'undefined' && state.center && state.center.needs_elsewhere) || 0;
    let h = `<div class="fin"><div class="fin-hd"><b>Needs you</b><span class="fin-n${T.n ? '' : ' z'}">${T.n}</span><span class="fin-age">${ages.length ? 'oldest ' + ago(ages[0]) + ' · ' : ''}most urgent first</span></div>`;
    if (!T.n && !notices.length) h += `<div class="fin-empty">Nothing waits on you${elsewhere ? ` here · ${elsewhere} in other projects` : ''}.</div>`;
    if (gl.length) h += `<div class="fin-sec">Merge to approve · ${gl.length}</div>` + gl.map(mergeCard).join('');
    if (decisions.length) {
      h += `<div class="fin-sec">Decisions · ${decisions.length}</div>` + now.map((c, i) => decisionCard(c, i >= 2)).join('');
      if (held.length) h += `<div class="fin-sec"><span class="fin-sub">later · ${held.length}</span><button type="button" class="fin-lnk" data-showl aria-expanded="${showL}">${showL ? 'hide' : 'show'}</button></div>` + (showL ? held.map((c) => decisionCard(c, false).replace('data-later=', 'data-unlater=').replace('>later<', '>back<')).join('') : '');
    }
    if (notices.length) h += `<div class="fin-sec" style="border-top:1px solid var(--hair);padding-top:10px">Notices · ${notices.length}<span class="fin-sub">kit and tool messages, nothing to decide</span><button type="button" class="fin-lnk" data-shown aria-expanded="${showN}">${showN ? 'hide' : 'show'}</button></div>` + (showN ? notices.map(noticeRow).join('') + `<div class="fin-r"><button type="button" class="fin-lnk" data-disall>dismiss all notices</button></div>` : '');
    if (elsewhere && T.n) h += `<div class="fin-d">+ ${elsewhere} in other projects</div>`;
    h += '</div>';
    el.innerHTML = h;
    return true;
  }

  // ---- actions ----
  const refresh = () => { if (typeof refreshNeedsYou === 'function') refreshNeedsYou(); };
  const say = (t, k) => { if (typeof toast === 'function') toast(t, k); };
  const post = (url, body) => (window.AFKID && AFKID.post) ? AFKID.post(url, body) : fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  async function answer(id) {
    const cards = (state.nhCards || []), c = cards.find((x) => x.id === id); if (!c) return;
    const st = S[id] || {}, { list } = choices(c);
    const a = String(st.sel === 'o' ? (st.text || '') : (list[st.sel] || '')).trim(); if (!a) return;
    const grp = c.group && (c.group_tickets || []).length > 1;
    try {
      const r = await post(grp ? `/api/needs/group/${encodeURIComponent(c.group)}/answer` : `/api/needs-human/${encodeURIComponent(id)}/answer`, { answer: a });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || r.statusText);
      say(grp ? `answered on ${j.answered || c.group_tickets.length} tickets` : `answer saved → ${c.ticket || 'the run'}'s next brief`, 'ok');
      delete S[id];
    } catch (e) { say(String(e.message || e), 'err'); }
    refresh();
  }
  async function sendBack(gid) {
    const note = String((S[gid] || {}).text || '').trim();
    if (!note) { say('say what should change — it goes back to its branch with your note', ''); return; }
    try {
      const r = await post(`/api/gates/${encodeURIComponent(gid)}/decide`, { approved: false, message: note });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || r.statusText);
      say('sent back to its branch with your note', 'ok'); delete S[gid];
    } catch (e) { say(String(e.message || e), 'err'); }
    refresh();
  }
  document.addEventListener('click', (ev) => {
    const el = ev.target.closest('.fin [data-ch],.fin [data-ans],.fin [data-later],.fin [data-unlater],.fin [data-open],.fin [data-merge],.fin [data-back],.fin [data-sendback],.fin [data-diff],.fin [data-shown],.fin [data-showl],.fin [data-dis],.fin [data-disall],.fin [data-reset]');
    if (!el) return; const d = el.dataset, card = el.closest('[data-fc]'), cid = card && card.dataset.fc;
    if (d.ch != null && cid) { const st = S[cid] = S[cid] || {}; st.sel = d.ch === 'o' ? 'o' : +d.ch; paint(lastEl, true); if (st.sel === 'o') { const i = lastEl.querySelector(`[data-txt="${CSS.escape(cid)}"]`); if (i) i.focus(); } return; }
    if (d.ans) return answer(d.ans);
    if (d.later) { const s = later(); s.add(d.later); setLater(s); return paint(lastEl, true); }
    if (d.unlater) { const s = later(); s.delete(d.unlater); setLater(s); return paint(lastEl, true); }
    if (d.open) { (S[d.open] = S[d.open] || {}).open = true; return paint(lastEl, true); }
    if (d.merge) { if (typeof decideGate === 'function') decideGate(d.merge, true); return; }
    if (d.back) { const st = S[d.back] = S[d.back] || {}; st.back = !st.back; paint(lastEl, true); const i = lastEl.querySelector(`[data-note="${CSS.escape(d.back)}"]`); if (i) i.focus(); return; }
    if (d.sendback) return sendBack(d.sendback);
    if (d.diff) { if (typeof openReview === 'function') openReview(d.diff); return; }
    if (d.shown != null) { showN = !showN; return paint(lastEl, true); }
    if (d.showl != null) { showL = !showL; return paint(lastEl, true); }
    if (d.dis) { fetch(`/api/needs-human/${encodeURIComponent(d.dis)}/dismiss`, { method: 'POST' }).then(refresh).catch(() => {}); return; }
    if (d.disall != null) { if (typeof nhDismissAll === 'function') nhDismissAll('info'); return; }
    if (d.reset) { if (typeof nhReset === 'function') nhReset(d.reset); return; }
  });
  document.addEventListener('keydown', (ev) => {
    const t = ev.target; if (!t.closest || !t.closest('.fin')) return;
    if (ev.key === 'Enter' && t.dataset.open) { (S[t.dataset.open] = S[t.dataset.open] || {}).open = true; paint(lastEl, true); return; }
    if (ev.key === 'Enter' && t.dataset.txt) { ev.preventDefault(); answer(t.dataset.txt); }
    if (ev.key === 'Enter' && t.dataset.note) { ev.preventDefault(); sendBack(t.dataset.note); }
  });
  document.addEventListener('input', (ev) => {
    const t = ev.target, id = t.dataset && (t.dataset.txt || t.dataset.note); if (!id || !t.closest('.fin')) return;
    (S[id] = S[id] || {}).text = t.value;
    const b = lastEl && lastEl.querySelector(`[data-ans="${CSS.escape(id)}"]`); if (b) b.disabled = !t.value.trim();
  });
  document.addEventListener('focusout', (ev) => { if (ev.target.closest && ev.target.closest('.fin')) setTimeout(() => { if (lastEl && !lastEl.contains(document.activeElement)) paint(lastEl); }, 50); });

  AFK.on('focus.needs', (el) => { document.body.classList.add('fin-on'); return paint(el) || undefined; });
})();
