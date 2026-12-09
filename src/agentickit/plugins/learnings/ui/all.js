/* v0.80.18 skills and learnings: read and edit a skill (any page), the list of skills, and the model audit — its
 * report of findings you accept or reject. Self-contained: works on the dashboard, the settings and the brain page. */
const SKX = { rep: null, busy: false };
function _skEsc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
async function _skReq(method, url, body) {
  const r = await fetch(url, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); let j = {}; try { j = t ? JSON.parse(t) : {}; } catch (e) { j = { detail: t }; }
  if (!r.ok) throw new Error(j.detail || ('HTTP ' + r.status)); return j; }
function _skToast(m, k) { try { if (typeof toast === 'function') return toast(m, k); } catch (e) {} console.log('[skills]', m); }

async function skEdit(name) {
  let d; try { d = await _skReq('GET', `/api/extensions/skills/${encodeURIComponent(name)}/text`); } catch (e) { _skToast('could not open the skill: ' + e.message, 'err'); return; }
  const m = document.createElement('div');
  m.className = 'sk-modal'; m.setAttribute('role', 'dialog'); m.setAttribute('aria-modal', 'true'); m.setAttribute('aria-label', 'skill ' + name);
  m.innerHTML = `<div class="sk-box"><div class="sk-h"><b>${_skEsc(name)}</b><span class="sk-p">${_skEsc(d.path)}</span><span style="flex:1"></span>
      <button type="button" class="sk-b" data-mode>edit</button><button type="button" class="sk-b" data-x aria-label="close">✕</button></div>
    ${(d.files || []).length > 1 ? `<div class="sk-f">files in its folder: ${d.files.map(_skEsc).join(' · ')}</div>` : ''}
    <pre class="sk-t" tabindex="0">${_skEsc(d.text)}</pre>
    <textarea class="sk-e" hidden spellcheck="false" aria-label="SKILL.md text">${_skEsc(d.text)}</textarea>
    <div class="sk-foot" hidden><span class="sk-hint">Saved to SKILL.md (the old text is kept as SKILL.md.bak). Applies from the next run.</span><span style="flex:1"></span>
      <button type="button" class="sk-b" data-cancel>cancel</button><button type="button" class="sk-b go" data-save>save</button></div></div>`;
  document.body.appendChild(m);
  const pre = m.querySelector('.sk-t'), ta = m.querySelector('.sk-e'), foot = m.querySelector('.sk-foot'), mode = m.querySelector('[data-mode]');
  const edit = (on) => { pre.hidden = on; ta.hidden = !on; foot.hidden = !on; mode.hidden = on; if (on) ta.focus(); };
  const close = () => { if (!ta.hidden && ta.value !== d.text && !confirm('Discard your changes?')) return; m.remove(); };
  mode.onclick = () => edit(true);
  m.querySelector('[data-cancel]').onclick = () => { ta.value = d.text; edit(false); };
  m.querySelector('[data-x]').onclick = close;
  m.querySelector('[data-save]').onclick = async (ev) => { const b = ev.currentTarget; b.disabled = true;
    try { const r = await _skReq('PUT', `/api/extensions/skills/${encodeURIComponent(name)}/text`, { text: ta.value, mtime: d.mtime });
      d.text = ta.value; d.mtime = r.mtime; pre.textContent = d.text; edit(false); _skToast(`${name} saved`, 'ok'); }
    catch (e) { _skToast('not saved: ' + e.message, 'err'); } b.disabled = false; };
  m.addEventListener('click', (e) => { if (e.target === m) close(); });
  m.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } });
  mode.focus();
}

