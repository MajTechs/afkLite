/* Learnings (plugin) on the brain page: the LEARNINGS dock panel — what waits for you, the weekly check, notes that
 * disagree, skills drafted from repeated lessons, and the learnings agents read (archive / delete / restore / undo). */
async function pollLearn() { try { [S.learn, S.filed, S.arch, S.kit] = await Promise.all([get('/api/brain/learnings'), get('/api/brain/learnings/filed').catch(() => null), get('/api/brain/learnings/archived').catch(() => null), get('/api/kit-issues').catch(() => null)]); renderLearn(); } catch (e) {} }
function renderLearn() { const d = S.learn || { items: [] };
  // v0.59: routine claims are filed on their own; the critical view shows only what needs you
  const view = S.view || d.view || 'critical';
  const KI = ((S.kit && S.kit.items) || []); const kitN = KI.filter(x => x.status === 'new').length;
  const allPend = d.items.filter(i => i.state === 'proposed');
  const pend = view === 'all' ? allPend : allPend.filter(i => (i.class || 'critical') === 'critical');
  const ver = d.items.filter(i => i.state === 'verified' && i.how !== 'auto · routine').slice(0, 4);
  const wk = new Date(Date.now() - 7 * 864e5).toISOString().slice(0, 19);
  const auto = d.items.filter(i => i.state === 'verified' && i.how === 'auto · routine' && (i.promoted || '') >= wk);
  document.getElementById('learn-t').textContent = d.gate === 'off' ? 'gate off' : `${pend.length} need you${view === 'all' && allPend.length !== pend.length ? '' : ''} · ${auto.length} auto this week · ${d.items.filter(i => i.state === 'verified').length} verified`;
  const why = (i) => (i.why && i.why.length) ? ` · <span style="color:var(--yellow)">${esc(i.why.join(' · '))}</span>` : '';
  const row = (i, v) => `<div class="lp${v ? ' v' : ''}"><div><div>${esc(i.text)}</div><div class="x">${esc(i.tickets.join(', '))}${i.agents && i.agents.length ? ' · ' + esc(i.agents.join(', ')) : ''}${v ? ' · verified ' + esc(i.how) : why(i) || ` · routine`}</div></div>`
    + (v ? `<div class="b"><button type="button" class="btn" onclick="rmLearn(['${i.id}'],'archive')" title="archive: out of what agents read, kept and restorable">archive</button><button type="button" class="btn" onclick="rmLearn(['${i.id}'],'delete')" title="drop it for good">drop</button></div>` : `<div class="b"><button type="button" class="btn go" onclick="decideLearn('${i.id}','verify')" title="file it as a learning">verify</button><button type="button" class="btn" onclick="rmLearn(['${i.id}'],'archive')" title="archive: out of what agents read, kept in .agentickit/learnings-archive.md">archive</button><button type="button" class="btn" onclick="decideLearn('${i.id}','reject')" title="drop it; the same claim won't come back">✕</button></div>`) + `</div>`;
  const vt = `<div style="display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap"><button type="button" class="btn${view === 'critical' ? ' on' : ''}" onclick="setLearnView('critical')" title="only claims that touch security, data, merges, budget, deletions, broad rules or contradict a verified one">needs you</button><button type="button" class="btn${view === 'all' ? ' on' : ''}" onclick="setLearnView('all')">all claims</button><button type="button" class="btn${view === 'kit' ? ' on' : ''}" onclick="setLearnView('kit')" title="what agents wrote about the kit itself — never in a brief">kit issues${kitN ? ' · ' + kitN : ''}</button><span style="flex:1"></span><button type="button" class="btn go" onclick="openCheck()" title="stale, contradicted, duplicate, this week's auto-accepted and a rotating sample">weekly check ›</button></div>`;
  const ck = S.check ? `<div class="hl" style="margin-top:4px;display:flex;gap:6px;align-items:center"><span>weekly check · ${esc(S.check.week)} · ${S.check.items.length}</span><span style="flex:1"></span>${S.check.items.length ? `<button type="button" class="btn go" onclick="checkAll()">all still valid</button>` : ''}<button type="button" class="btn" onclick="S.check=null;renderLearn()">close</button></div>`
    + (S.check.items.length ? S.check.items.map(x => `<div class="lp v"><div><div>${esc(x.text)}</div><div class="x"><span style="color:${x.kind === 'stale' || x.kind === 'contradicted' ? 'var(--red2,#ff7a5c)' : x.kind === 'duplicate' ? 'var(--yellow)' : 'var(--mute)'}">${esc(x.kind)}</span> · ${esc(x.reasons.join(' · '))}${x.checked ? ' · checked ' + esc(x.checked.slice(0, 10)) : ''}</div></div><div class="b"><button type="button" class="btn go" onclick="checkOne('${x.id}','keep')">keep</button>${x.merge_with ? `<button type="button" class="btn" onclick="mergeLearn('${x.merge_with}','${x.id}')" title="fold this into the other one (its tickets move over)">merge</button>` : ''}<button type="button" class="btn" onclick="checkOne('${x.id}','remove')" title="archive: out of what agents read, restorable">remove</button></div></div>`).join('') : '<div class="empty">nothing to check this week.</div>')
    + (S.lastConflict ? `<div class="x" style="margin-top:6px">settled ${esc(S.lastConflict.a)} vs ${esc(S.lastConflict.b)} · <button type="button" class="btn" onclick="undoConflict()">undo</button></div>` : '')
    + ((S.check.conflicts || []).length ? `<div class="hl" style="margin-top:10px">notes that disagree · ${S.check.conflicts.length}</div>` + S.check.conflicts.map((c, k) => `<div class="lp v" style="grid-template-columns:minmax(0,1fr)"><div class="x" style="margin:0 0 4px"><span style="color:var(--red2,#ff7a5c)">${esc(c.kind)}</span>${c.what ? ' · ' + esc(c.what) : ''}</div>
      <div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px">${[['a', c.a, c.a_line, c.a_date, c.a_text], ['b', c.b, c.b_line, c.b_date, c.b_text]].map(([w, r, l, dt, t]) => `<div style="min-width:0;background:rgb(255 255 255 / .03);border:1px solid var(--line);border-radius:8px;padding:6px 8px"><div class="x" style="margin:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(r)}">${w.toUpperCase()} · ${esc(r)}:${l} · ${esc(dt)}</div><div style="margin-top:2px;overflow-wrap:anywhere">${esc(t)}</div><button type="button" class="btn go" style="margin-top:6px" onclick="settleConflict(${k},'${w}')" title="the other note is marked superseded (undoable)">${w.toUpperCase()} holds</button></div>`).join('')}</div>
      <div class="b" style="justify-content:flex-end;margin-top:6px"><button type="button" class="btn" onclick="settleConflict(${k},'none')" title="remembered until either note changes">not a conflict</button></div></div>`).join('') : '') : '';
  const ah0 = auto.length ? `<details style="margin-top:10px"${S.autoOpen ? ' open' : ''} ontoggle="S.autoOpen=this.open"><summary class="hl" style="cursor:pointer">accepted on their own this week · ${auto.length}${d.auto_cap ? ' / ' + d.auto_cap : ''}</summary>${auto.map(i => `<div class="lp v"><div><div>${esc(i.text)}</div><div class="x">${esc(i.tickets.join(', '))} · routine · expires in ${Math.max(0, 90 - Math.round((Date.now() - new Date(i.promoted || i.first).getTime()) / 864e5))} d unless kept</div></div><div class="b"><button type="button" class="btn" onclick="rmLearn(['${i.id}'],'archive')" title="out of what agents read; restorable">reject</button></div></div>`).join('')}</details>` : '';
  // v0.54.1: the learnings agents read, each removable (archive or delete), plus archive all / delete all, with undo
  const F = (S.filed && S.filed.items) || [];
  const frow = (f) => `<div class="lp v"><div><div>${esc(f.text)}</div></div><div class="b"><button type="button" class="btn" onclick="rmLearn(['${f.id}'],'archive')" title="out of what agents read; kept in .agentickit/learnings-archive.md">archive</button><button type="button" class="btn" onclick="rmLearn(['${f.id}'],'delete')" title="delete it">delete</button></div></div>`;
  const fh = `<div class="hl" style="margin-top:12px;display:flex;gap:6px;align-items:center;flex-wrap:wrap"><span>filed · agents read these · ${F.length}</span><span style="flex:1"></span>`
    + (F.length ? `<button type="button" class="btn" onclick="rmLearn([],'archive',true)">archive all</button><button type="button" class="btn" onclick="rmLearn([],'delete',true)">delete all</button>` : '')
    + (S.canUndo ? `<button type="button" class="btn go" onclick="undoLearn()">undo</button>` : '') + `</div>`
    + (F.length ? F.map(frow).join('') : '<div class="empty">no learnings filed.</div>');
  // v0.56.2: the archive, each row restorable back to what agents read
  const A = (S.arch && S.arch.items) || [];
  const arow = (a) => `<div class="lp v" style="opacity:.75"><div><div>${esc(a.text)}</div><div class="x">archived ${esc(a.at)}${a.proposed ? ' · was waiting' : ''}</div></div><div class="b"><button type="button" class="btn go" onclick="restoreLearn(['${a.id}'])" title="${a.proposed ? 'back to waiting for review' : 'back into what agents read'}">restore</button></div></div>`;
  const ah = A.length ? `<details style="margin-top:12px"${S.archOpen ? ' open' : ''} ontoggle="S.archOpen=this.open"><summary class="hl" style="cursor:pointer;display:flex;gap:6px;align-items:center"><span>archived · ${A.length}</span><span style="flex:1"></span><button type="button" class="btn" onclick="event.preventDefault();restoreLearn([],true)">restore all</button></summary>${A.slice(0, 50).map(arow).join('')}${A.length > 50 ? `<div class="empty">${A.length - 50} more in .agentickit/learnings-archive.md</div>` : ''}</details>` : '';
  if (view === 'kit') { const kh = vt + kitList(KI); const b0 = document.getElementById('learn-b'); if (b0.__h !== kh) { b0.innerHTML = kh; b0.__h = kh; } const bd0 = document.getElementById('bd-learn'); bd0.hidden = !pend.length; bd0.textContent = pend.length; return; }
  const h = vt + ck + (pend.length ? pend.slice(0, 8).map(i => row(i, false)).join('') + (pend.length > 8 ? `<div class="empty">${pend.length - 8} more</div>` : '') : `<div class="empty">${d.gate === 'off' ? 'Learnings are filed at once (brain.learnings_gate: off).' : view === 'critical' ? 'Nothing needs you. Routine lessons are filed on their own; critical ones (security, data, merges, budget, deletions, broad rules, contradictions) wait here.' : 'Nothing waiting.'}</div>`)
    + ah0 + (ver.length ? `<div class="hl" style="margin-top:8px">recently verified</div>` + ver.map(i => row(i, true)).join('') : '');
  const th = (S.themes || []).slice(0, 3).map(t => `<div class="lp v"><div><div>${t.ids.length} lessons about <b>${esc(t.words.slice(0, 3).join(', ') || 'one theme')}</b></div><div class="x">${esc(t.items.map(x => x.text).join(' · ').slice(0, 220))}</div></div>`
    + `<div class="b"><button type="button" class="btn go" onclick="evolveTheme('${t.ids.join(',')}', this)" title="Haiku drafts one skill from these lessons; it is staged and scanned in Settings → Skills & MCP, nothing installs until you do">make a skill</button></div></div>`).join('');
  const h2 = h + (th ? `<div class="hl" style="margin-top:8px">ready to become a skill</div>` + th : '') + fh + ah;
  const b = document.getElementById('learn-b'); if (b.__h !== h2) { b.innerHTML = h2; b.__h = h2; }
  const bd = document.getElementById('bd-learn'); bd.hidden = !pend.length; bd.textContent = pend.length; }
