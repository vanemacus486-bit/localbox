(() => {
  'use strict';
  // Native dialog arrows bypass the host's grid/player navigation handler.
  const grid = document.getElementById('grid');
  if (!grid || document.getElementById('libraryAuthor')) return;

  const style = document.createElement('style');
  style.textContent = `
    #grid .meta.auth button[data-action="author"] {
      color:var(--dim);text-decoration:underline;text-decoration-color:var(--line-3);
      text-underline-offset:3px;justify-self:start;flex:0 1 auto;min-height:24px;cursor:pointer;
    }
    #grid .meta.auth button[data-action="author"]:hover {color:var(--mark)}
    #libraryAuthor {
      position:fixed;inset:0;box-sizing:border-box;margin:0;width:100%;height:100%;
      max-width:none;max-height:none;border:0;padding:0;overflow:auto;overscroll-behavior:contain;
      color:var(--ink);background:var(--bg);font:inherit;text-align:start;
    }
    #libraryAuthor main {max-width:1040px;margin:auto;padding:20px clamp(16px,4vw,40px) 48px}
    #libraryAuthor header {position:sticky;top:0;z-index:1;background:var(--bg);
      display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--line-3)}
    #libraryAuthor h1 {margin:0;flex:1;min-width:0;overflow-wrap:anywhere;font-size:clamp(18px,3vw,26px)}
    #libraryAuthor .la-filters {display:flex;align-items:center;flex-wrap:wrap;gap:10px 16px;margin:18px 0}
    #libraryAuthor select,#libraryAuthor .ghost {color:inherit;background:var(--s-2);border:1px solid var(--line-3);
      border-radius:8px;font:inherit;padding:7px 10px}
    #libraryAuthor button:disabled {opacity:.55;cursor:default}
    #libraryAuthor button:focus-visible,#libraryAuthor select:focus-visible,
    #grid .meta.auth button[data-action="author"]:focus-visible {outline:2px solid var(--mark);outline-offset:2px}
    #libraryAuthor .la-summary,#libraryAuthor .la-meta {color:var(--dim);font-size:13px}
    #libraryAuthor :is(.la-summary,.la-empty) {margin:0}
    #libraryAuthor .la-rows {list-style:none;margin:0;padding:0}
    #libraryAuthor li {border-bottom:1px solid var(--line-3)}
    #libraryAuthor .la-work {display:grid;grid-template-columns:72px minmax(0,1fr);align-items:center;
      width:100%;padding:10px 6px;gap:12px;color:inherit;background:transparent;border:0;
      border-radius:6px;text-align:start;font:inherit;cursor:pointer}
    #libraryAuthor .la-work:hover {background:var(--hover)}
    #libraryAuthor .la-thumb {width:72px;height:54px;border-radius:5px;background:var(--s-4);overflow:hidden}
    #libraryAuthor img {display:block;width:100%;height:100%;object-fit:cover}
    #libraryAuthor .la-title {display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    #libraryAuthor .la-meta {display:block;margin-top:4px}
  `;
  document.head.append(style);

  const dialog = document.createElement('dialog');
  dialog.id = 'libraryAuthor';
  dialog.setAttribute('aria-labelledby', 'libraryAuthorName');
  dialog.innerHTML = `
    <main>
      <header>
        <button type="button" class="ghost la-back" autofocus>← 返回</button>
        <h1 id="libraryAuthorName"></h1>
        <button type="button" class="ghost la-follow">关注</button>
      </header>
      <div class="la-filters">
        <label>来源 <select class="la-source"><option value="all">全部</option>
          <option value="fav">收藏</option><option value="like">喜欢</option></select></label>
        <label>排序 <select class="la-sort"><option value="new">最新发布</option>
          <option value="old">最早发布</option><option value="likes">点赞最多</option></select></label>
        <p class="la-summary" role="status"></p>
      </div>
      <ul class="la-rows" aria-label="本地作品"></ul>
      <p class="la-empty" hidden></p>
    </main>`;
  document.body.append(dialog);

  const back = dialog.querySelector('.la-back');
  const follow = dialog.querySelector('.la-follow');
  const name = dialog.querySelector('h1');
  const source = dialog.querySelector('.la-source');
  const sort = dialog.querySelector('.la-sort');
  const summary = dialog.querySelector('.la-summary');
  const list = dialog.querySelector('.la-rows');
  const empty = dialog.querySelector('.la-empty');
  const sources = [['fav', '收藏'], ['like', '喜欢']];
  let session = null;
  let escapeHeld = false;

  function accountId(){ return window.BRIDGE_ACCOUNT?.id || 'legacy'; }
  function current(){ return session && session.account === accountId(); }
  function rowInView(id){ return IDX[viewKey()]?.[id] || itemOf(id); }
  function gridCard(id){ return id ? grid.querySelector('.card[data-id="' + CSS.escape(id) + '"]') : null; }
  function authorButton(card){ return card?.querySelector('button[data-action="author"]'); }
  function workButton(id){ return id ? list.querySelector('[data-id="' + CSS.escape(id) + '"]') : null; }
  function publication(row){ return String(row.publish || '').trim(); }
  function byDate(a, b, oldest = false){
    const first = publication(a), second = publication(b);
    if (!first || !second) return Number(!first) - Number(!second);
    return oldest ? first.localeCompare(second) : second.localeCompare(first);
  }
  function likes(row){ return row.digg != null && row.digg !== '' && Number.isFinite(+row.digg) ? +row.digg : -1; }

  function collect(){
    const works = new Map();
    const incomplete = [];
    for (const [key] of sources){
      for (const row of DATA[key] || []){
        const id = String(row.aweme_id || '');
        if (!id || row.dead) continue;
        const uid = authKey(row);
        if (session.uid ? uid !== session.uid : id !== session.id){
          if (session.uid && !uid) incomplete.push({id, key, row});
          continue;
        }
        const work = works.get(id) || {id, rows:new Map()};
        work.rows.set(key, row);
        works.set(id, work);
      }
    }
    // An exact work ID links source copies even if one copy lacks author metadata.
    for (const {id, key, row} of incomplete){
      const work = works.get(id);
      if (work && !work.rows.has(key)) work.rows.set(key, row);
    }
    for (const work of works.values()){
      const copies = [...work.rows.values()];
      const verified = session.uid ? copies.filter(row => authKey(row) === session.uid) : copies;
      work.row = verified.sort((a, b) => byDate(a, b) || likes(b) - likes(a))[0];
    }
    session.works = works;
    session.fav = DATA.fav;
    session.like = DATA.like;
    session.build = dataBuild;
  }

  function paintFollow(){
    const on = !!session.uid && following.has(session.uid);
    follow.disabled = !session.uid || !personalEditAllowed();
    follow.textContent = on ? '取消关注' : '关注';
    follow.title = session.uid ? '' : '缺少作者 UID';
  }

  function paintWorks(keepPosition){
    const activeId = document.activeElement?.closest('.la-work')?.dataset.id;
    const y = dialog.scrollTop;
    const headerBottom = dialog.querySelector('header').getBoundingClientRect().bottom;
    const anchor = keepPosition && dialog.open && Array.from(list.children).find(el => el.getBoundingClientRect().bottom > headerBottom);
    const spot = anchor && {id:anchor.firstElementChild.dataset.id, top:anchor.getBoundingClientRect().top};
    const all = [...session.works.values()];
    const newest = all.slice().sort((a, b) => byDate(a.row, b.row)).find(work => work.row.author);
    name.textContent = String(newest?.row.author || session.name || '未知作者').replace(/^@+\s*/, '') || '未知作者';
    const visible = all.filter(work => source.value === 'all' || work.rows.has(source.value));
    visible.sort((a, b) => (sort.value === 'likes' ? likes(b.row) - likes(a.row) : 0)
      || byDate(a.row, b.row, sort.value === 'old') || a.id.localeCompare(b.id));
    const frag = document.createDocumentFragment();
    for (const {id, row, rows} of visible){
      const li = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'la-work';
      button.dataset.id = id;
      button.innerHTML = '<span class="la-thumb" aria-hidden="true"></span><span><span class="la-title"></span><span class="la-meta"></span></span>';
      const img = document.createElement('img');
      img.alt = '';
      img.loading = 'lazy';
      img.decoding = 'async';
      img.addEventListener('error', () => img.remove(), {once:true});
      img.src = './covers/' + encodeURIComponent(id) + '.jpg';
      button.firstElementChild.append(img);
      const title = splitDesc(row.desc).text || '无标题';
      button.querySelector('.la-title').textContent = title;
      const meta = sources.filter(([key]) => rows.has(key)).map(([, label]) => label);
      const date = publication(row).slice(0, 10);
      if (date) meta.push('发布 ' + date);
      if (likes(row) >= 0) meta.push('♥ ' + likes(row));
      button.querySelector('.la-meta').textContent = meta.join(' · ');
      li.append(button);
      frag.append(li);
    }
    list.replaceChildren(frag);
    summary.textContent = visible.length + ' 条本地作品';
    empty.hidden = visible.length > 0;
    empty.textContent = source.value === 'all' ? '库内暂无作品' : '此来源暂无作品';
    if (activeId) (workButton(activeId) || source).focus({preventScroll:true});
    const next = spot && workButton(spot.id)?.parentElement;
    if (keepPosition && dialog.open){
      dialog.scrollTop = next ? dialog.scrollTop + next.getBoundingClientRect().top - spot.top : y;
    }
  }

  function refresh(){
    if (!session) return;
    if (!current()){ leave(); return; }
    if (session.fav !== DATA.fav || session.like !== DATA.like || session.build !== dataBuild){
      collect();
      paintWorks(true);
    }
    paintFollow();
  }
  // The host repaints its counts after payload swaps and following changes, even at equal counts.
  const counts = new MutationObserver(refresh);

  function leave(){
    if (!session) return;
    const origin = session;
    session = null;
    counts.disconnect();
    if (dialog.open) dialog.close();
    if (origin.account !== accountId() || origin.view !== viewKey()) return;
    const anchor = origin.anchor;
    const batch = BATCHES[origin.view]?.findIndex(b => b.items.some(row => String(row.aweme_id) === origin.batchId));
    if (origin.played && batch >= 0 && ST[tab].batch !== batch && !searching()) setBatch(batch, false);
    if (anchor && gridCard(anchor.id)) restoreAnchor(anchor);
    const fallback = gridCard(captureAnchor()?.id)?.querySelector('.shot-play');
    const control = authorButton(gridCard(origin.id)) || fallback || document.getElementById('search');
    control?.focus({preventScroll:true});
  }

  function enter(id, row){
    const view = viewKey();
    const batch = BATCHES[view]?.[ST[tab].batch];
    const batchId = batch?.items.find(item => String(item.aweme_id) === id)?.aweme_id ?? batch?.items[0]?.aweme_id;
    session = {id, uid:authKey(row), name:row.author, view, batchId:String(batchId || ''),
               account:accountId(), anchor:captureAnchor()};
    source.value = 'all';
    sort.value = 'new';
    collect();
    paintWorks(false);
    paintFollow();
    counts.observe(document.getElementById('sub'), {childList:true});
    dialog.showModal();
    dialog.scrollTop = 0;
  }

  grid.addEventListener('click', event => {
    const control = event.target.closest('button[data-action="author"]');
    const card = control?.closest('.card');
    if (!card || card.classList.contains('dead') || !card.dataset.id) return;
    const row = rowInView(card.dataset.id);
    if (!row) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    enter(card.dataset.id, row);
  }, true);

  back.addEventListener('click', leave);
  follow.addEventListener('click', () => {
    if (!current()){ leave(); return; }
    toggleFollowing(session.uid);
    paintFollow();
  });
  for (const select of [source, sort]) select.addEventListener('change', () => {
    if (!current()){ leave(); return; }
    paintWorks(false);
    dialog.scrollTop = 0;
  });
  list.addEventListener('click', event => {
    const button = event.target.closest('.la-work');
    if (!button || !current() || !session.works.has(button.dataset.id) || !itemOf(button.dataset.id)) return;
    session.played = true;
    session.playing = button.dataset.id;
    session.playScroll = dialog.scrollTop;
    dialog.close();
    const rows = Array.from(list.querySelectorAll('.la-work'), el => session.works.get(el.dataset.id).row);
    openLibraryQueue(button.dataset.id,rows,'作者作品');
  });
  document.addEventListener('bridge:playclose', () => {
    const returning = session;
    if (!returning?.playing) return;
    // closePlay dispatches before its own focus and media cleanup.
    queueMicrotask(() => {
      if (session !== returning) return;
      if (!current()){ leave(); return; }
      refresh();
      dialog.showModal();
      (workButton(returning.playing) || source).focus({preventScroll:true});
      dialog.scrollTop = returning.playScroll;
      returning.playing = null;
    });
  });

  dialog.addEventListener('cancel', event => { event.preventDefault(); leave(); });
  function ownKeys(event){
    if (event.key === 'Escape' && escapeHeld){
      if (event.type === 'keyup') escapeHeld = false;
      event.stopImmediatePropagation();
      event.preventDefault();
      return;
    }
    if (!dialog.open) return;
    // Native select menus, Tab and button activation keep their default actions.
    event.stopImmediatePropagation();
    if (event.type === 'keydown' && event.key === 'Escape' && !event.isComposing && event.keyCode !== 229
        && !event.ctrlKey && !event.altKey && !event.metaKey){
      event.preventDefault();
      escapeHeld = true;
      leave();
    }
  }
  window.addEventListener('keydown', ownKeys, true);
  window.addEventListener('keyup', ownKeys, true);
  window.addEventListener('blur', () => { escapeHeld = false; });
})();
