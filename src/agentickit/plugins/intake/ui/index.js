/* Ticket import (plugin): the new-task dialog's "GitHub issue" mode — preview an issue, then add it as a ticket. */
(function () {
  const modes = document.getElementById('nt-mode');
  if (!modes || document.getElementById('nt-issue')) return;
  modes.querySelector('[data-m="adhoc"]').insertAdjacentHTML('beforebegin', "<button type=\"button\" data-m=\"issue\">GitHub issue</button>");
  document.getElementById('t-title').previousElementSibling.insertAdjacentHTML('beforebegin', "    <div id=\"nt-issue\" data-nt-mode=\"issue\" hidden>\n      <label class=\"block text-xs text-ink-500 uppercase tracking-wider mb-1\" for=\"nt-ref\">issue <span class=\"normal-case tracking-normal text-ink-600\">(123, gh#123, owner/repo#123 or its URL \u2014 read through <span class=\"mono\">gh</span>)</span></label>\n      <div class=\"flex gap-2 mb-3\"><input id=\"nt-ref\" class=\"flex-1 bg-ink-700 border border-ink-600 rounded px-3 py-2 text-sm mono focus:outline-none focus:border-warm-500\" placeholder=\"gh#123\"/><button type=\"button\" id=\"nt-fetch\" class=\"px-3 py-1.5 rounded border border-ink-600 text-sm\">preview</button></div>\n      <div id=\"nt-prev\" class=\"mb-3\"></div>\n    </div>\n");
async function ntFetch() {
  const ref = document.getElementById('nt-ref').value.trim(), box = document.getElementById('nt-prev'); if (!ref) return;
  box.innerHTML = '<div class="shint">reading the issue through gh…</div>';
  try { const d = await apiPost('/api/intake/preview', { ref }); NT.issue = { ref, d }; document.getElementById('t-title').value = d.title; if (d.kind) document.getElementById('nt-kind').value = d.kind;
    const bad = d.verdict === 'hostile', warn = d.findings && d.findings.length;
    box.innerHTML = `<div class="glass-in" style="padding:10px 12px;font-size:13px"><div class="mono" style="font-size:12px;margin-bottom:4px">#${d.number} · ${escape(d.state || '')} · by ${escape(d.author || '?')}${d.labels.length ? ' · ' + d.labels.map(escape).join(', ') : ''} · <a href="${escape(d.url)}" target="_blank" rel="noopener">open ↗</a></div>`
      + d.detail.slice(2).map(x => `<div>• ${escape(x)}</div>`).join('')
      + (warn ? `<div style="margin-top:6px;color:${bad ? 'var(--c-red)' : '#ffd27a'}">quarantine: ${escape(d.verdict)} — ${escape([...new Set(d.findings.map(f => f.rule))].join(', '))}${bad ? ' · it can go to the backlog for you to read, but it will not be started from here' : ''}</div>` : '<div class="shint" style="margin-top:6px">quarantine: clean · the issue text reaches the coder fenced as quoted data</div>') + '</div>';
  } catch (e) { NT.issue = null; box.innerHTML = `<div style="color:var(--c-red);font-size:12px">${escape(e.message)}</div>`; }
}
  document.getElementById('nt-fetch').onclick = ntFetch; document.getElementById('nt-ref').onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); ntFetch(); } };
  AFK.on('newticket.mode', (m) => { if (m === 'issue') document.getElementById('nt-ref').focus(); });
  AFK.on('newticket.submit', async (mode, c) => {
    if (mode !== 'issue') return undefined;
    const { v, title, err, auto } = c;
  if (!NT.issue) { err.textContent = 'preview the issue first'; return null; }
  const start = (document.querySelector('input[name=nt-when]:checked') || {}).value !== 'backlog';
  const r = await apiPost('/api/intake/create', { ref: NT.issue.ref, title, epic: v('nt-epic'), module: v('nt-module') || null, kind: v('nt-kind'), pri: v('nt-pri'), tier: v('nt-tier'), effort: v('nt-effort'), model: auto(v('nt-model')), start });
  if (r.start_error) toast(`${r.id} added, not started: ${r.start_error}`, 'err'); else toast(`${r.id} added from the issue${r.task ? ' and started' : ' to the backlog'}`, 'ok');
  NT.issue = null; document.getElementById('nt-prev').innerHTML = ''; document.getElementById('nt-ref').value = ''; try { refreshKanban(); } catch (e) {}
  return r;
  });
})();
