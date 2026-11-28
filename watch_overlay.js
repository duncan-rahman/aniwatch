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
    .du{border:0;margin:0 0 6px;padding:6px 10px 8px;border-bottom:1px solid #e2d8ca}
    .du legend{font-weight:700;padding:0;margin-bottom:4px}
    .du label{display:flex;align-items:flex-start;gap:8px;padding:5px 0;cursor:pointer}
    .du input{margin:2px 0 0;accent-color:#b04a2e}
    .du label span{display:flex;flex-direction:column}
    .du .st{font-size:12px;color:#6f6458;margin-top:4px;min-height:16px}
    .du .st.err{color:#9a3a24}
    .du[aria-busy=true] label{opacity:.55;pointer-events:none}
    .qpop .lnk{font-size:12px;color:#6f6458;padding:6px 10px;flex-direction:row}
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
  <div class="qpop" id="qpop" aria-label="Netflix video quality">
    <fieldset class="du" id="du" aria-busy="true">
      <legend>Data usage per screen</legend>
      <label><input type="radio" name="du" value="Auto"><span>Auto<small>Netflix picks, based on your connection</small></span></label>
      <label><input type="radio" name="du" value="Low"><span>Low<small>Basic quality, up to 0.3 GB per hour</small></span></label>
      <label><input type="radio" name="du" value="Medium"><span>Medium<small>Standard quality, up to 0.7 GB per hour</small></span></label>
      <label><input type="radio" name="du" value="High"><span>High<small>Best quality, up to 3 GB per hour (HD)</small></span></label>
      <div class="st" id="dust" role="status"></div>
    </fieldset>
    <button data-a="q-stats"><b>Show stream stats</b><small>The resolution and bitrate you're getting (Ctrl+Alt+Shift+D)</small></button>
    <button data-a="q-settings" class="lnk">Open Netflix's playback settings page ↗</button>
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
  // ---- Netflix "data usage per screen" ----
  // Read and changed by the app on Netflix's own playback settings page, in a hidden window of the same browser
  // (Netflix won't show its pages inside a frame). The setting belongs to the profile, so it applies on all its
  // devices, and Netflix uses it for the next video it starts.
  const DU = ['Auto', 'Low', 'Medium', 'High'];
  let duBusy = false;
  function profileGuid() {
    try { const g = String(window.netflix.reactContext.models.userInfo.data.guid || ''); return /^[A-Z0-9]{10,40}$/.test(g) ? g : ''; }
    catch (e) { return ''; }
  }
  function duShow(cur, msg, err) {
    for (const r of root.querySelectorAll('#du input')) r.checked = r.value === cur;
    $('dust').textContent = msg || ''; $('dust').classList.toggle('err', !!err);
  }
  async function readDataUsage() {
    if (duBusy) return;
    duBusy = true; $('du').setAttribute('aria-busy', 'true'); duShow(null, 'Reading your Netflix setting…');
    try {
      const r = await api.netflix_data_usage(profileGuid(), null);
      if (r.error) duShow(null, r.error, true);
      else duShow(r.value, r.value ? '' : 'No option is selected on Netflix');
    } catch (e) { duShow(null, "Couldn't reach Netflix's settings", true); }
    finally { duBusy = false; $('du').setAttribute('aria-busy', 'false'); }
  }
  async function setDataUsage(want) {
    if (duBusy) return;
    duBusy = true; $('du').setAttribute('aria-busy', 'true'); $('dust').textContent = 'Saving…'; $('dust').classList.remove('err');
    try {
      const r = await api.netflix_data_usage(profileGuid(), want);
      if (r.error) duShow(null, r.error, true);
      else if (r.ok || r.value === want) {
        // Netflix only applies it when a video starts, so this one is restarted, in this window: Netflix refuses a
        // second player in the same browser, so it can't be loaded in the background. A black panel goes over the
        // video first and stays until the new stream plays (the app's page-start script keeps it up across the
        // reload), so Netflix's logo and blank screen are never seen. ?t= is Netflix's own start time.
        const m = /^\/(?:[a-z]{2}(?:-[a-z]{2})?\/)?watch\/(\d+)/i.exec(location.pathname), v = findVideo();
        if (m && v && isFinite(v.currentTime)) {
          const at = Math.max(0, Math.floor(v.currentTime) - 1), ts = `${Math.floor(at / 60)}:${String(at % 60).padStart(2, '0')}`;
          const msg = `Switching to ${r.value} quality · ${ts}`;
          const c = document.createElement('div');
          c.setAttribute('role', 'status'); c.textContent = msg;
          c.style.cssText = 'position:fixed;inset:0;z-index:2147483647;background:#000;color:#cfc8bf;display:flex;align-items:center;'
            + 'justify-content:center;font:15px "Segoe UI",system-ui,sans-serif;letter-spacing:.01em;opacity:0;transition:opacity .25s ease';
          // in fullscreen only the fullscreen element is drawn, so the panel goes inside it
          (document.fullscreenElement || document.documentElement).appendChild(c);
          requestAnimationFrame(() => { c.style.opacity = '1'; });
          $('qpop').classList.remove('open'); $('q').setAttribute('aria-expanded', 'false');
          try { sessionStorage.setItem('aw_restart', JSON.stringify({ t: at, at: Date.now(), msg })); } catch (e) {}
          setTimeout(() => { try { v.pause(); } catch (e) {} location.href = `/watch/${m[1]}?t=${at}`; }, 300);
        } else duShow(r.value, 'Saved to your profile. Netflix uses it from the next video you start.');
      }
      else duShow(r.value, "Netflix didn't keep the change. Use its playback settings page instead.", true);
    } catch (e) { $('dust').textContent = "Couldn't reach Netflix's settings"; $('dust').classList.add('err'); }
    finally { duBusy = false; $('du').setAttribute('aria-busy', 'false'); }
  }
  root.getElementById('du').addEventListener('change', (e) => { if (e.target.name === 'du') setDataUsage(e.target.value); });

  // Netflix: tell the app whether its page shows a signed-in member, so Settings can say so
  let lastAcct = null;
  function checkAccount() {
    if (!st || st.service !== 'Netflix' || !/(^|\.)netflix\.com$/.test(location.hostname)) return;
    let signed = null;
    try {
      const d = window.netflix && window.netflix.reactContext && window.netflix.reactContext.models.userInfo.data;
      if (d) signed = !!(d.guid && d.membershipStatus !== 'ANONYMOUS');
    } catch (e) {}
    if (signed === null && /\/login(\/|$)/.test(location.pathname)) signed = false;
    if (signed !== null && signed !== lastAcct) { lastAcct = signed; api.report_account(signed); }
  }
  async function refresh() { if (api) { try { st = await api.state(); render(); checkAccount(); } catch (e) {} } }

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
    else if (a === 'quality') { const p = $('qpop'); p.classList.toggle('open'); $('q').setAttribute('aria-expanded', p.classList.contains('open'));
      if (p.classList.contains('open')) readDataUsage(); }
    else if (a === 'q-stats') {
      $('qpop').classList.remove('open'); $('q').setAttribute('aria-expanded', 'false');
      if (!findVideo()) { toast('Start playing an episode first'); return; }
      // give the page focus so the key press reaches Netflix's player, then press the keys for real
      try { window.focus(); (document.activeElement && document.activeElement.blur) && document.activeElement.blur(); } catch (e) {}
      if (!(await api.player_keys('D'))) toast('Not available here');
      else toast('Choose Show stream stats again (or press Ctrl+Alt+Shift+D) to hide them');
    } else if (a === 'q-settings') {
      $('qpop').classList.remove('open');
      // straight to this profile's playback page when Netflix tells us which profile is watching
      const guid = profileGuid();
      if (guid) api.go('https://www.netflix.com/settings/playback/' + guid);
      else { api.go('https://www.netflix.com/account/profiles'); toast('Pick your profile, then Playback settings'); }
    }
    else if (a === 'full') toggleFull();
  }
  // Some sites (Netflix's home page) swallow every click at the window before it reaches us, so the toolbar
  // acts on pointer-up and on Enter/Space instead; a click that does arrive afterwards is ignored.
  let lastAct = 0;
  function activate(e) {
    const b = e.target.closest('button[data-a]');
    if (b) { lastAct = Date.now(); act(b.dataset.a); return; }
    const lab = e.target.closest('#du label');
    if (lab) {
      const r = lab.querySelector('input');
      if (r && !r.checked) { lastAct = Date.now(); r.checked = true; setDataUsage(r.value); }
    }
  }
  root.addEventListener('pointerup', (e) => { if (e.button === 0) activate(e); });
  root.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.closest('button[data-a]')) { e.preventDefault(); activate(e); }
  });
  root.addEventListener('click', (e) => {
    if (Date.now() - lastAct < 700) return;
    const b = e.target.closest('button[data-a]'); if (b) act(b.dataset.a);
  });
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
