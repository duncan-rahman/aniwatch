// Injected by Anime Watcher into its own watch window (not into your browser).
// Adds a slim auto-hiding toolbar and keyboard shortcuts on top of the site's player.
(function () {
  if (window.__animeWatcherOverlay) return;
  window.__animeWatcherOverlay = true;

  const ICON = {
    back: '<path d="M15 18l-6-6 6-6"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    pin: '<path d="M12 17v5M9 3h6l-1 6 4 4H6l4-4z"/>',
    ext: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    full: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    exitfull: '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
    hq: '<path d="M3 5h18v14H3z"/><path d="M7 9v6M7 12h4M11 9v6M15 9h2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2h-2z"/>',
  };
  const svg = (k) => `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">${ICON[k]}</svg>`;

  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;left:0;right:0;top:0;z-index:2147483647;pointer-events:none';
  const root = host.attachShadow({ mode: 'closed' });
  root.innerHTML = `
  <style>
    :host{all:initial}
    .bar{pointer-events:auto;display:flex;align-items:center;gap:4px;height:46px;padding:0 8px;
      background:#fbf7f1f2;color:#2f2924;border-bottom:1px solid #e2d8ca;font:13px/1 "Segoe UI",system-ui,sans-serif;
      box-shadow:0 4px 14px #00000026;transform:translateY(0);transition:transform .25s ease}
    .bar.hide{transform:translateY(-110%)}
    button{all:unset;cursor:pointer;display:flex;align-items:center;gap:6px;min-height:34px;padding:0 10px;border-radius:5px;color:#2f2924}
    button:hover{background:#ece3d6}
    [hidden]{display:none!important}
    button:focus-visible{outline:2px solid #b04a2e}
    .ep{background:#ece3d6;border:1px solid #cbbfae}
    .title{flex:1;font-weight:700;padding:0 10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    .title span{font-weight:400;color:#6f6458}
    .sep{width:1px;height:22px;background:#e2d8ca}
    .shield{font-size:12px;font-weight:700;border:1px solid #9fb58f;background:#e3ecdc;color:#33602f}
    .shield.off{border-color:#cbbfae;background:#ece3d6;color:#6f6458}
    .on{background:#b04a2e;color:#fff}
    .pop{position:absolute;top:50px;right:110px;width:290px;background:#fbf7f1;border:1px solid #cbbfae;border-radius:8px;
      box-shadow:0 14px 34px #00000040;padding:14px;display:none;pointer-events:auto;color:#2f2924;font:13px/1.5 "Segoe UI",system-ui,sans-serif}
    .pop.open{display:block}
    .pop b{float:right}
    .pop label{display:flex;gap:8px;align-items:center;margin-top:10px;cursor:pointer}
    .qpop{position:absolute;top:50px;right:110px;width:300px;background:#fbf7f1;border:1px solid #cbbfae;border-radius:8px;
      box-shadow:0 14px 34px #00000040;padding:8px;display:none;pointer-events:auto;color:#2f2924;font:13px/1.4 "Segoe UI",system-ui,sans-serif}
    .qpop.open{display:block}
    .qpop button{width:100%;box-sizing:border-box;flex-direction:column;align-items:flex-start;gap:2px;padding:8px 10px;min-height:0}
    .qpop small{color:#6f6458;font-size:12px}
    .toast{position:fixed;left:50%;bottom:90px;transform:translateX(-50%);background:#2f2924ee;color:#fff;padding:10px 16px;
      border-radius:6px;font:14px "Segoe UI",system-ui,sans-serif;opacity:0;transition:opacity .2s;pointer-events:none}
    .toast.show{opacity:1}
  </style>
  <div class="bar" part="bar">
    <button data-a="gallery">${svg('back')}Gallery</button>
    <span class="sep"></span>
    <div class="title" id="t"></div>
    <button class="ep" data-a="prev" id="prev">◀</button>
    <button class="ep" data-a="next" id="next">▶</button>
    <button data-a="quality" id="q" aria-expanded="false" hidden>${svg('hq')}Quality</button>
    <button class="shield" data-a="shield" id="sh" aria-expanded="false">${svg('shield')}<span id="shn">0 blocked</span></button>
    <button data-a="pin" id="pin" aria-label="Keep window on top">${svg('pin')}</button>
    <button data-a="browser" aria-label="Open in browser">${svg('ext')}</button>
    <button data-a="full" id="full" aria-label="Fullscreen (F)">${svg('full')}</button>
  </div>
  <div class="pop" id="pop">
    <div style="font-weight:800;margin-bottom:6px">Ad blocking</div>
    <div>Ad &amp; tracker requests <b id="br">0</b></div>
    <div>Pop-ups / pop-unders <b id="bp">0</b></div>
    <div>Redirects to other sites <b id="bd">0</b></div>
    <label><input type="checkbox" id="ab"> Block ads on watch pages</label>
    <div style="font-size:12px;color:#6f6458;margin-top:6px">If a video won't load, turn this off (the page reloads).</div>
  </div>
  <div class="qpop" id="qpop" role="menu" aria-label="Netflix video quality">
    <button data-a="q-stats" role="menuitem"><b>Show stream stats</b><small>The resolution and bitrate you're getting (Ctrl+Alt+Shift+D)</small></button>
    <button data-a="q-settings" role="menuitem"><b>Playback settings…</b><small>Your profile's data usage per screen: Auto, Low, Medium or High (applies on all your devices)</small></button>
  </div>
  <div class="toast" id="toast"></div>`;
  (document.body || document.documentElement).appendChild(host);

  const $ = (id) => root.getElementById(id);
  const bar = root.querySelector('.bar');
  let api = null, st = null, hideTimer = null;

  function toast(msg) {
    const t = $('toast'); t.textContent = msg; t.classList.add('show');
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 2800);
  }
  function showBar() {
    bar.classList.remove('hide'); clearTimeout(hideTimer);
    hideTimer = setTimeout(() => { if (!$('pop').classList.contains('open') && !$('qpop').classList.contains('open')) bar.classList.add('hide'); }, 2600);
  }
  document.addEventListener('mousemove', (e) => { if (e.clientY < 90) showBar(); }, true);

  function render() {
    if (!st) return;
    $('t').innerHTML = '';
    $('t').append(document.createTextNode(st.title + ' '));
    const sp = document.createElement('span');
    sp.textContent = st.ep != null ? '· Episode ' + st.ep : '';
    $('t').append(sp);
    $('prev').textContent = st.ep != null ? '◀ Ep ' + (st.ep - 1) : '◀';
    $('next').textContent = st.ep != null ? 'Ep ' + (st.ep + 1) + ' ▶' : '▶';
    const b = st.blocked, total = b.requests + b.popups + b.redirects;
    $('shn').textContent = st.adblock ? total + ' blocked' : 'Ads allowed';
    $('sh').classList.toggle('off', !st.adblock);
    $('br').textContent = b.requests; $('bp').textContent = b.popups; $('bd').textContent = b.redirects;
    $('ab').checked = !!st.adblock;
    $('pin').classList.toggle('on', !!st.pinned);
    $('full').innerHTML = svg(st.fullscreen ? 'exitfull' : 'full');
    // official services: their own player has next/prev, and ad blocking is off for them
    const svc = !!st.service;
    $('prev').hidden = $('next').hidden = $('sh').hidden = svc;
    $('q').hidden = !(st.service === 'Netflix' && /(^|\.)netflix\.com$/.test(location.hostname));
  }
  async function refresh() { if (api) { try { st = await api.state(); render(); } catch (e) {} } }

  // ---- video helpers (top document + same-origin iframes) ----
  function docs() {
    const out = [document];
    for (const f of document.querySelectorAll('iframe')) { try { if (f.contentDocument) out.push(f.contentDocument); } catch (e) {} }
    return out;
  }
  function findVideo() {
    for (const d of docs()) { const v = d.querySelector('video'); if (v) return v; }
    return null;
  }
  async function toggleFull() {
    const v = findVideo();
    const fsEl = document.fullscreenElement;
    if (fsEl) { try { await document.exitFullscreen(); } catch (e) {} }
    else if (v) {
      try { await v.requestFullscreen(); }
      catch (e) {
        const f = [...document.querySelectorAll('iframe')].find((fr) => { try { return fr.contentDocument && fr.contentDocument.contains(v); } catch (x) { return false; } });
        try { await (f || document.documentElement).requestFullscreen(); } catch (x) {}
      }
    } else {
      // player lives in a cross-origin iframe we can't look into: fullscreen the biggest iframe
      const area = (fr) => { const r = fr.getBoundingClientRect(); return r.width * r.height; };
      const f = [...document.querySelectorAll('iframe')].filter((fr) => area(fr) > 40000).sort((a, b) => area(b) - area(a))[0];
      if (f) { try { await f.requestFullscreen(); } catch (x) {} }
    }
    if (api) { st.fullscreen = await api.set_fullscreen(!fsEl); render(); }
  }
  document.addEventListener('fullscreenchange', async () => {
    if (api && !document.fullscreenElement && st && st.fullscreen) { st.fullscreen = await api.set_fullscreen(false); render(); }
  });

  async function act(a) {
    if (!api) return;
    if (a === 'gallery') api.gallery();
    else if (a === 'prev' || a === 'next') {
      const r = await api.step(a === 'next' ? 1 : -1);
      if (!r.ok) toast(r.msg);
    } else if (a === 'shield') {
      const p = $('pop'); p.classList.toggle('open'); $('sh').setAttribute('aria-expanded', p.classList.contains('open'));
    } else if (a === 'pin') { st.pinned = await api.toggle_pin(); render(); toast(st.pinned ? 'Window kept on top' : 'Window no longer on top'); }
    else if (a === 'browser') api.open_in_browser();
    else if (a === 'quality') { const p = $('qpop'); p.classList.toggle('open'); $('q').setAttribute('aria-expanded', p.classList.contains('open')); }
    else if (a === 'q-stats') {
      $('qpop').classList.remove('open'); $('q').setAttribute('aria-expanded', 'false');
      if (!findVideo()) { toast('Start playing an episode first'); return; }
      // give the page focus so the key press reaches Netflix's player, then press the keys for real
      try { window.focus(); (document.activeElement && document.activeElement.blur) && document.activeElement.blur(); } catch (e) {}
      if (!(await api.player_keys('D'))) toast('Not available here');
      else toast('Press Ctrl+Alt+Shift+D again to hide the stats');
    } else if (a === 'q-settings') {
      $('qpop').classList.remove('open');
      // straight to this profile's playback page when Netflix tells us which profile is watching
      let guid = '';
      try { guid = String(window.netflix.reactContext.models.userInfo.data.guid || ''); } catch (e) {}
      if (/^[A-Z0-9]{10,40}$/.test(guid)) api.go('https://www.netflix.com/settings/playback/' + guid);
      else { api.go('https://www.netflix.com/account/profiles'); toast('Pick your profile, then Playback settings'); }
    }
    else if (a === 'full') toggleFull();
  }
  root.addEventListener('click', (e) => { const b = e.target.closest('button[data-a]'); if (b) act(b.dataset.a); });
  $('ab').addEventListener('change', (e) => { if (api) api.set_adblock(e.target.checked); });

  // ---- keyboard shortcuts ----
  function onKey(e) {
    const t = e.target, tag = (t && t.tagName) || '';
    if (e.ctrlKey || e.altKey || e.metaKey || /INPUT|TEXTAREA|SELECT/.test(tag) || (t && t.isContentEditable)) return;
    if (st && st.service) return;  // official services have their own shortcuts
    const v = findVideo(), k = e.key;
    let handled = true;
    if (k === 'f' || k === 'F') toggleFull();
    else if ((k === ' ' || k === 'k') && v) { v.paused ? v.play() : v.pause(); }
    else if (k === 'ArrowRight' && v) v.currentTime = Math.min(v.duration || 1e9, v.currentTime + 10);
    else if (k === 'ArrowLeft' && v) v.currentTime = Math.max(0, v.currentTime - 10);
    else if (k === 'n' || k === 'N') act('next');
    else if (k === 'p' || k === 'P') act('prev');
    else handled = false;
    if (handled) { e.preventDefault(); e.stopImmediatePropagation(); showBar(); }
  }
  const hooked = new WeakSet();
  function hookKeys() {
    for (const d of docs()) {
      const w = d.defaultView;
      if (w && !hooked.has(w)) { hooked.add(w); w.addEventListener('keydown', onKey, true); }
    }
  }
  hookKeys(); setInterval(hookKeys, 2000);

  function start() {
    api = window.pywebview && window.pywebview.api;
    if (!api) return;
    refresh(); setInterval(refresh, 2000); showBar();
  }
  if (window.pywebview && window.pywebview.api && window.pywebview.api.state) start();
  else window.addEventListener('pywebviewready', start);
})();
