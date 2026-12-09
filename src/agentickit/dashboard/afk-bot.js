/* v0.76.1 AFK — the kit assistant as a small floating robot on every page.
   Drag it anywhere (it stays there, per browser); drag it to the middle and drop it on ✕ to hide it — bring it back
   from the chat's AFK tab ("show AFK on the page"). Its eyes follow the cursor and the head turns a little toward it;
   it blinks now and then; a different greeting on every hover; click opens the chat on AFK. While AFK is answering
   its lights pulse fast. Nothing here needs the network except one check that the assistant feature is on. */
(function () {
  'use strict';
  if (window.afkBot) return;
  const KEY = 'afk-bot';
  const HI = [
    "Beep boop. Reactor's warm, coffee's not. What are we shipping today?",
    "Your backlog called. It misses you. Want me to add something?",
    "I don't sleep, I just wait for merges. Ask me anything about the kit.",
    "Fun fact: I can pause the queue faster than you can say \"wait\".",
    "Tickets in, merged code out. Need a hand with either end?",
    "I've read every ticket on this board. Twice. What's up?",
    "Something needs you? Probably. Want me to dig it out?",
    "Ask me to write a ticket — short title, real acceptance lines, pinky promise.",
    "All systems nominal. Mostly. Ask me what isn't.",
    "Hi! I run the kit with you. I won't touch your code — I'll just nag it.",
  ];
  const CSS = `
  #afk-bot { position: fixed; width: 76px; height: 76px; z-index: 45; cursor: grab; touch-action: none; user-select: none; -webkit-user-select: none;
    filter: drop-shadow(0 10px 18px rgb(0 0 0 / .45)); transition: transform .18s; outline: none; --eye: #5ee7ff; --head1: #f4f8fb; --head2: #b9c7d2; }
  html.light #afk-bot { --head1: #ffffff; --head2: #c9d5de; filter: drop-shadow(0 8px 14px rgb(20 40 60 / .25)); }
  #afk-bot:focus-visible { box-shadow: 0 0 0 2px var(--c-cyan, #5ee7ff); border-radius: 50%; }
  #afk-bot.drag { cursor: grabbing; transform: scale(1.08); }
  #afk-bot:hover:not(.drag) { transform: translateY(-2px); }
  #afk-bot svg { width: 100%; height: 100%; overflow: visible; display: block; }
  /* v0.80.22 phones: smaller and see-through until touched, so it covers less of the row under it */
  @media (max-width: 699px) { #afk-bot { width: 52px; height: 52px; opacity: .8; } #afk-bot:hover, #afk-bot.drag { opacity: 1; } }
  #afk-bot .head { transform-box: view-box; transform-origin: 50% 60%; transition: transform .12s ease-out; }
  #afk-bot .eyes { transition: transform .1s ease-out; }
  #afk-bot .lid { transform-box: fill-box; transform-origin: 50% 50%; }
  #afk-bot.blink .lid { animation: afkb-blink .16s ease-in-out; }
  #afk-bot .glow { animation: afkb-glow 3.6s ease-in-out infinite; }
  #afk-bot.busy .glow { animation-duration: .7s; }
  @keyframes afkb-blink { 0%, 100% { transform: scaleY(1); } 50% { transform: scaleY(.08); } }
  @keyframes afkb-glow { 0%, 100% { opacity: .55; } 50% { opacity: 1; } }
  /* v0.76.11 idle life: when the cursor is still, now and then it looks around, yawns, wiggles its antenna, hops, whistles or
     tilts its head; after a while with nothing happening it dozes off (zzz) and wakes with a start when you move */
  #afk-bot .ant { transform-box: view-box; transform-origin: 50% 14%; } #afk-bot .yawn { transform-box: fill-box; transform-origin: 50% 30%; transform: scale(0); }
  #afk-bot svg { transform-origin: 50% 100%; } #afk-bot .fx { position: absolute; left: 62%; top: -6px; font: 600 13px 'Geist Mono', monospace; color: var(--eye); pointer-events: none; white-space: nowrap; opacity: 0; }
  #afk-bot.i-look .eyes { animation: afki-look 2.4s ease-in-out; }
  @keyframes afki-look { 0%, 100% { transform: none; } 20%, 35% { transform: translate(-11px, 1px); } 55%, 70% { transform: translate(11px, 1px); } 85% { transform: translate(0, -5px); } }
  #afk-bot.i-yawn .lid { animation: afki-squint 2.2s ease-in-out; } #afk-bot.i-yawn .yawn { animation: afki-yawn 2.2s ease-in-out; } #afk-bot.i-yawn .mouth { opacity: 0; }
  #afk-bot.i-yawn .head { animation: afki-back 2.2s ease-in-out; }
  @keyframes afki-squint { 0%, 100% { transform: scaleY(1); } 25%, 75% { transform: scaleY(.3); } }
  @keyframes afki-yawn { 0%, 100% { transform: scale(0); } 25%, 70% { transform: scale(1.5, 1.9); } }
  @keyframes afki-back { 0%, 100% { transform: none; } 30%, 70% { transform: rotate(-5deg) translateY(-1px); } }
  #afk-bot.i-wiggle .ant { animation: afki-wig 1.3s ease-in-out; }
  @keyframes afki-wig { 0%, 100% { transform: rotate(0); } 15% { transform: rotate(22deg); } 35% { transform: rotate(-18deg); } 55% { transform: rotate(12deg); } 75% { transform: rotate(-6deg); } }
  #afk-bot.i-hop svg { animation: afki-hop 1s ease-in-out; }
  @keyframes afki-hop { 0%, 100% { transform: none; } 15% { transform: scale(1.06, .9); } 35% { transform: translateY(-12px) scale(.96, 1.05); } 55% { transform: scale(1.05, .92); } 70% { transform: translateY(-5px); } }
  #afk-bot.i-whistle .mouth { opacity: 0; } #afk-bot.i-whistle .yawn { transform: scale(.7); } #afk-bot.i-whistle .head { animation: afki-sway 2.6s ease-in-out; }
  #afk-bot.i-whistle .fx, #afk-bot.sleep .fx { animation: afki-float 2.6s ease-out; }
  @keyframes afki-sway { 0%, 100% { transform: none; } 25% { transform: rotate(6deg); } 50% { transform: rotate(-5deg); } 75% { transform: rotate(4deg); } }
  @keyframes afki-float { 0% { opacity: 0; transform: translate(0, 6px); } 20% { opacity: 1; } 100% { opacity: 0; transform: translate(14px, -22px); } }
  #afk-bot.i-tilt .head { animation: afki-tilt 2.2s ease-in-out; } #afk-bot.i-tilt .eyes { animation: afki-up 2.2s ease-in-out; }
  @keyframes afki-tilt { 0%, 100% { transform: none; } 25%, 75% { transform: rotate(14deg); } }
  @keyframes afki-up { 0%, 100% { transform: none; } 25%, 75% { transform: translate(3px, -5px); } }
  #afk-bot.sleep .lid { transform: scaleY(.14); transition: transform .8s; } #afk-bot.sleep .head { transform: rotate(-7deg) translateY(2px) !important; transition: transform 1.2s; }
  #afk-bot.sleep .glow { animation-duration: 6s; } #afk-bot.sleep .fx { animation-iteration-count: infinite; animation-duration: 3s; }
  #afk-bot.wake svg { animation: afki-hop .6s ease-out; }
  @media (prefers-reduced-motion: reduce) { #afk-bot .glow { animation: none; } #afk-bot .head, #afk-bot .eyes { transition: none; } }
  #afk-bub { position: fixed; z-index: 46; width: 260px; background: var(--gl-bg, rgb(12 19 26 / .96)); border: 1px solid var(--gl-line, rgb(94 231 255 / .16));
    border-radius: 12px; padding: 10px 12px; font: 13px/1.45 'Geist', system-ui, sans-serif; color: rgb(var(--ink-100, 228 238 243));
    box-shadow: 0 12px 30px rgb(0 0 0 / .35); opacity: 0; transform: translateY(4px); pointer-events: none; transition: opacity .18s, transform .18s;
    backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px); }
  #afk-bub.show { opacity: 1; transform: none; }
  #afk-bub b { color: var(--c-cyan, #5ee7ff); font: 600 11px 'Geist Mono', monospace; letter-spacing: .14em; display: block; margin-bottom: 3px; }
  #afk-bub small { display: block; margin-top: 6px; font: 11px 'Geist Mono', monospace; color: rgb(var(--ink-500, 127 151 163)); }
  #afk-bin { position: fixed; left: 50%; top: 50%; width: 88px; height: 88px; margin: -44px 0 0 -44px; border-radius: 50%; z-index: 44; display: grid; place-items: center;
    border: 2px dashed rgb(var(--ink-500, 127 151 163)); color: rgb(var(--ink-400, 150 170 180)); font: 600 28px 'Geist Mono', monospace; background: rgb(0 0 0 / .28);
    opacity: 0; transform: scale(.7); pointer-events: none; transition: .2s; }
  #afk-bin small { position: absolute; top: 100%; margin-top: 8px; font: 11px 'Geist Mono', monospace; letter-spacing: .06em; white-space: nowrap; }
  #afk-bin.show { opacity: 1; transform: scale(1); }
  #afk-bin.hot { border-color: var(--c-red, #ff6b6b); color: var(--c-red, #ff6b6b); transform: scale(1.15); background: rgb(255 107 107 / .12); }`;
  const SVG = `<svg viewBox="0 0 100 100" aria-hidden="true"><defs>
    <radialGradient id="afkb-hd" cx="38%" cy="30%" r="75%"><stop offset="0" stop-color="var(--head1)"/><stop offset=".75" stop-color="var(--head2)"/><stop offset="1" stop-color="#8fa1ae"/></radialGradient>
    <linearGradient id="afkb-vs" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#13212c"/><stop offset="1" stop-color="#071018"/></linearGradient>
    <radialGradient id="afkb-ey"><stop offset="0" stop-color="#ffffff"/><stop offset=".35" stop-color="var(--eye)"/><stop offset="1" stop-color="var(--eye)" stop-opacity="0"/></radialGradient>
    <clipPath id="afkb-clip"><rect x="22" y="36" width="56" height="30" rx="15"/></clipPath></defs>
    <g class="head">
    <g class="ant"><line x1="50" y1="14" x2="50" y2="6" stroke="var(--head2)" stroke-width="2.5" stroke-linecap="round"/><circle class="glow" cx="50" cy="5" r="3.2" fill="var(--c-amber, #ffb547)"/></g>
    <rect x="7" y="40" width="9" height="22" rx="4.5" fill="#26333d"/><rect x="84" y="40" width="9" height="22" rx="4.5" fill="#26333d"/>
    <rect x="9.5" y="44" width="2" height="14" rx="1" fill="var(--eye)" class="glow"/><rect x="88.5" y="44" width="2" height="14" rx="1" fill="var(--eye)" class="glow"/>
    <ellipse cx="50" cy="52" rx="37" ry="36" fill="url(#afkb-hd)"/><ellipse cx="38" cy="30" rx="14" ry="6" fill="#fff" fill-opacity=".55" transform="rotate(-18 38 30)"/>
    <rect x="20" y="34" width="60" height="34" rx="17" fill="var(--eye)" fill-opacity=".3"/><rect x="22" y="36" width="56" height="30" rx="15" fill="url(#afkb-vs)"/>
    <g clip-path="url(#afkb-clip)"><path d="M24 44 Q50 34 76 44" stroke="#fff" stroke-opacity=".08" stroke-width="5" fill="none"/>
      <g class="eyes"><g class="lid"><circle cx="38" cy="51" r="9" fill="url(#afkb-ey)" class="glow"/><circle cx="38" cy="51" r="4.8" fill="var(--eye)"/><circle cx="36.6" cy="49.4" r="1.4" fill="#fff"/></g>
        <g class="lid"><circle cx="62" cy="51" r="9" fill="url(#afkb-ey)" class="glow"/><circle cx="62" cy="51" r="4.8" fill="var(--eye)"/><circle cx="60.6" cy="49.4" r="1.4" fill="#fff"/></g></g>
      <path class="mouth" d="M45 61 Q50 63 55 61" stroke="var(--eye)" stroke-opacity=".7" stroke-width="1.4" fill="none" stroke-linecap="round"/>
      <ellipse class="yawn" cx="50" cy="61" rx="3.6" ry="3" fill="#03080c" stroke="var(--eye)" stroke-opacity=".7" stroke-width="1.2"/></g></g></svg><span class="fx" aria-hidden="true"></span>`;

  const load = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}') || {}; } catch (e) { return {}; } };
  const save = (st) => { try { localStorage.setItem(KEY, JSON.stringify(st)); } catch (e) {} };
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  let st = load(), bot, bub, bin, eyes, head, last = -1, drag = null;
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

  function place(x, y) {
    const sz = innerWidth < 700 ? 60 : 84; x = Math.max(8, Math.min(x, innerWidth - sz)); y = Math.max(8, Math.min(y, innerHeight - sz));
    bot.style.left = x + 'px'; bot.style.top = y + 'px';
  }
  function onPage() { return !!document.getElementById('ch-text'); }   // the dashboard has the chat
  function open() {
    bub.classList.remove('show');
    if (onPage() && typeof window.openAfk === 'function') { window.openAfk(); return; }
    location.href = '/#afk';
  }
  function hi() {
    if (drag && drag.moved) return;
    let i; do { i = Math.floor(Math.random() * HI.length); } while (i === last && HI.length > 1); last = i;
    bub.innerHTML = `<b>AFK</b>${esc(HI[i])}<small>click to chat · drag me anywhere</small>`;
    const r = bot.getBoundingClientRect(), w = 260;
    bub.style.left = Math.max(12, Math.min(r.left + r.width / 2 - w / 2, innerWidth - w - 12)) + 'px';
    bub.style.top = (r.top > 150 ? r.top - 12 - bub.offsetHeight : r.bottom + 12) + 'px';
    bub.classList.add('show');
  }
  const IDLE_MS = 3000; let idleT = 0;
  function look(e) {   // eyes to the edge of the visor, head turns toward the cursor
    if (!bot || bot.style.display === 'none' || still()) return;
    const r = bot.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height * .52;
    const dx = e.clientX - cx, dy = e.clientY - cy, d = Math.hypot(dx, dy) || 1, k = Math.min(1, d / 220);
    eyes.style.transition = head.style.transition = ''; wakeUp();
    eyes.style.transform = `translate(${(dx / d) * 11 * k}px, ${(dy / d) * 5.5 * k}px)`;
    head.style.transform = `rotate(${(dx / d) * 9 * k}deg) translate(${(dx / d) * 2 * k}px, ${(dy / d) * 1.5 * k}px)`;
    clearTimeout(idleT); idleT = setTimeout(rest, IDLE_MS);
  }
  // ---- v0.76.11 idle life ----
  const ACTS = { look: 2400, yawn: 2200, wiggle: 1300, hop: 1000, whistle: 2600, tilt: 2200 }, SLEEP_MS = 45000;
  let actT = 0, sleepT = 0, lastAct = '', acting = false;
  const fx = (t) => { const f = bot && bot.querySelector('.fx'); if (f) f.textContent = t; };
  const free = () => bot && bot.style.display !== 'none' && !still() && !drag && !bot.classList.contains('busy') && !bub.classList.contains('show') && !document.hidden;
  function act() {
    if (!free() || bot.classList.contains('sleep')) { idleLoop(); return; }
    const names = Object.keys(ACTS).filter((n) => n !== lastAct), n = names[Math.floor(Math.random() * names.length)]; lastAct = n; acting = true;
    if (n === 'whistle') fx('♪ ♫'); bot.classList.add('i-' + n);
    setTimeout(() => { bot.classList.remove('i-' + n); acting = false; idleLoop(); }, ACTS[n] + 60);
  }
  function idleLoop() { clearTimeout(actT); actT = setTimeout(act, 4000 + Math.random() * 5000); }
  function doze() { if (free()) { fx('z z z'); bot.classList.add('sleep'); } }
  function wakeUp() {
    clearTimeout(actT); clearTimeout(sleepT);
    if (bot && bot.classList.contains('sleep')) { bot.classList.remove('sleep'); bot.classList.add('wake'); setTimeout(() => bot.classList.remove('wake'), 650); fx(''); }
    if (bot && !acting) for (const n of Object.keys(ACTS)) bot.classList.remove('i-' + n);
  }
  function rest() { if (eyes) { eyes.style.transition = head.style.transition = 'transform .6s ease-in-out'; eyes.style.transform = ''; head.style.transform = ''; } idleLoop(); clearTimeout(sleepT); sleepT = setTimeout(doze, SLEEP_MS); }   // cursor still for a few seconds: look straight ahead
  function blink() {
    if (bot) { bot.classList.add('blink'); setTimeout(() => bot.classList.remove('blink'), 170);
      if (Math.random() < .25) setTimeout(() => { bot.classList.add('blink'); setTimeout(() => bot.classList.remove('blink'), 170); }, 260); }
    setTimeout(blink, 2200 + Math.random() * 4200);
  }
  function show(on) {
    st = load(); st.hidden = !on; save(st);
    if (bot) bot.style.display = on ? '' : 'none';
    const box = document.getElementById('afk-show'); if (box) box.checked = !!on;
  }
  function mount() {
    const style = document.createElement('style'); style.textContent = CSS; document.head.appendChild(style);
    bot = document.createElement('div'); bot.id = 'afk-bot'; bot.setAttribute('role', 'button'); bot.tabIndex = 0;
    bot.setAttribute('aria-label', 'AFK, the kit assistant — open the chat'); bot.innerHTML = SVG;
    bub = document.createElement('div'); bub.id = 'afk-bub'; bub.setAttribute('role', 'status');
    bin = document.createElement('div'); bin.id = 'afk-bin'; bin.innerHTML = '✕<small>drop to hide AFK</small>';
    document.body.append(bin, bub, bot);
    eyes = bot.querySelector('.eyes'); head = bot.querySelector('.head');
    // first time: bottom-right, clear of the dashboard's side rail and the reactor's timeline (drag it anywhere after)
    place(st.x != null ? st.x : innerWidth - (innerWidth < 700 ? 64 : 170), st.y != null ? st.y : innerHeight - (innerWidth < 700 ? 120 : 180));
    if (st.hidden) bot.style.display = 'none';
    addEventListener('pointermove', look, { passive: true });
    addEventListener('resize', () => place(parseFloat(bot.style.left), parseFloat(bot.style.top)));
    bot.addEventListener('mouseenter', hi); bot.addEventListener('mouseleave', () => bub.classList.remove('show'));
    bot.addEventListener('focus', hi); bot.addEventListener('blur', () => bub.classList.remove('show'));
    bot.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
    bot.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      bot.setPointerCapture(e.pointerId);
      const r = bot.getBoundingClientRect(); drag = { ox: e.clientX - r.left, oy: e.clientY - r.top, sx: e.clientX, sy: e.clientY, moved: false };
    });
    bot.addEventListener('pointermove', (e) => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) < 5) return;
      drag.moved = true; bot.classList.add('drag'); bub.classList.remove('show'); bin.classList.add('show');
      place(e.clientX - drag.ox, e.clientY - drag.oy);
      const b = bin.getBoundingClientRect(), r = bot.getBoundingClientRect();
      bin.classList.toggle('hot', Math.hypot(r.left + r.width / 2 - (b.left + b.width / 2), r.top + r.height / 2 - (b.top + b.height / 2)) < 60);
    });
    const end = () => {
      if (!drag) return; const moved = drag.moved; drag = null; bot.classList.remove('drag');
      if (!moved) { open(); return; }
      const hot = bin.classList.contains('hot'); bin.classList.remove('show', 'hot');
      if (hot) { show(false); return; }
      const r = bot.getBoundingClientRect(); st = load(); st.x = r.left; st.y = r.top; save(st);
    };
    bot.addEventListener('pointerup', end); bot.addEventListener('pointercancel', end);
    setTimeout(blink, 1800); rest();
  }
  window.afkBot = {
    show, shown: () => !load().hidden,
    busy: (on) => { if (bot) { bot.classList.toggle('busy', !!on); if (on) wakeUp(); } },
    idle: (n) => { if (!bot) return; if (n === 'sleep') { doze(); return; } if (ACTS[n]) { wakeUp(); lastAct = ''; if (n === 'whistle') fx('♪ ♫'); bot.classList.add('i-' + n); setTimeout(() => bot.classList.remove('i-' + n), ACTS[n] + 60); } },   // for the guide / tests
  };
  function start() {   // only when the assistant feature is on (its route answers)
    fetch('/api/assistant/proposals?state=none', { credentials: 'same-origin' }).then((r) => { if (r.ok) mount(); }).catch(() => {});
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