async function setLearnView(v) { S.view = v; renderLearn(); if (v === 'kit') return; try { await fetch('/api/brain/learnings/view', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ view: v }) }); } catch (e) {} }
// v0.80.48 (BUGS-T13) kit issues: what agents wrote about the kit itself. Send = GitHub's pre-filled new-issue page (you submit it there).
function kitList(KI) {
  const note = `<div class="x" style="margin:0 0 8px;padding:8px 10px;border:1px dashed var(--line);border-radius:8px">Things agents wrote about the kit, not your project. They never go into a brief. Send one to the kit's issue tracker, or dismiss it.</div>`;
  if (!KI.length) return note + '<div class="empty">no kit issues.</div>';
  const fx = (i) => i.fixed_in ? ` · <span style="color:var(--green,#5fd19a)" title="${esc(i.fixed_why)}">probably fixed in v${esc(i.fixed_in)}</span>` : '';
  const row = (i) => `<div class="lp v"${i.status === 'sent' ? ' style="opacity:.75"' : ''}><div><div>${esc(i.text)}</div><div class="x">${i.tickets.length} ticket${i.tickets.length === 1 ? '' : 's'} · ${esc(i.tickets.slice(0, 3).join(', '))}${i.tickets.length > 3 ? ' +' + (i.tickets.length - 3) : ''} · last ${esc((i.last || '').slice(0, 10))}${i.status === 'sent' ? ' · sent ' + esc((i.sent_at || '').slice(0, 10)) : ''}${fx(i)}</div></div>`
    + `<div class="b">${i.status === 'new' ? `<button type="button" class="btn${i.fixed_in ? '' : ' go'}" onclick="kitSend('${i.id}')">send to kit tracker…</button><button type="button" class="btn" onclick="kitMark('${i.id}','dismissed')" title="hide it; it stays in .agentickit/learnings.json">dismiss</button>` : `<button type="button" class="btn" onclick="kitMark('${i.id}','new')" title="back to new">undo</button>`}</div></div>`;
  const nw = KI.filter(i => i.status === 'new'), st = KI.filter(i => i.status === 'sent');
  return note + (nw.length ? `<div class="hl">new · ${nw.length}</div>` + nw.map(row).join('') : '')
    + (st.length ? `<div class="hl" style="margin-top:10px">sent · ${st.length}</div>` + st.map(row).join('') : '');
}
async function kitMark(id, status) { try { const r = await fetch(`/api/kit-issues/${id}/${status}`, { method: 'POST' }); if (!r.ok) throw new Error(await r.text()); toast(status === 'dismissed' ? 'dismissed' : status === 'sent' ? 'marked sent' : 'back to new', 'ok'); pollLearn(); } catch (e) { toast(e.message, 'err'); } }
async function kitDraft(id) {
  const o = S.kitOpt || { hide_ids: true, short_paths: true, full_block: false };
  const r = await fetch(`/api/kit-issues/${id}/draft`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(o) });
  if (!r.ok) throw new Error(await r.text()); return r.json(); }
