/* Learnings (plugin): "learnings to review" on the dashboard's brain card, and its lines in the brain corner / calm view. */
const LRN = { data: null };
async function d1LoadLearn() { try { LRN.data = await apiGet('/api/brain/learnings'); d1Learn(); } catch (e) {} }
function d1Learn() { const d = LRN.data || { items: [] }; const pend = (d.items || []).filter(i => i.state === 'proposed' && (d.view === 'all' || (i.class || 'critical') === 'critical')); const el = document.getElementById('br-learn'); if (!el) return;
  document.getElementById('learn-n').textContent = String(pend.length);
  setHtml(el, pend.length ? pend.slice(0, 3).map(i => `<div class="lr2"><div style="min-width:0"><div class="n">${escape(i.text)}</div><div class="x">${escape((i.tickets || []).join(', '))}${i.agents && i.agents.length ? ' · ' + escape(i.agents.join(', ')) : ''}</div></div><div style="display:flex;gap:4px"><button type="button" class="sm ok" onclick="d1Decide('${i.id}','verify')" title="file it as a learning">keep</button><button type="button" class="sm no" onclick="d1Decide('${i.id}','reject')" title="drop it; the same claim won't come back">drop</button></div></div>`).join('') + (pend.length > 3 ? `<a class="sm" href="/brain" style="align-self:flex-start">+${pend.length - 3} more in the brain ›</a>` : '')
    : `<div class="dempty">${d.gate === 'off' ? 'learnings are filed at once (brain.learnings_gate: off).' : 'nothing waiting.'}</div>`); }
async function d1Decide(id, a) { try { const r = await fetch(`/api/brain/learnings/${id}/${a}`, { method: 'POST' }); if (!r.ok) throw new Error(await r.text()); toast(a === 'verify' ? 'kept — filed as a learning' : 'dropped', a === 'verify' ? 'ok' : ''); d1LoadLearn(); } catch (e) { toast(e.message, 'err'); } }
(function () {
  const acc = document.querySelector('#brain-tile .bsec.bacc');
  if (acc && !document.getElementById('br-learn')) acc.insertAdjacentHTML('afterend', "      <section data-tile class=\"bsec blearn\"><span class=\"hl2\">learnings to review \u00b7 <b id=\"learn-n\" style=\"color:rgb(var(--ink-200));font-weight:600\">0</b></span>\n      <div id=\"br-learn\"><div class=\"dempty\">nothing waiting.</div></div></section>");
  const pend = () => ((LRN.data && LRN.data.items) || []).filter(i => i.state === 'proposed').length;
  AFK.on('brain.corner', (v) => { const review = v.learnings_proposed != null ? v.learnings_proposed : pend();
    return `<br><b>+${v.learnings_today || 0}</b> learnings today<br><b>${review}</b> to review`; });
  AFK.on('calm.brain', (v) => { const n = pend();
    return ` · +${v.learnings_today || 0} learning${v.learnings_today === 1 ? '' : 's'} today${n ? ` · <a href="/brain" style="color:var(--c-yellow)">${n} to review</a>` : ''}`; });
  d1LoadLearn(); setInterval(d1LoadLearn, 30000);
})();
AFK.on('needs.card', (c, row) => {   // the weekly learnings check — one click, or open it on the brain page
  if (c.source !== 'learncheck') return undefined;
    row.className = 'nh-data';
    row.innerHTML = `<div class="nd-k" style="color:var(--c-cyan)">BRAIN · WEEKLY CHECK</div><div class="nd-q">${escape(c.question)}</div>
      <div class="nd-c">removed ones are archived (restorable) · nothing changes until you answer</div>
      <div class="nd-b"><button type="button" class="sm ok" onclick="nhAnswerText('${escape(c.id)}', 'all still valid')">all still valid</button><a class="sm" href="/brain#check">open the check ›</a></div>`;
  return true;
});
AFK.on('brain.vitals', (v) => `<div><div class="n" style="color:var(--c-green)">+${v.learnings_today || 0}</div><div class="l">learnings today</div></div>`);
