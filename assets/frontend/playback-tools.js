// Progressive playback additions; appended to bridge.js in the same script.
(function installPlaybackTools(){
  'use strict';
  const base = {resolveUrl, ensurePreload, clearPreload, takePreMain, playMedia, clearScreen, showVideo, renderRetry};
  const metadata = new Map(), requests = new Map(), writes = new Map(), lookahead = new Set();
  const META_LIMIT = 6, META_TTL = 90000;
  let plan = 0, active = null;

  function scope(){
    const c = window.BRIDGE_ACCOUNT;
    return !window.__bridgeReadOnlySmoke && c && c.managed && c.id && c.managerToken ? c : null;
  }
  function current(s){
    return active === s && s.token === playToken && s.id === playId &&
      (!s.account || (scope() && scope().id === s.account));
  }
  function requestState(config, query, body, signal){
    const url = 'http://127.0.0.1:' + (config.managerPort || 9022) + '/playback/state';
    return fetch(url + (body ? '' : '?' + new URLSearchParams(query)), {
      method: body ? 'POST' : 'GET', signal,
      headers: {'X-Bridge-Token':config.managerToken, ...(body ? {'Content-Type':'application/json'} : {})},
      ...(body ? {body:JSON.stringify(body), keepalive:true} : {})
    }).then(async r => {
      const j = await r.json();
      if (!r.ok || !j.ok) throw Error('playback state unavailable');
      return j;
    });
  }
  function validPosition(p, d){
    return Number.isFinite(p) && Number.isFinite(d) && d > 0 && p >= 5 && p < d - Math.max(5, d * .02);
  }
  function save(s, force){
    const v = s && s.video;
    if (!v || !s.config || window.__bridgeReadOnlySmoke || !s.progressed) return;
    const position = v.currentTime, duration = v.duration;
    if (!Number.isFinite(position) || !Number.isFinite(duration) || duration <= 0 || position < 0 || position > duration) return;
    const now = Date.now();
    if (!force && now - s.savedAt < 10000) return;
    const signature = position + ':' + duration;
    if (signature === s.signature) return;
    const key = s.account + ':' + s.id;
    let queue = writes.get(key);
    if (!queue) {
      if (writes.size >= META_LIMIT) return; // offline/rapid navigation stays bounded
      queue = {config:s.config, key}; writes.set(key, queue);
    }
    s.savedAt = now; s.signature = signature;
    queue.pending = {account:s.account, id:s.id, position, duration};
    flush(queue);
  }
  // Serialize by account+ID across close/reopen, coalescing intermediate updates.
  function flush(queue){
    if (queue.writing || !queue.pending || window.__bridgeReadOnlySmoke) return;
    const body = queue.pending; queue.pending = null; queue.writing = true;
    const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 3000);
    requestState(queue.config, null, body, ctl.signal).catch(() => {}).finally(() => {
      clearTimeout(timer); queue.writing = false;
      if (queue.pending) flush(queue); else writes.delete(queue.key);
    });
  }
  function finish(){
    const old = active; active = null;
    if (!old) return;
    if (old.abort) old.abort.abort();
    if (old.timer) clearTimeout(old.timer);
    save(old, true);
    if (old.video && old.listeners) for (const [event, fn] of old.listeners) old.video.removeEventListener(event, fn);
  }
  function applyResume(s){
    const v = s.video;
    if (!current(s) || !v || s.applied || s.touched || !s.loaded || !s.resume) return;
    const p = s.resume.position, d = v.duration;
    if (!validPosition(p, s.resume.duration) || !validPosition(p, d) || v.currentTime > 3) return;
    s.applied = true;
    try { v.currentTime = p; } catch (_) { s.applied = false; }
  }
  function loadResume(s){
    if (!s.config) return;
    s.abort = new AbortController();
    s.timer = setTimeout(() => s.abort.abort(), 3000);
    requestState(s.config, {account:s.account, id:s.id}, null, s.abort.signal).then(j => {
      if (!current(s) || j.account !== s.account || j.id !== s.id) return;
      s.resume = j.state; applyResume(s);
    }).catch(() => {}).finally(() => { clearTimeout(s.timer); });
  }
  function bindVideo(s, v){
    if (!current(s) || !v || v.dataset.aid !== s.id || imgState) return;
    if (s.video === v) return;
    if (s.video && s.listeners) for (const [event, fn] of s.listeners) s.video.removeEventListener(event, fn);
    s.video = v; s.loaded = v.readyState >= 1;
    const listen = (event, fn) => { v.addEventListener(event, fn); return [event, fn]; };
    s.listeners = [
      listen('loadedmetadata', () => { if (current(s)) { s.loaded = true; applyResume(s); } }),
      listen('timeupdate', () => {
        if (!current(s)) return;
        // Do not overwrite an unread position just because autoplay started at 0.
        if (v.currentTime >= 5 || s.touched || v.ended) { s.progressed = true; s.touched = true; }
        save(s, false);
      }),
      listen('seeking', () => { if (current(s) && !s.applied) s.touched = true; }),
      listen('pause', () => { if (current(s)) { s.touched = true; save(s, true); } }),
      listen('ended', () => { if (current(s)) { s.progressed = true; save(s, true); } })
    ];
    applyResume(s);
  }
  // Invalidate before native clearScreen: old pause/metadata callbacks cannot save
  // or seek a newly reused fullscreen element. This also covers bound close handlers.
  clearScreen = function(){
    finish(); plan++;
    if (playId === null) { metadata.clear(); requests.clear(); }
    return base.clearScreen();
  };
  playMedia = function(id, data){
    finish();
    const result = base.playMedia(id, data);
    const config = scope();
    const s = {id, token:playToken, config:config && {...config}, account:config && config.id,
      savedAt:0, touched:false, applied:false, progressed:false, resume:null};
    active = s; loadResume(s);
    return result;
  };
  showVideo = function(j, id){
    const result = base.showVideo(j, id);
    if (active && active.id === id) bindVideo(active, document.querySelector('#play video.vp'));
    return result;
  };
  document.addEventListener('pointerdown', e => {
    if (active && e.target.closest && e.target.closest('#play .screen')) active.touched = true;
  }, true);
  window.addEventListener('pagehide', () => { finish(); plan++; metadata.clear(); });

  function prune(){
    const now = Date.now();
    for (const [id, item] of metadata) if (item.until <= now) metadata.delete(id);
    while (metadata.size > META_LIMIT) metadata.delete(metadata.keys().next().value);
  }
  resolveUrl = function(id, fresh){
    prune();
    if (fresh) {
      // Pending native preload callbacks must not install the superseded signature.
      preloadGeneration++; plan++;
      metadata.delete(id); requests.delete(id);
      for (const name of ['fwd', 'bwd']) {
        const p = name === 'fwd' ? preFwd : preBwd;
        if (p && p.id === id) { dropSlot(p); if (name === 'fwd') preFwd = null; else preBwd = null; }
      }
    } else {
      if (metadata.has(id)) return Promise.resolve(metadata.get(id).value);
      if (requests.has(id)) return requests.get(id);
    }
    const generation = plan, speculative = !fresh && playId !== id;
    const promise = base.resolveUrl(id, fresh).then(j => {
      if (speculative && requests.get(id) === promise && generation === plan && j && j.ok) {
        const deadline = Number(j.cache_expires_at) * 1000;
        const until = Math.min(Date.now() + META_TTL, Number.isFinite(deadline) ? deadline : Infinity);
        if (until > Date.now()) metadata.set(id, {value:j, until});
        prune();
      }
      return j;
    }).finally(() => { if (requests.get(id) === promise) requests.delete(id); });
    // Bound bookkeeping as well as metadata. Native requests retain their token
    // checks; abandoned lookahead responses cannot repopulate the cache.
    requests.set(id, promise);
    while (requests.size > META_LIMIT) requests.delete(requests.keys().next().value);
    return promise;
  };
  function expireSlots(){
    for (const name of ['fwd', 'bwd']) {
      const p = name === 'fwd' ? preFwd : preBwd;
      if (p && p.meta && Number(p.meta.cache_expires_at) * 1000 <= Date.now()) {
        dropSlot(p); if (name === 'fwd') preFwd = null; else preBwd = null;
      }
    }
  }
  takePreMain = function(id){ expireSlots(); return base.takePreMain(id); };
  clearPreload = function(keepSelf){
    plan++; metadata.clear(); requests.clear();
    return base.clearPreload(keepSelf);
  };
  ensurePreload = function(id){
    expireSlots();
    base.ensurePreload(id);
    if (playMode !== 'seq' || playId !== id) return;
    // Walk the actual filtered/author queue, then later batches. Never draw extra
    // random roam targets or mutate ST just to speculate about the next item.
    const targets = [], seen = new Set([id]);
    const add = rows => { for (const row of rows) {
      const aid = row.aweme_id;
      if (!seen.has(aid) && playable(row)) { seen.add(aid); targets.push(aid); if (targets.length === 3) break; }
    }};
    const list = playList(), index = list.findIndex(row => row.aweme_id === id);
    add(list.slice(index + 1));
    if (targets.length < 3 && !authorMode && !organizeQueue && !searching()) {
      for (let b = ST[tab].batch + 1; b < BATCHES[viewKey()].length && targets.length < 3; b++) add(batchItems(b));
    }
    // First target already has a native media slot. Resolve only the next two;
    // no extra video/audio/image elements or speculative full-media downloads.
    const token = playToken, generation = plan;
    (async () => {
      for (const want of targets.slice(1)) {
        if (token !== playToken || playId !== id || generation !== plan) return;
        // Bound outstanding speculative work across rapid plan changes as well
        // as within one plan. Do not clear this set until requests settle.
        if (lookahead.has(want) || lookahead.size >= 2) return;
        lookahead.add(want);
        try { await resolveUrl(want); } catch (_) {}
        finally { lookahead.delete(want); }
      }
    })();
  };
  renderRetry = function(id, canNext){
    base.renderRetry(id, canNext);
    const box = document.getElementById('plretry'), button = box && box.querySelector('button');
    if (!button) return;
    const token = playToken, next = box.querySelectorAll('button')[1];
    const valid = () => token === playToken && playId === id && playBox.classList.contains('on');
    if (next) {
      const advance = next.onclick;
      next.onclick = () => { if (valid()) advance(); };
    }
    button.onclick = () => {
      if (!valid()) return;
      metadata.delete(id); requests.delete(id);
      badIds.delete(id); markSoftBad(id); skipRun = 0;
      // Native fullscreen retains its video node; force showVideo to assign the
      // newly resolved source even when retrying the very same item.
      const live = document.querySelector('#play video.vp');
      if (live && live.dataset.aid === id) live.dataset.aid = '';
      openPlay(id); // native service recovery, mirror retry and continue remain authoritative
      setStatus('正在重新取直链…');
    };
  };
})();
