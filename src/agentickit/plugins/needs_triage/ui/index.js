/* Needs-you triage (plugin, v0.83.0): one card for the same question on several tickets — one answer reaches all of them.
   Cards of a group after the first are hidden; the first draws the group. Sensitive questions never arrive grouped. */
AFK.on('needs.card', (c, row) => {
  if (!c.group || (window.__ntSplit && window.__ntSplit.has(c.group))) return undefined;   // split: core draws each card
  const all = (typeof state !== 'undefined' && state.nhCards) || [];
  const first = all.find(x => x.group === c.group && !x.answered && !x.dismissed);
  if (first && first.id !== c.id) { row.hidden = true; return true; }   // drawn by the group's first card
  const tickets = c.group_tickets || [];
  const more = Math.max(0, (c.unblocks || 0) - tickets.length);
  const opts = (c.options || []).map(o => `<button type="button" class="sm" data-o="${escape(o)}">${escape(o)}</button>`).join('');
  row.className = 'nh-data nt-group';
  row.innerHTML = `<div class="nt-h"><span class="nd-k">SAME QUESTION · ${tickets.length} TICKETS</span>
      ${c.unblocks ? `<span class="nt-ub" title="tickets an answer lets run: the ones that asked and those waiting on them">unblocks ${c.unblocks}</span>` : ''}
      <span style="flex:1"></span><button type="button" class="sm" data-split>split into cards</button></div>
    <div class="nd-q nt-q">${escape(c.question)}</div>
    <div class="nt-t">${tickets.map(t => `<span>${escape(t)}</span>`).join('')}${more ? `<em>+ ${more} waiting on them</em>` : ''}</div>
    ${opts ? `<div class="nd-b">${opts}</div>` : ''}
    <div class="nt-a"><input id="nt-${escape(c.group)}" aria-label="answer for all ${tickets.length} tickets" placeholder="answer…" class="flex-1 bg-ink-700 border border-ink-600 rounded px-2 py-0.5 mono">
      <button type="button" class="sm ok" data-all>answer all ${tickets.length}</button></div>
    <div class="nd-c">goes into each ticket's next brief and the decision register</div>`;
  const box = row.querySelector('input');
  row.querySelectorAll('[data-o]').forEach(b => b.onclick = () => { box.value = b.dataset.o; box.focus(); });
  row.querySelector('[data-all]').onclick = async () => {
    const answer = box.value.trim(); if (!answer) { box.focus(); return; }
    try {
      const r = await fetch(`/api/needs/group/${encodeURIComponent(c.group)}/answer`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ answer }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || r.statusText);
      if (typeof toast === 'function') toast(`answered on ${j.answered} tickets: ${(j.tickets || []).join(', ')}`, 'ok');
    } catch (e) { if (typeof toast === 'function') toast(String(e.message || e), 'err'); }
    if (typeof refreshNeedsYou === 'function') refreshNeedsYou();
  };
  row.querySelector('[data-split]').onclick = () => {   // this page view only: the group's cards one by one
    window.__ntSplit = (window.__ntSplit || new Set()).add(c.group);
    if (typeof refreshNeedsYou === 'function') refreshNeedsYou();
  };
  return true;
});
