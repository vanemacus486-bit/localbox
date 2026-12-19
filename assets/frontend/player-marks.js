(function installPlayerMarks(){
  'use strict';
  const panel = document.querySelector('#playerMore');
  const body = panel?.querySelector('.pbody');
  if (!body) return;

  const style = document.createElement('style');
  style.textContent = `
    #playerMarks[hidden] { display:none }
    #playerMarks .mark-group + .mark-group { margin-top:14px }
    #playerMarks .mark-row { display:flex; flex-wrap:wrap; align-items:center; gap:6px }
    #playerMarks button, #playerMarks input { min-height:30px; border:1px solid var(--line);
      border-radius:var(--r-2); padding:3px 8px; color:var(--ink); font:inherit }
    #playerMarks button { cursor:pointer }
    #playerMarks button:hover:not(:disabled) { background:var(--mark-bg) }
    #playerMarks button:disabled { opacity:.42; cursor:default }
    #playerMarks :focus-visible { outline:1px solid var(--mark); outline-offset:1px }
    #playerMarks input { flex:1 1 110px; min-width:0; background:transparent }
    #playerMarks output { display:block; margin:0 0 6px; color:var(--dim); font-variant-numeric:tabular-nums }
    #playerMarks ul { display:grid; gap:5px; max-height:148px; overflow:auto; margin:8px 0 0; padding:2px }
    #playerMarks ul:empty { display:none }
    #playerMarks li { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:6px }
    #playerMarks .mark-jump { display:flex; align-items:baseline; gap:8px; text-align:left; min-width:0 }
    #playerMarks .mark-time { flex:none; font-variant-numeric:tabular-nums }
    #playerMarks .mark-note { overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
  `;
  document.head.append(style);

  const root = document.createElement('section');
  root.id = 'playerMarks';
  root.className = 'psec';
  root.hidden = true;
  root.innerHTML = `
    <div class="mark-group" role="group" aria-labelledby="playerLoopLabel">
      <div class="plab" id="playerLoopLabel">AB 循环</div>
      <output aria-live="polite"></output>
      <div class="mark-row">
        <button type="button" data-mark="a">设 A 点</button>
        <button type="button" data-mark="b" disabled>设 B 点</button>
        <button type="button" data-mark="clear" disabled>清除区间</button>
      </div>
    </div>
    <div class="mark-group" role="group" aria-labelledby="playerBookmarkLabel">
      <div class="plab" id="playerBookmarkLabel">时间书签</div>
      <form class="mark-row">
        <input type="text" maxlength="240" placeholder="备注（可选）" aria-label="书签备注">
        <button type="submit">添加书签</button>
      </form>
      <ul aria-label="本条视频的书签"></ul>
    </div>`;
  body.prepend(root);

  const status = root.querySelector('output');
  const aButton = root.querySelector('[data-mark=a]');
  const bButton = root.querySelector('[data-mark=b]');
  const clearButton = root.querySelector('[data-mark=clear]');
  const form = root.querySelector('form');
  const note = form.querySelector('input');
  const list = root.querySelector('ul');
  const storageKey = 'bridge.bookmarks';
  const minInterval = .1;
  let session = null;
  let rendered = '';

  function scope(){
    if (personalAccount) return personalOwner() ? personalAccount.id : null;
    return window.BRIDGE_ACCOUNT?.managed ? null : acctPref() + storageKey;
  }
  function videoNow(){
    if (!playId || playBox.dataset.media !== 'video' || !playBox.classList.contains('on')) return null;
    const video = screenBox().querySelector('video.vp');
    return video?.dataset.aid === String(playId) ? video : null;
  }
  function current(s){
    return !!s && session === s && s.token === playToken && s.owner === scope() && s.video === videoNow();
  }
  function usable(s){
    if (!current(s)) return false;
    const v = s.video;
    return !v.error && v.readyState >= 1 && v.videoWidth > 0 && Number.isFinite(v.duration) && v.duration > 0;
  }
  function stopFrame(s){
    cancelAnimationFrame(s.frame);
    s.frame = 0;
  }
  function reset(){
    if (session){
      session.events.abort();
      stopFrame(session);
      session = null;
    }
    if (root.contains(document.activeElement)) focusPlayer();
    root.hidden = true;
    note.value = '';
    list.replaceChildren();
    rendered = '';
  }

  function tick(s){
    if (!usable(s) || s.b === null || s.b > s.video.duration || s.restarting) return;
    const v = s.video;
    if (v.paused || v.seeking) return;
    if (v.currentTime >= s.b) v.currentTime = s.a;
    if (!s.frame) s.frame = requestAnimationFrame(() => {
      s.frame = 0;
      tick(s);
    });
  }
  function sync(){
    if (current(session)) return session;
    reset();
    const video = videoNow(), owner = scope();
    if (!video || owner === null) return null;
    const s = session = {owner, video, token:playToken, id:String(playId), a:null, b:null, frame:0,
      events:new AbortController()};
    const options = {signal:s.events.signal};
    for (const event of ['loadedmetadata', 'loadeddata', 'durationchange', 'emptied', 'error']) {
      video.addEventListener(event, () => { if (current(s)) paint(s); }, options);
    }
    for (const event of ['playing', 'seeked', 'timeupdate']) {
      video.addEventListener(event, () => tick(s), options);
    }
    video.addEventListener('pause', () => stopFrame(s), options);
    // play() can seek to zero at EOF. Let that seek finish before going back to A.
    video.addEventListener('ended', event => {
      if (!usable(s) || s.b === null || s.b > video.duration || !video.ended) return;
      event.stopImmediatePropagation();
      if (s.restarting) return;
      const restart = video.play();
      s.restarting = restart;
      restart.then(() => {
        if (!usable(s) || s.restarting !== restart || video.paused || video.seeking) return;
        video.currentTime = s.a;
      }).catch(() => {}).finally(() => {
        if (s.restarting === restart) s.restarting = null;
      });
    }, {...options, capture:true});
    return s;
  }

  function localData(key){
    try {
      // The account bootstrap can wrap Storage methods. Use the physical key once.
      const value = JSON.parse(localStorage[key] || '{}');
      return personalObject(value) ? value : {};
    } catch (_) { return {}; }
  }
  function marks(data, id){
    const rows = data && Object.hasOwn(data, id) ? data[id] : null;
    return Array.isArray(rows) ? rows.filter(row => row && typeof row.id === 'string' &&
      Number.isFinite(row.time) && row.time >= 0 && typeof row.note === 'string') : [];
  }
  function edit(s, update){
    if (!usable(s) || !personalEditAllowed()) return false;
    const change = data => {
      const rows = update(marks(data, s.id));
      const next = {...data, [s.id]:rows};
      if (!rows.length) delete next[s.id];
      return next;
    };
    if (personalAccount) changePersonalField('bookmarks', change);
    else {
      try { localStorage[s.owner] = JSON.stringify(change(localData(s.owner))); }
      catch (_) { toast('书签未保存'); return false; }
    }
    return true;
  }

  function format(seconds){
    const tenths = Math.floor(seconds * 10 + 1e-7);
    return Math.floor(tenths / 600) + ':' + String(Math.floor(tenths / 10) % 60).padStart(2, '0') + '.' + (tenths % 10);
  }
  function clearRange(s){
    s.a = s.b = null;
    s.restarting = null;
    stopFrame(s);
  }
  function button(label){
    const el = document.createElement('button');
    el.type = 'button';
    el.textContent = label;
    return el;
  }
  function paint(s){
    const show = usable(s);
    if (!show && root.contains(document.activeElement)) focusPlayer();
    root.hidden = !show;
    if (!show) return;
    const v = s.video;
    if (s.a > v.duration || s.b > v.duration) clearRange(s);
    const label = s.a === null ? '未设置区间' : s.b === null ? 'A ' + format(s.a) :
      format(s.a) + ' – ' + format(s.b) + ' 循环中';
    if (status.textContent !== label) status.textContent = label;
    const focused = document.activeElement;
    bButton.disabled = clearButton.disabled = s.a === null;
    if (focused.disabled && (focused === bButton || focused === clearButton)) aButton.focus({preventScroll:true});

    const data = personalAccount ? (personalReady ? personalData.bookmarks : null) : localData(s.owner);
    const rows = marks(data, s.id).sort((a, b) => a.time - b.time);
    const signature = JSON.stringify([v.duration, rows]);
    if (signature === rendered) return;
    rendered = signature;
    if (list.contains(focused)) note.focus({preventScroll:true});
    const fragment = document.createDocumentFragment();
    for (const mark of rows){
      const row = document.createElement('li');
      const jump = button('');
      jump.className = 'mark-jump';
      jump.disabled = mark.time > v.duration;
      const time = document.createElement('span'), text = document.createElement('span');
      time.className = 'mark-time';
      time.textContent = format(mark.time);
      text.className = 'mark-note';
      text.textContent = text.title = mark.note;
      jump.append(time, text);
      jump.onclick = () => {
        if (!usable(s) || mark.time > v.duration) return;
        if (s.b !== null && (mark.time < s.a || mark.time >= s.b)) clearRange(s);
        v.currentTime = mark.time;
        paint(s);
      };
      const del = button('删除');
      del.setAttribute('aria-label', '删除书签 ' + time.textContent + (mark.note ? ' ' + mark.note : ''));
      del.onclick = () => {
        if (edit(s, rows => rows.filter(row => row.id !== mark.id))) paint(s);
      };
      row.append(jump, del);
      fragment.append(row);
    }
    list.replaceChildren(fragment);
  }

  function markA(s = sync()){
    if (!usable(s)) return false;
    clearRange(s);
    s.a = s.video.currentTime;
    paint(s);
    return true;
  }
  function markB(s = sync()){
    if (!usable(s) || s.a === null) return false;
    const at = s.video.currentTime;
    if (at - s.a < minInterval) { toast('B 点须至少比 A 点晚 0.1 秒'); return false; }
    s.b = at;
    s.restarting = null;
    s.video.currentTime = s.a;
    paint(s);
    return true;
  }
  function clear(s = sync()){
    if (!usable(s)) return false;
    clearRange(s);
    paint(s);
    return true;
  }
  function add(value = '', s = sync()){
    if (!usable(s)) return false;
    const clean = Array.from(String(value).replace(/[\u0000\uD800-\uDFFF]/gu, '').trim()).slice(0, 240).join('');
    const id = Array.from(crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join('');
    const mark = {id, time:s.video.currentTime, note:clean};
    if (!edit(s, rows => [...rows.filter(row => row.id !== id), mark])) return false;
    paint(s);
    return true;
  }

  aButton.onclick = () => markA(session);
  bButton.onclick = () => markB(session);
  clearButton.onclick = () => clear(session);
  form.onsubmit = event => {
    event.preventDefault();
    if (add(note.value, session)) note.value = '';
  };
  const refresh = () => {
    if (session || !panel.hidden) paint(sync());
  };
  const mediaObserver = new MutationObserver(refresh);
  mediaObserver.observe(screenBox(), {childList:true});
  mediaObserver.observe(playBox, {attributes:true, attributeFilter:['data-media']});
  mediaObserver.observe(panel, {attributes:true, attributeFilter:['hidden']});
  document.addEventListener('bridge:playchange', refresh);
  document.addEventListener('bridge:playclose', reset);
  document.addEventListener('bridge:personal-loaded', refresh);
  window.addEventListener('storage', event => {
    if (!personalAccount && (event.key === scope() || event.key === null)) refresh();
  });
  window.playerMarks = {markA:() => markA(), markB:() => markB(), clear:() => clear(), add:value => add(value)};
})();