async function kitSend(id) {
  S.kitOpt = S.kitOpt || { hide_ids: true, short_paths: true, full_block: false };
  let d; try { d = await kitDraft(id); } catch (e) { toast('draft: ' + e.message, 'err'); return; }
  let m = document.getElementById('kit-send'); if (!m) { m = document.createElement('div'); m.id = 'kit-send'; document.body.appendChild(m); }
  m.style.cssText = 'position:fixed;inset:0;z-index:20;background:rgb(0 0 0 / .6);display:grid;place-items:center;padding:16px';
  const ck = (k, label) => `<label style="display:flex;gap:8px;align-items:flex-start;margin:6px 0;font-size:12px;color:var(--text)"><input type="checkbox" ${S.kitOpt[k] ? 'checked' : ''} onchange="S.kitOpt.${k}=this.checked;kitSend('${id}')" style="margin-top:2px">${label}</label>`;
  m.innerHTML = `<div role="dialog" aria-modal="true" aria-label="send to the kit's issue tracker" style="width:min(560px,100%);max-height:calc(100vh - 32px);overflow:auto;background:var(--a,#02060a);border:1px solid var(--line2,#1e3340);border-radius:12px;padding:16px 18px">
    <div class="hl" style="font-size:16px">send to the kit's issue tracker</div>
    <div class="x" style="margin:4px 0 8px">You see exactly what will be sent. This opens GitHub's new-issue page filled in — you submit it there. The kit sends nothing itself.</div>
    <label class="x" style="display:block;margin:8px 0 4px">title</label><input id="ks-t" value="${esc(d.title)}" style="width:100%;height:30px;border:1px solid var(--line);border-radius:8px;background:#01060a;color:var(--text);padding:0 10px;font-size:13px">
    <label class="x" style="display:block;margin:8px 0 4px">body (edit freely)</label><textarea id="ks-b" style="width:100%;height:220px;border:1px solid var(--line);border-radius:8px;background:#01060a;color:var(--text);padding:8px 10px;font:12px/1.5 'Geist Mono',monospace;resize:vertical">${esc(d.body)}</textarea>
    ${ck('hide_ids', "hide ticket ids (they show your project's prefix)")}${ck('short_paths', 'shorten paths (drop folders above the project)')}${ck('full_block', 'attach the first block message in full')}
    <div style="margin-top:10px;font-size:12px;color:var(--yellow,#ffb547);border:1px solid rgb(255 181 71 / .35);background:rgb(255 181 71 / .06);border-radius:8px;padding:8px 10px">${d.removed.length ? 'Removed before showing this: ' + esc(d.removed.join(', ')) + '.' : 'Scanned for secrets, e-mail addresses and your user name: none found.'} The tracker is visible to everyone with access to ${esc(d.tracker.replace('https://github.com/', ''))} — check the text.${d.truncated ? ' The body is long; GitHub gets the first part.' : ''}</div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px"><button type="button" class="btn" onclick="document.getElementById('kit-send').remove()">cancel</button><button type="button" class="btn" onclick="kitCopy()">copy text</button><button type="button" class="btn go" onclick="kitOpen('${id}')">open on GitHub ↗</button></div></div>`;
  m.onclick = (e) => { if (e.target === m) m.remove(); }; }