async function skAuditPanel(el) {
  el = typeof el === 'string' ? document.getElementById(el) : el; if (!el) return;
  let d; try { d = await _skReq('GET', '/api/audit'); } catch (e) { el.innerHTML = `<div class="sk-hint">audit: ${_skEsc(e.message)}</div>`; return; }
  SKX.rep = d.latest; const r = d.latest, s = d.settings || {};
  const pend = r ? (r.findings || []).filter(f => f.state === 'pending') : [];
  const done = r ? (r.findings || []).filter(f => f.state !== 'pending') : [];
  const when = (t) => t ? new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '';
  const tgt = (f) => f.kind === 'skill' ? `<button type="button" class="sk-link" onclick="skEdit('${_skEsc(f.target)}')">${_skEsc(f.target)}</button>` : `<span class="sk-m">${_skEsc(f.target)}</span>`;
  const card = (f) => `<div class="sk-card"><div class="sk-ch"><span class="sk-k">${_skEsc(f.kind)} · ${_skEsc(f.action)}${f.category ? ' · ' + _skEsc(f.category) : ''}</span>${tgt(f)}</div>
      ${f.what ? `<div class="sk-w">${_skEsc(f.what)}</div>` : ''}${f.action === 'merge' ? `<div class="sk-w">into ${_skEsc(f.merge_with)}: ${_skEsc(f.with_text || '')}</div>` : ''}
      <div class="sk-r">${_skEsc(f.reason)}</div>
      ${f.state === 'pending' ? `<div class="sk-act"><button type="button" class="sk-b go" onclick="skDecide('${r.id}',${f.n},'accept',this)">accept — ${f.kind === 'skill' ? 'remove the skill' : f.action === 'merge' ? 'merge' : 'archive it'}</button><button type="button" class="sk-b" onclick="skDecide('${r.id}',${f.n},'reject',this)">reject — keep it</button></div>`
        : `<div class="sk-hint">${_skEsc(f.state)}${f.done ? ' · ' + _skEsc(f.done) : ''}</div>`}</div>`;
  el.innerHTML = `<div class="sk-ah"><b>Audit skills and learnings</b><span style="flex:1"></span>
      <label class="sk-hint">schedule <select id="sk-sch" aria-label="audit schedule">${['off', 'daily', 'weekly'].map(v => `<option${v === s.schedule ? ' selected' : ''}>${v}</option>`).join('')}</select></label>
      <button type="button" class="sk-b go" id="sk-run"${d.running ? ' disabled' : ''}>${d.running ? 'auditing…' : 'audit now'}</button></div>
    <div class="sk-hint">${_skEsc(s.model || 'a model')} reads every skill and every learning agents read and lists what looks deprecated, redundant or wrong for this project. Nothing changes until you accept a finding; a removed skill moves to .agentickit/skills-removed/, a learning is archived — both restorable.</div>
    ${r ? `<div class="sk-hint" style="margin-top:8px">last audit ${_skEsc(when(r.at))} · ${r.skills} skills, ${r.learnings} learnings${r.cost_usd ? ' · $' + Number(r.cost_usd).toFixed(2) : ''}${r.error ? ` · <span style="color:var(--c-red,#ff7a5c)">${_skEsc(r.error)}</span>` : ''}</div>
      ${r.summary ? `<div class="sk-sum">${_skEsc(r.summary)}</div>` : ''}
      ${pend.length ? pend.map(card).join('') : (r.error ? '' : '<div class="sk-hint">nothing waiting — every finding is decided.</div>')}
      ${done.length ? `<details class="sk-done"><summary>decided · ${done.length}</summary>${done.map(card).join('')}</details>` : ''}` : '<div class="sk-hint" style="margin-top:8px">no audit yet.</div>'}`;
  el.querySelector('#sk-run').onclick = async (ev) => { const b = ev.currentTarget; b.disabled = true; b.textContent = 'auditing… (up to a few minutes)';
    try { const rr = await _skReq('POST', '/api/audit/run'); _skToast(rr.error ? 'audit failed: ' + rr.error : `audit done: ${(rr.findings || []).length} finding(s)`, rr.error ? 'err' : 'ok'); }
    catch (e) { _skToast('audit: ' + e.message, 'err'); } skAuditPanel(el); };
  el.querySelector('#sk-sch').onchange = async (ev) => { try { await _skReq('PUT', '/api/settings', { values: { 'skill_audit.schedule': ev.target.value } }); _skToast('audit schedule: ' + ev.target.value, 'ok'); } catch (e) { _skToast(e.message, 'err'); } };
}
async function skDecide(rid, n, verdict, btn) {
  if (btn) btn.disabled = true;
  try { const r = await _skReq('POST', `/api/audit/${rid}/${n}/${verdict}`); _skToast(r.ok ? (verdict === 'accept' ? (r.done || 'done') : 'kept') : (r.error || 'not changed'), r.ok ? 'ok' : 'warn'); }
  catch (e) { _skToast(e.message, 'err'); if (btn) btn.disabled = false; return; }
  const el = btn && btn.closest('[data-skaudit]'); if (el) skAuditPanel(el);
}
async function skList(el) {
  el = typeof el === 'string' ? document.getElementById(el) : el; if (!el) return;
  let d; try { d = await _skReq('GET', '/api/extensions'); } catch (e) { el.innerHTML = `<div class="sk-hint">skills: ${_skEsc(e.message)}</div>`; return; }
  const sk = d.skills || [];
  el.innerHTML = sk.length ? sk.map(x => `<div class="sk-card"><div class="sk-ch"><button type="button" class="sk-link" onclick="skEdit('${_skEsc(x.name)}')">${_skEsc(x.name)}</button><span class="sk-k">${_skEsc(x.source)} · ${_skEsc(x.verdict)}${x.uses ? ' · used ' + x.uses + '×' : ''}</span></div><div class="sk-w">${_skEsc(x.description)}</div></div>`).join('')
    : '<div class="sk-hint">no skills installed in this project.</div>';
}
(function () {
  if (document.getElementById('sk-css')) return;
  const st = document.createElement('style'); st.id = 'sk-css';
  st.textContent = `.sk-modal{position:fixed;inset:0;z-index:200;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;padding:16px}
.sk-box{width:min(900px,100%);max-height:calc(100vh - 32px);display:flex;flex-direction:column;gap:8px;background:var(--gl-modal,#0d1a22);border:1px solid var(--gl-line,#244);border-radius:14px;padding:14px;color:inherit}
.sk-h{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.sk-p,.sk-f,.sk-hint{font-size:12px;opacity:.7}.sk-t,.sk-e{flex:1;min-height:240px;overflow:auto;margin:0;white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.5 'Geist Mono',ui-monospace,monospace;background:rgba(255,255,255,.03);border:1px solid var(--gl-line,#244);border-radius:10px;padding:12px;color:inherit}
.sk-e{resize:vertical;min-height:50vh}.sk-foot,.sk-act,.sk-ah{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.sk-b{min-height:32px;padding:4px 12px;border-radius:8px;border:1px solid var(--gl-line,#2a4a5a);background:transparent;color:inherit;font:inherit;font-size:12px;cursor:pointer}.sk-b.go{border-color:var(--c-cyan,#5ce1ff);color:var(--c-cyan,#5ce1ff)}.sk-b:disabled{opacity:.5;cursor:default}
.sk-link{background:none;border:0;padding:0;color:var(--c-cyan,#5ce1ff);font:inherit;font-family:'Geist Mono',ui-monospace,monospace;cursor:pointer;text-decoration:underline;text-underline-offset:2px}
.sk-card{border:1px solid var(--gl-line,#244);border-radius:10px;padding:10px;margin-top:8px;display:flex;flex-direction:column;gap:6px;min-width:0}.sk-ch{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.sk-k{font-size:11px;letter-spacing:.04em;text-transform:uppercase;opacity:.75}.sk-w{font-size:12px;opacity:.8;overflow-wrap:anywhere}.sk-r{font-size:13px;overflow-wrap:anywhere}.sk-m{font-family:'Geist Mono',ui-monospace,monospace;font-size:12px}
.sk-sum{margin-top:6px;font-size:13px}.sk-done summary{cursor:pointer;font-size:12px;opacity:.75;margin-top:10px}`;
  document.head.appendChild(st);
})();
