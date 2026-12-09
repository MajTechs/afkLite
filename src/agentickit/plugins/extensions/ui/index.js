/* Settings → Skills & MCP (plugin) — moved out of the dashboard shell in v0.62.1; uses the shell's helpers (apiGet, apiPost, toast, escape). */
// v0.24: Settings → Skills — stack, catalog (installed / fits), upstream updates with diffs
async function loadSkillsPanel(checkResult) {
  const el = document.getElementById('skills-panel'); if (!el) return;
  let d; try { d = await apiGet('/api/skills'); } catch (e) { el.innerHTML = `<div class="shint">skills: ${escape(e.message)}</div>`; return; }
  const st = d.stack || {};
  const cmd = (k) => st[k] ? `<code>${escape(st[k])}</code>` : '<span class="text-ink-500">—</span>';
  const rows = (d.catalog || []).map(c => `<tr><td>${c.installed ? '✓' : (c.fits ? '<span title="fits this project; press sync">○</span>' : '')}</td>
      <td class="mono">${escape(c.name)}</td><td class="text-ink-500">${escape(c.source)}</td>
      <td class="text-ink-500">${c.when && c.when.always ? 'always' : escape(((c.when || {}).stacks || []).join(', '))}</td>
      <td class="text-ink-500">${escape(c.adapted || '')}</td></tr>`).join('');
  const lc = d.last_check || {};
  const ups = (checkResult && checkResult.updates) || [];
  const upHtml = checkResult ? (ups.length ? ups.map(u => `<div class="sfield"><div class="slabel">${escape(u.name)} · ${escape(u.from.slice(0,7))} → ${escape(u.to.slice(0,7))} <span class="text-ink-500">${escape((u.date || '').slice(0,10))}</span>
        <button type="button" class="tb-btn" onclick="applySkillUpdate('${escape(u.name)}','${escape(u.to)}')">apply</button></div>
        ${u.adapted ? `<div class="shint text-warm-400">the kit adapted this skill (${escape(u.adapted)}) — applying the upstream version drops that change</div>` : ''}
        <pre class="mono" style="font-size:11px;max-height:260px;overflow:auto;white-space:pre">${escape(u.diff)}</pre></div>`).join('')
      : '<div class="shint">all vendored skills are current</div>') + ((checkResult.errors || []).length ? `<div class="shint">${escape(checkResult.errors.join('; '))}</div>` : '')
    : (lc.at ? `<div class="shint">last checked ${new Date(lc.at * 1000).toLocaleString()} · ${(lc.updates || []).length} update(s)${(lc.updates || []).length ? ': ' + escape(lc.updates.join(', ')) : ''}</div>` : '<div class="shint">never checked</div>');
  el.innerHTML = `<div class="slabel">Detected stack</div>
    <div class="shint">${escape((st.stacks || []).join(', ') || 'unknown')} · build ${cmd('build')} · test ${cmd('test')} · gate ${cmd('gate')}${(st.notes || []).length ? ' · ' + escape(st.notes.join('; ')) : ''}</div>
    <div class="flex gap-2 mt-2"><button type="button" class="tb-btn" onclick="syncSkills()">sync skills</button>
      <button type="button" class="tb-btn" onclick="checkSkillUpdates()">check for updates</button></div>
    <div id="skills-updates" class="mt-2">${upHtml}</div>
    <div class="slabel mt-3">Catalog</div>
    <table class="sgrid"><thead><tr><th></th><th>skill</th><th>source</th><th>installed when</th><th>adapted</th></tr></thead><tbody>${rows}</tbody></table>`;
}
// v0.28: Settings → Skills & MCP — usage verdicts, overrides, add (folder/git/zip/JSON), scan + Haiku review, install
const EXT = { data: null };
const _riskChip = (r) => `<span class="mono" style="padding:0 6px;border-radius:4px;border:1px solid currentColor;color:${r === 'high' ? 'var(--c-red,#e5484d)' : r === 'medium' ? 'var(--c-amber,#d4a017)' : 'var(--c-green,#3fb950)'}">${escape(r || '?')}</span>`;
const _verdictColor = { 'used': 'var(--c-green,#3fb950)', 'preloaded': 'var(--c-cyan,#38bdf8)', 'likely needed': 'var(--c-cyan,#38bdf8)', 'not needed': 'var(--c-amber,#d4a017)' };
async function loadExtPanel() {
  const el = document.getElementById('ext-panel'); if (!el) return;
  let d; try { d = await apiGet('/api/extensions'); } catch (e) { el.innerHTML = `<div class="shint">extensions: ${escape(e.message)}</div>`; return; }
  EXT.data = d;
  const sk = d.skills || [];
  const notNeeded = sk.filter(x => x.verdict === 'not needed' && x.override === 'on');
  const save = notNeeded.reduce((a, x) => a + Math.round((x.description || '').length / 4), 0);
  const total = sk.filter(x => x.override === 'on').reduce((a, x) => a + Math.round(x.listing_chars / 4), 0);
  const opt = (v, cur) => `<option value="${v}"${v === cur ? ' selected' : ''}>${v}</option>`;
  const rows = sk.map(x => `<tr><td class="mono">${typeof skEdit === 'function' ? `<button type="button" class="sk-link" title="read or edit SKILL.md" onclick="skEdit('${escape(x.name)}')">${escape(x.name)}</button>` : escape(x.name)}</td><td class="text-ink-500">${escape(x.source)}</td>
      <td class="mono text-ink-500" title="description chars ÷ 4, re-sent every turn">~${Math.round(x.listing_chars / 4)}</td>
      <td class="mono text-ink-500">${x.uses || 0}${x.last_used ? ' · ' + escape(x.last_used.slice(0, 10)) : ''}</td>
      <td title="${escape(x.why)}"><span style="color:${_verdictColor[x.verdict] || 'inherit'}">${escape(x.verdict)}</span><div class="text-ink-500" style="font-size:11px">${escape(x.why)}</div></td>
      <td><select onchange="setSkillOverride('${escape(x.name)}', this.value)">${['on', 'name-only', 'user-invocable-only', 'off'].map(v => opt(v, x.override)).join('')}</select></td></tr>`).join('');
  const mcp = (d.mcp || []).map(m => `<tr><td class="mono">${escape(m.name)}</td><td class="text-ink-500 mono">${escape(m.scan.type)} ${escape(m.scan.url || m.scan.command)}</td>
      <td>${_riskChip(m.scan.risk)}</td>
      <td><input type="checkbox" ${m.enabled ? 'checked' : ''} onchange="setMcp('${escape(m.name)}', {enabled: this.checked})"></td>
      <td><input class="mono" style="width:16em" value="${escape((m.stages || []).join(', '))}" placeholder="all stages" title="comma-separated roles: coder, reviewer, qa, architect, researcher, manager…"
        onchange="setMcp('${escape(m.name)}', {stages: this.value.split(',').map(s => s.trim()).filter(Boolean)})"></td></tr>`).join('');
  const staged = (d.staged || []).map(_stagedCard).join('');
  el.innerHTML = `<div class="slabel">Loaded skills <span class="text-ink-500">· last ${d.days} days · ~${total} tokens of listing on every turn</span></div>
    <div class="shint">name-only keeps a skill listed by name (the agent can still load it), off hides it. Nothing is deleted. Applies from the next run. Each stage also loads only what its role needs (skills.per_stage): the rest are name-only in that session.</div>
    ${notNeeded.length ? `<div class="mt-2"><button type="button" class="tb-btn" onclick="applySkillSuggestions()">set ${notNeeded.length} "not needed" to name-only (~${save} tokens less per turn)</button></div>` : ''}
    <table class="sgrid mt-2"><thead><tr><th>skill</th><th>source</th><th>tokens</th><th>uses</th><th>verdict</th><th>load</th></tr></thead><tbody>${rows || '<tr><td colspan="6" class="text-ink-500">no project skills</td></tr>'}</tbody></table>
    ${staged ? `<div class="slabel mt-3">Waiting for your decision</div>${staged}` : ''}
    ${(d.suggestions || []).length ? `<div class="slabel mt-3">Suggested for this project</div>
      <div class="shint">Not installed; they fit the stack or your open tickets. Staging runs the same scan as any other skill.</div>
      <table class="sgrid mt-1"><tbody>${d.suggestions.map(x => `<tr><td class="mono">${escape(x.name)}</td><td class="text-ink-500">${escape(x.source)}</td>
        <td class="text-ink-500">${escape(x.why)}</td><td><button type="button" class="tb-btn" onclick="stageExt({from:'catalog', value:'${escape(x.name)}'})">stage</button></td></tr>`).join('')}</tbody></table>` : ''}
    <div class="slabel mt-3">Add a skill</div>
    <div class="shint">Everything is staged first: a static scan runs at once, Haiku can review it for this project, high risk stays out until you approve it.</div>
    <div class="flex gap-2 mt-2 flex-wrap"><input id="ext-path" class="mono" style="flex:1;min-width:14em" placeholder="local folder, e.g. C:\\skills\\my-skill">
      <button type="button" class="tb-btn" onclick="stageExt({from:'path', value: document.getElementById('ext-path').value})">stage folder</button></div>
    <div class="flex gap-2 mt-2 flex-wrap"><input id="ext-git" class="mono" style="flex:2;min-width:14em" placeholder="https://github.com/owner/repo">
      <input id="ext-ref" class="mono" style="width:8em" placeholder="ref (optional)"><input id="ext-sub" class="mono" style="width:10em" placeholder="subfolder (optional)">
      <button type="button" class="tb-btn" onclick="stageExt({from:'git', value: document.getElementById('ext-git').value, ref: document.getElementById('ext-ref').value, subdir: document.getElementById('ext-sub').value})">stage from git</button></div>
    <div class="flex gap-2 mt-2"><input id="ext-zip" type="file" accept=".zip"><button type="button" class="tb-btn" onclick="stageZip()">stage zip</button></div>
    <div class="slabel mt-3">MCP servers <span class="text-ink-500">· project .mcp.json · empty stages = every stage</span></div>
    <table class="sgrid"><thead><tr><th>server</th><th>runs</th><th>risk</th><th>on</th><th>stages</th></tr></thead><tbody>${mcp || '<tr><td colspan="5" class="text-ink-500">none yet</td></tr>'}</tbody></table>
    <textarea id="ext-mcp" class="mono mt-2" rows="5" style="width:100%" placeholder='{"mcpServers": {"github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github@2025.4.8"], "env": {"GITHUB_TOKEN": "..."}}}}'></textarea>
    <div class="flex gap-2 mt-1"><button type="button" class="tb-btn" onclick="stageExt({kind:'mcp', from:'json', value: document.getElementById('ext-mcp').value})">stage MCP config</button>
      <span class="shint">secrets written inline move to .agentickit/secrets.env on install</span></div>`;
}
function _stagedCard(it) {
  const sc = it.scan || {}, rv = it.review;
  const name = it.kind === 'mcp' ? it.name : sc.name;
  const fs = (sc.findings || []).map(f => `<div class="mono" style="font-size:11px"><span style="color:${f.sev === 'high' ? 'var(--c-red,#e5484d)' : f.sev === 'medium' ? 'var(--c-amber,#d4a017)' : 'inherit'}">${escape(f.sev)}</span> ${escape(f.rule)} · ${escape(f.where)} — ${escape(f.text)}</div>`).join('') || '<div class="shint">static scan: nothing found</div>';
  const high = sc.risk === 'high' || (rv && rv.risk === 'high');
  const rvHtml = rv ? `<div class="shint mt-1">Haiku: <b>${escape(rv.useful)}</b> · load ${escape(rv.load)}${(rv.stages || []).length ? ' (' + escape(rv.stages.join(', ')) + ')' : ''} · risk ${_riskChip(rv.risk)}${rv.error ? ' · ' + escape(rv.error) : ''}<div>${(rv.reasons || []).map(r => '· ' + escape(r)).join('<br>')}</div></div>`
    : `<button type="button" class="tb-btn mt-1" onclick="reviewExt('${it.id}', this)">review with Haiku (~1¢)</button>`;
  return `<div class="sfield" style="border:1px solid var(--c-line,#333);border-radius:6px;padding:8px">
    <div class="slabel">${escape(it.kind)} · <span class="mono">${escape(name)}</span> · static risk ${_riskChip(sc.risk)} <span class="text-ink-500">${escape(it.origin)}</span></div>
    ${sc.description ? `<div class="shint">${escape(sc.description)}</div>` : ''}${fs}${rvHtml}
    <div class="flex gap-2 mt-2 items-center">${high ? `<label class="shint"><input type="checkbox" id="ok-${it.id}"> I read the findings — install anyway</label>` : ''}
      <button type="button" class="tb-btn primary" onclick="installExt('${it.id}', ${high})">install</button>
      <button type="button" class="tb-btn" onclick="discardExt('${it.id}')">discard</button></div></div>`;
}
async function setSkillOverride(name, value) {
  try { await apiPost('/api/extensions/skills/override', { name, value }); toast(`${name}: ${value} from the next run`, 'ok'); loadExtPanel(); }
  catch (e) { toast('failed: ' + e.message, 'err'); }
}
async function applySkillSuggestions() {
  try { const r = await apiPost('/api/extensions/skills/apply-suggestions', {}); toast(`${(r.changed || []).length} skill(s) now name-only`, 'ok'); loadExtPanel(); }
  catch (e) { toast('failed: ' + e.message, 'err'); }
}
async function setMcp(name, body) {
  try { await apiPost('/api/extensions/mcp/' + encodeURIComponent(name), body); toast(`${name} updated`, 'ok'); }
  catch (e) { toast('failed: ' + e.message, 'err'); }
}
async function stageExt(body) {
  if (!String(body.value || '').trim()) { toast('nothing to stage', 'err'); return; }
  try { const r = await apiPost('/api/extensions/stage', body); toast(`staged ${(r.staged || []).length} item(s) — read the scan below`, 'ok'); loadExtPanel(); }
  catch (e) { toast('stage failed: ' + e.message, 'err'); }
}
async function stageZip() {
  const f = (document.getElementById('ext-zip').files || [])[0]; if (!f) { toast('pick a zip', 'err'); return; }
  const buf = new Uint8Array(await f.arrayBuffer()); let bin = ''; for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  stageExt({ from: 'zip', value: f.name, filename: f.name, zip_b64: btoa(bin) });
}
async function reviewExt(id, btn) {
  if (btn) { btn.disabled = true; btn.textContent = 'Haiku is reading…'; }
  try { await apiPost(`/api/extensions/${id}/review`, {}); } catch (e) { toast('review failed: ' + e.message, 'err'); }
  loadExtPanel();
}
async function installExt(id, high) {
  const ok = high ? !!(document.getElementById('ok-' + id) || {}).checked : false;
  if (high && !ok) { toast('high risk: tick the box after reading the findings', 'err'); return; }
  try { const r = await apiPost(`/api/extensions/${id}/install`, { approve_high: ok });
    toast(r.ok ? `installed ${r.name}${(r.secrets_moved || []).length ? ' · secrets moved: ' + r.secrets_moved.join(', ') : ''}` : (r.reason || 'blocked'), r.ok ? 'ok' : 'err'); loadExtPanel();
  } catch (e) { toast('install failed: ' + e.message, 'err'); }
}
async function discardExt(id) {
  try { await apiPost(`/api/extensions/${id}/discard`, {}); loadExtPanel(); } catch (e) { toast('failed: ' + e.message, 'err'); }
}
async function syncSkills() {
  try { const r = await apiPost('/api/skills/sync', {});
    const ch = (r.rows || []).filter(x => x.action !== 'current');
    toast(ch.length ? `skills: ${ch.map(x => x.action + ' ' + x.name).join(', ')}` : 'skills already current', 'ok'); loadSkillsPanel();
  } catch (e) { toast('sync failed: ' + e.message, 'err'); }
}
async function checkSkillUpdates() {
  const u = document.getElementById('skills-updates'); if (u) u.innerHTML = '<div class="shint">checking GitHub…</div>';
  try { loadSkillsPanel(await apiPost('/api/skills/check', {})); } catch (e) { toast('check failed: ' + e.message, 'err'); }
}
async function applySkillUpdate(name, ref) {
  try { const r = await apiPost('/api/skills/apply', { name, ref });
    toast(r.ok ? `${name}: ${r.action}${(r.kept || []).length ? ' — you had edited it; new version saved as *.agentickit-new' : ''}` : (r.error || 'failed'), r.ok ? 'ok' : 'err'); loadSkillsPanel();
  } catch (e) { toast('apply failed: ' + e.message, 'err'); }
}
AFK.on('settings.html', (tab) => tab === 'skills' ? '<div id="ext-panel" class="sfield"><div class="shint">loading…</div></div><div id="skills-panel" class="sfield"><div class="shint">loading…</div></div>' : '');
AFK.on('settings.after', (tab) => { if (tab === 'skills') { loadExtPanel(); loadSkillsPanel();
  if (typeof skAuditPanel === 'function') { const sp = document.getElementById('ext-panel'); if (sp && !document.getElementById('sk-audit')) sp.insertAdjacentHTML('beforebegin', '<div id="sk-audit" class="sfield" data-skaudit></div>'); skAuditPanel('sk-audit'); } } });