async function kitCopy() { try { await navigator.clipboard.writeText(document.getElementById('ks-t').value + '\n\n' + document.getElementById('ks-b').value); toast('copied', 'ok'); } catch (e) { toast('copy failed', 'err'); } }
async function kitOpen(id) {
  try { const r = await fetch('/api/kit-issues/link', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title: document.getElementById('ks-t').value, body: document.getElementById('ks-b').value, ...S.kitOpt }) });
    if (!r.ok) throw new Error(await r.text()); const j = await r.json(); window.open(j.url, '_blank', 'noopener');
    document.getElementById('kit-send').remove(); await kitMark(id, 'sent');
  } catch (e) { toast(e.message, 'err'); } }
async function openCheck() { try { S.check = await get('/api/brain/learnings/check'); renderLearn(); } catch (e) { toast('check: ' + e.message, 'err'); } }
async function postCheck(body) { const r = await fetch('/api/brain/learnings/check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); if (!r.ok) throw new Error(await r.text()); return r.json(); }
async function checkOne(id, what) { try { await postCheck(what === 'keep' ? { keep: [id] } : { remove: [id] }); S.check.items = S.check.items.filter(x => x.id !== id); if (!S.check.items.length) await postCheck({ done: true }); toast(what === 'keep' ? 'kept' : 'archived — restorable', 'ok'); pollLearn(); } catch (e) { toast(e.message, 'err'); } }
async function checkAll() { try { const j = await postCheck({ all_valid: true }); toast(`marked ${j.kept} still valid`, 'ok'); S.check = null; pollLearn(); } catch (e) { toast(e.message, 'err'); } }
async function settleConflict(k, answer) { const c = S.check.conflicts[k]; try { const r = await fetch('/api/brain/conflict', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ a: c.a, b: c.b, answer }) });
  if (!r.ok) throw new Error(await r.text()); S.check.conflicts.splice(k, 1); S.lastConflict = answer === 'none' ? null : c; renderLearn();
  toast(answer === 'none' ? 'noted — not a conflict' : `${answer === 'a' ? c.b : c.a} marked superseded`, 'ok'); } catch (e) { toast(e.message, 'err'); } }
