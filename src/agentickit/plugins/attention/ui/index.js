/* Attention metric (plugin, v0.83.0): your touches per merged ticket, last 7 days vs the 7 before — under the needs-you strip. */
(function () {
  async function paint() {
    const top = document.querySelector('.nh-top'); if (!top) return;
    let el = document.getElementById('att-tile');
    let d; try { const r = await fetch('/api/attention', { cache: 'no-store' }); if (!r.ok) return; d = await r.json(); } catch (e) { return; }
    if (!el) {
      el = document.createElement('div'); el.id = 'att-tile'; el.className = 'mono att-tile';
      top.insertAdjacentElement('afterend', el);   // its own line under the needs-you strip
    }
    const k = d.by_kind || {};
    const cur = d.per_ticket, prev = d.prev_per_ticket;
    const trend = cur == null || prev == null ? '' : (cur < prev ? `<b class="att-dn">↓ from ${prev}</b>` : cur > prev ? `<b class="att-up">↑ from ${prev}</b>` : `<b>= last week</b>`);
    el.innerHTML = cur == null ? `your time: ${d.touches} touch${d.touches === 1 ? '' : 'es'}, nothing merged (7d)`
      : `your time: <b class="att-n">${cur}</b> touches / merged ticket ${trend}`;
    el.title = `last ${d.days} days: ${d.touches} touches for ${d.merged} merged tickets — answers ${k.answers || 0}, hand-approved merges ${k.merges || 0}, handoffs ${k.handoffs || 0}. Week before: ${prev == null ? 'nothing merged' : prev + ' per ticket'}. Merges the kit approved on its own don't count.`;
  }
  AFK.on('plugins.ready', () => { paint(); setInterval(paint, 120000); });
})();