async function undoConflict() { const c = S.lastConflict; if (!c) return; try { await fetch('/api/brain/conflict', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ a: c.a, b: c.b, answer: 'undo' }) }); S.lastConflict = null; toast('undone', 'ok'); openCheck(); } catch (e) { toast(e.message, 'err'); } }
async function mergeLearn(keep, drop) { try { const r = await fetch('/api/brain/learnings/merge', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ keep, drop }) }); if (!r.ok) throw new Error(await r.text()); S.check.items = S.check.items.filter(x => x.id !== drop); toast('merged', 'ok'); pollLearn(); } catch (e) { toast(e.message, 'err'); } }
async function pollThemes() { try { S.themes = (await get('/api/brain/evolve')).themes || []; renderLearn(); } catch (e) {} }
async function evolveTheme(ids, btn) { if (btn) { btn.disabled = true; btn.textContent = 'drafting…'; }
  try { const r = await fetch('/api/brain/evolve', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids: ids.split(',') }) });
    if (!r.ok) throw new Error(await r.text()); const j = await r.json(); toast(`drafted ${(j.scan || {}).name || 'a skill'} — review it in Settings → Skills & MCP`, 'ok'); pollThemes();
  } catch (e) { toast('draft failed: ' + e.message, 'err'); if (btn) { btn.disabled = false; btn.textContent = 'make a skill'; } } }
async function rmLearn(ids, mode, all) {
  if (all && !confirm(`${mode === 'delete' ? 'Delete' : 'Archive'} every learning (filed and waiting)? Undo is available until the next change.`)) return;
  if (!all && mode === 'delete' && !confirm('Delete this learning?')) return;
  try { const r = await fetch('/api/brain/learnings/remove', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, mode, all: !!all }) });
    if (!r.ok) throw new Error(await r.text()); const j = await r.json(); S.canUndo = true;
    toast(`${mode === 'delete' ? 'deleted' : 'archived'} ${j.removed + j.proposed_removed} — undo is in the learnings panel`, 'ok'); pollLearn(); pollLive();
  } catch (e) { toast(e.message, 'err'); } }
async function restoreLearn(ids, all) {
  if (all && !confirm('Restore every archived learning?')) return;
  try { const r = await fetch('/api/brain/learnings/restore', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ids, all: !!all }) });
    if (!r.ok) throw new Error(await r.text()); const j = await r.json(); S.canUndo = true; toast(`restored ${j.restored}`, 'ok'); pollLearn(); pollLive();
  } catch (e) { toast(e.message, 'err'); } }
async function undoLearn() { try { const r = await fetch('/api/brain/learnings/undo', { method: 'POST' }); if (!r.ok) throw new Error(await r.text()); S.canUndo = false; toast('restored', 'ok'); pollLearn(); pollLive(); } catch (e) { toast(e.message, 'err'); } }
async function decideLearn(id, a) { try { const r = await fetch(`/api/brain/learnings/${id}/${a}`, { method: 'POST' }); if (!r.ok) throw new Error(await r.text()); toast(a === 'verify' ? 'filed as a learning' : 'dropped', a === 'verify' ? 'ok' : ''); pollLearn(); pollLive(); } catch (e) { toast(e.message, 'err'); } }
(function () {
  const log = document.querySelector('.dk[data-p="log"]');
  if (!log || document.getElementById('p-learn')) return;
  log.insertAdjacentHTML('afterend', "<button type=\"button\" class=\"dk\" data-p=\"learn\" data-t=\"learnings\">LEARNINGS<b id=\"bd-learn\" hidden></b></button>");
  document.getElementById('p-log').insertAdjacentHTML('afterend', "  <div class=\"db\" id=\"p-learn\" hidden><div class=\"th\"><span class=\"hl\">learnings \u00b7 to check</span><span class=\"mono\" id=\"learn-t\"></span></div><div id=\"learn-b\"><div class=\"empty\">loading\u2026</div></div></div>");
  const b = document.querySelector('.dk[data-p="learn"]'); b.onclick = () => openPanel('learn');
  if (document.body.dataset.p === 'learn') { document.getElementById('p-learn').hidden = false; document.getElementById('dr-t').textContent = 'learnings'; b.classList.add('on'); }
  if (location.hash === '#check') setTimeout(() => { try { openPanel('learn'); } catch (e) {} openCheck(); }, 600);
  pollLearn(); setTimeout(pollThemes, 1500); setInterval(pollLearn, 20000); setInterval(pollThemes, 120000);
})();
AFK.on('brain.vitals', (v) => `<div><div class="n" style="color:var(--green)">+${v.learnings_today || 0}</div><div class="l">learnings today${v.learnings_proposed ? ` · ${v.learnings_proposed} to check` : ''}</div></div>`);

(function () {   // v0.80.18 SKILLS panel: read / edit each skill, and the audit of skills and learnings
  const lg = document.querySelector('.dk[data-p="learn"]') || document.querySelector('.dk[data-p="log"]');
  if (!lg || document.getElementById('p-skills')) return;
  lg.insertAdjacentHTML('afterend', '<button type="button" class="dk" data-p="skills" data-t="skills · audit">SKILLS</button>');
  document.getElementById('p-log').insertAdjacentHTML('afterend', '<div class="db" id="p-skills" hidden><div id="sk-audit-b" data-skaudit></div><div class="th" style="margin-top:14px"><span class="hl">skills in this project</span></div><div id="sk-list-b"><div class="empty">loading…</div></div></div>');
  const b = document.querySelector('.dk[data-p="skills"]');
  b.onclick = () => { openPanel('skills'); if (typeof skAuditPanel === 'function') { skAuditPanel('sk-audit-b'); skList('sk-list-b'); } };
  if (document.body.dataset.p === 'skills') { document.getElementById('p-skills').hidden = false; b.classList.add('on'); skAuditPanel('sk-audit-b'); skList('sk-list-b'); }
  if (location.hash === '#audit') setTimeout(() => b.click(), 600);
})();
