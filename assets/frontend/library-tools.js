/* Progressive library tools; inline AFTER bridge.js in the same script. */
(function libraryTools(){
  'use strict';
  if (document.getElementById('library-tools') || typeof DATA === 'undefined') return;
  const grid = document.getElementById('grid'), search = document.getElementById('search');
  if (!grid || !search) return;
  const config = window.BRIDGE_ACCOUNT || {}, account = String(config.id || 'legacy');
  const root = document.createElement('details'); root.id = 'library-tools';
  root.innerHTML = `<summary>库工具 <span id="lt-summary"></span></summary>
    <div class="lt-body"><div class="lt-row">
    <label>范围 <select id="lt-scope"><option value="current">本页账号</option><option value="all">全部账号 · 只读</option></select></label>
    <label>作者 <input id="lt-author" type="search" placeholder="作者名或 UID"></label>
    <label>时长 <select id="lt-duration"><option value="all">全部</option><option value="short">＜1分钟</option><option value="medium">1–5分钟</option><option value="long">5–15分钟</option><option value="longest">≥15分钟</option><option value="unknown">未知 / 图集</option></select></label>
    <label>批次 <select id="lt-batch"><option value="">全部批次</option></select></label>
    <label><input id="lt-indexed" type="checkbox">索引搜索</label><button id="lt-reset" type="button">重置筛选</button></div>
    <p class="lt-hint">搜索框支持多词 AND。默认离线搜索本页分类；索引搜索覆盖账号全库。全部账号只读，播放请打开来源作品。</p>
    <div class="lt-row"><button id="lt-select" type="button" aria-pressed="false">选择模式</button><span id="lt-count" role="status">已选 0 项</span><button id="lt-visible" type="button">选择可见</button><button id="lt-clear" type="button">清空选择</button>
    <button data-lt-action="recycle" type="button">移入本地回收站</button><button data-lt-action="exclude" type="button">本地排除</button><button data-lt-action="restore" type="button">本地恢复</button>
    <label>导出 <select id="lt-format"><option value="csv">CSV</option><option value="markdown">Markdown</option><option value="html">独立 HTML</option></select></label><button id="lt-export" type="button">导出所选</button></div>
    <p id="lt-status" role="status" aria-live="polite"></p>
    <details id="lt-rules"><summary>规则统计</summary><div id="lt-rule-text"></div><button id="lt-rule-refresh" type="button">刷新规则</button></details>
    <details id="lt-maintenance"><summary>每日同步与健康检查</summary><div class="lt-row"><label><input id="lt-daily" type="checkbox">每日同步</label><label>本地时间 <input id="lt-time" type="time" value="09:00" required></label><label><input id="lt-health" type="checkbox">自动健康检查</label><button id="lt-save" type="button">保存计划</button><label>检查上限 <input id="lt-limit" type="number" value="5" min="1" max="10"></label><button id="lt-check" type="button">检查本地库</button><button id="lt-cancel" type="button">取消检查</button><button id="lt-refresh" type="button">刷新状态</button></div><p id="lt-maint-status" role="status" aria-live="polite"></p></details>
    </div>`;
  const remote = document.createElement('section'); remote.id = 'lt-results'; remote.hidden = true; remote.setAttribute('aria-label','索引搜索结果');
  grid.before(root, remote);
  const el = id => root.querySelector('#lt-' + id);
  const state = {selected:new Map(), mode:false, anchor:null, seq:0, timer:null, composing:false, items:[], offset:0, total:0, busy:false, controller:null};
  const idOf = d => String(d.id || d.aweme_id || '');
  const keyOf = d => JSON.stringify([String(d.account || account),idOf(d)]);
  const all = () => el('scope').value === 'all';
  const indexed = () => all() || el('indexed').checked;
  const say = text => {el('status').textContent = text;};
  const tokens = value => String(value || '').normalize('NFKC').toLocaleLowerCase().trim().split(/\s+/u).filter(Boolean);
  const originalHit = hitAll, originalSearching = searching, originalRender = render;
  let filterCache=null;
  hitAll = function(q){
    // Cache the extra pass: render, playback and checkbox decoration all ask
    // for the same hit list. Keep base duration metadata semantics intact.
    const base=originalHit(''), signature=JSON.stringify([viewKey(),tokens(q),ST[tab].duration,tokens(el('author').value),el('duration').value,el('batch').value]);
    if(filterCache && filterCache.base===base && filterCache.signature===signature)return filterCache.hits;
    const words=tokens(q), authors=tokens(el('author').value), batch=el('batch').value;
    const batchIds=batch ? new Set((BATCHES[viewKey()] || []).filter(b=>b.name===batch).flatMap(b=>b.items.map(idOf))) : null;
    const hits=base.filter(d=>{
      const text=[d.desc,d.title,d.author,d.author_uid].join(' ').normalize('NFKC').toLocaleLowerCase();
      const author=[d.author,d.author_uid].join(' ').normalize('NFKC').toLocaleLowerCase();
      return words.every(word=>text.includes(word)) && authors.every(word=>author.includes(word))
        && durationMatches(d,el('duration').value) && (!batchIds || batchIds.has(idOf(d)));
    });
    filterCache={base,signature,hits};return hits;
  };
  searching = function(){return originalSearching() || !!el('author').value.trim() || !!el('batch').value || el('duration').value !== 'all';};
  function localItems(){return visible();}
  function shown(){return indexed() && !remote.hidden ? state.items : localItems();}
  function updateSelection(){
    el('count').textContent = '已选 ' + state.selected.size + ' 项';
    el('select').setAttribute('aria-pressed',String(state.mode));
    root.dataset.selecting = String(state.mode);
    document.querySelectorAll('#grid .card, #lt-results .lt-result').forEach(card => {
      const key = card.dataset.ltKey;
      const checked = state.selected.has(key);
      card.classList.toggle('lt-selected',checked);
      const box = card.querySelector('.lt-pick'); if(box){box.checked=checked;box.hidden=!state.mode;}
    });
    root.querySelectorAll('[data-lt-action], #lt-save, #lt-check, #lt-cancel').forEach(b => {b.disabled=all() || state.busy || (b.hasAttribute('data-lt-action') && !state.selected.size);});
    el('export').disabled = state.busy || !state.selected.size;
    el('scope').disabled=state.busy;el('indexed').disabled=state.busy || all();
    ['select','visible','clear'].forEach(name=>{el(name).disabled=state.busy;});
    ['daily','time','health','limit'].forEach(name=>{el(name).disabled=all() || state.busy;});
    el('summary').textContent = all() ? '全部账号 · 只读' : '';
  }
  function decorate(){
    const rows = new Map(Object.values(IDX[viewKey()] || {}).map(d => [idOf(d),d]));
    grid.querySelectorAll('.card').forEach(card => {
      const d = rows.get(card.dataset.id); if(!d)return;
      card.dataset.ltKey=keyOf(d);
      if(!card.querySelector('.lt-pick')){
        const box=document.createElement('input');box.type='checkbox';box.className='lt-pick';box.setAttribute('aria-label','选择作品：'+(d.desc || idOf(d)));card.prepend(box);
      }
    });
    updateSelection();
  }
  let lastView = viewKey();
  render = function(){
    el('duration').value=ST[tab].duration || 'all';
    const viewChanged = lastView !== viewKey();
    if(viewChanged){closeFavoriteMenu();lastView=viewKey();batches();state.selected.clear();state.anchor=null;invalidate();}
    const result=originalRender.apply(this,arguments);decorate();
    if(viewChanged && indexed())queueMicrotask(()=>query());
    return result;
  };
  function batches(){
    const value=el('batch').value;el('batch').replaceChildren(new Option('全部批次',''));
    (BATCHES[viewKey()] || []).forEach(b => el('batch').add(new Option(b.name,b.name)));
    if([...el('batch').options].some(o=>o.value===value))el('batch').value=value;
  }
  async function api(path,body,signal){
    if(!config.managerToken)throw new Error('账号管理服务未配置；可继续离线筛选');
    const controller=new AbortController(), abort=()=>controller.abort();
    if(signal){if(signal.aborted)abort();else signal.addEventListener('abort',abort,{once:true});}
    let timeout;
    try{
      const work=async()=>{
        if(window.bridgeServicesReady)await window.bridgeServicesReady();
        if(controller.signal.aborted)throw new Error('请求已取消或超时');
        const response=await fetch('http://127.0.0.1:'+(config.managerPort || 9022)+path,{
          method:body === undefined ? 'GET':'POST',signal:controller.signal,
          headers:{'X-Bridge-Token':config.managerToken,...(body === undefined ? {}:{'Content-Type':'application/json'})},
          ...(body === undefined ? {}:{body:JSON.stringify(body)})});
        const result=await response.json();
        if(!response.ok || !result.ok)throw new Error(result.message || result.error || '本地服务请求失败');
        return result;
      };
      return await Promise.race([work(),new Promise((_,reject)=>{timeout=setTimeout(()=>{controller.abort();reject(new Error('本地服务超时；写操作请先刷新确认结果再重试'));},20000);})]);
    }finally{clearTimeout(timeout);if(signal)signal.removeEventListener('abort',abort);}
  }
  function invalidate(){state.seq++;clearTimeout(state.timer);if(state.controller)state.controller.abort();}
  function safeURL(d){
    try{const u=new URL(d.url || ('https://www.douyin.com/video/'+encodeURIComponent(idOf(d))));return ['https:','http:'].includes(u.protocol)?u.href:null;}catch(_){return null;}
  }
  function paintRemote(){
    remote.replaceChildren();
    const note=document.createElement('p');note.textContent='共 '+state.total+' 项 · 当前 '+state.items.length+' 项 · '+(all()?'全部账号只读':'账号索引');remote.append(note);
    state.items.forEach(d => {
      const row=document.createElement('article');row.className='lt-result';row.dataset.ltKey=keyOf(d);
      const box=document.createElement('input');box.type='checkbox';box.className='lt-pick';box.setAttribute('aria-label','选择作品：'+(d.desc || d.title || idOf(d)));
      const title=document.createElement('span');title.textContent=d.desc || d.title || idOf(d);
      const source=document.createElement('small');source.textContent='来源：'+(d.account_name || d.account || '未知账号')+(d.account_name && d.account?' ['+d.account+']':'')+' · '+(d.author || '未知作者');
      const link=document.createElement('a');link.textContent='打开来源作品';link.target='_blank';link.rel='noopener noreferrer';const url=safeURL(d);if(url)link.href=url;
      row.append(box,title,source,link);remote.append(row);
    });
    if(state.offset>0){const prev=document.createElement('button');prev.type='button';prev.textContent='上一页';prev.onclick=()=>query(Math.max(0,state.offset-100));remote.append(prev);}
    if(state.items.length && state.offset + state.items.length < state.total){const more=document.createElement('button');more.type='button';more.textContent='下一页';more.onclick=()=>query(state.offset+state.items.length);remote.append(more);}
    updateSelection();
  }
  async function query(offset=0){
    invalidate();const seq=state.seq;
    if(!indexed()){remote.hidden=true;grid.hidden=false;render();return;}
    const restoreFocus=remote.contains(document.activeElement);
    state.controller=new AbortController();grid.hidden=true;remote.hidden=false;
    state.items=[];remote.replaceChildren();updateSelection();say('正在查询本地索引…');
    try{
      const result=await api('/library/search',{account:all()?'all':account,q:search.value,author:el('author').value,duration:el('duration').value,batch:el('batch').value,offset,limit:100},state.controller.signal);
      if(seq!==state.seq)return;
      // Never silently assign an unknown merged row to the current account.
      state.items=(result.items || []).filter(d=>idOf(d) && (all()?d.account:(!d.account || String(d.account)===account)));state.offset=offset;state.total=Number(result.total)||0;
      paintRemote();say('索引：'+(result.backend || '本地')+(all()?' · 全部账号只读':''));
      if(restoreFocus){const target=remote.querySelector(state.mode?'.lt-pick':'a[href],button');if(target)target.focus({preventScroll:true});}
    }catch(error){
      if(seq!==state.seq)return;
      if(all()){state.items=[];remote.replaceChildren();say('全部账号视图不可用：'+error.message+'。请切回本页账号离线浏览。');}
      else{remote.hidden=true;grid.hidden=false;render();say('索引不可用，已回退本页离线筛选：'+error.message);}
    }
  }
  function changed(immediate=false){
    invalidate();ST[tab].spage=0;invalidateFilterPlayback();
    if(!indexed()){
      remote.hidden=true;grid.hidden=false;
      // Keep the base pointer-safe search render scheduler: blur must not
      // replace a card between pointerdown and click.
      cancelSearchRender();grid.setAttribute('aria-busy','true');scheduleSearchRender();
      say('离线筛选');
    } else {
      state.items=[];remote.replaceChildren();grid.hidden=true;remote.hidden=false;
      if(immediate)query();else state.timer=setTimeout(()=>query(),220);
    }
    updateSelection();
  }
  function select(d,event){
    const rows=shown(), key=keyOf(d), index=rows.findIndex(x=>keyOf(x)===key), anchor=rows.findIndex(x=>keyOf(x)===state.anchor);
    if(event.shiftKey && anchor>=0 && index>=0)rows.slice(Math.min(anchor,index),Math.max(anchor,index)+1).forEach(x=>state.selected.set(keyOf(x),x));
    else {if(state.selected.has(key))state.selected.delete(key);else state.selected.set(key,d);state.anchor=key;}
    updateSelection();
  }
  function capture(event){
    const card=event.target.closest('#grid .card, #lt-results .lt-result');
    if(state.busy){if(card){event.preventDefault();event.stopImmediatePropagation();}return;}
    if(!state.mode || !card || (event.target.closest('a') && card.closest('#lt-results')))return;
    const d=shown().find(x=>keyOf(x)===card.dataset.ltKey);if(!d)return;
    // Checkbox clicks have already performed native pre-activation. Canceling
    // them would roll checked back after our selection paint.
    if(event.type!=='click' || !event.target.matches('.lt-pick'))event.preventDefault();
    event.stopImmediatePropagation();select(d,event);
  }
  grid.addEventListener('click',capture,true);remote.addEventListener('click',capture,true);
  [grid,remote].forEach(host=>host.addEventListener('keydown',event=>{
    if(state.mode && !event.isComposing && event.target.matches('.lt-pick') && [' ','Enter'].includes(event.key)){capture(event);}
  },true));
  el('select').onclick=()=>{state.mode=!state.mode;updateSelection();say(state.mode?'点击选择；Ctrl / ⌘ 切换选择，Shift 连续选择。':'已退出选择模式，可正常播放。');};
  el('visible').onclick=()=>{state.mode=true;shown().forEach(d=>state.selected.set(keyOf(d),d));updateSelection();};
  el('clear').onclick=()=>{state.selected.clear();state.anchor=null;updateSelection();};
  el('scope').onchange=()=>{
    state.selected.clear();state.anchor=null;el('indexed').disabled=all();changed(true);
    if(el('rules').open)rules();
    if(el('maintenance').open)maintenance();
  };
  el('indexed').onchange=()=>changed(true);
  ['author','duration','batch'].forEach(name=>el(name).addEventListener(name==='author'?'input':'change',event=>{
    if(name==='duration')ST[tab].duration=el('duration').value;
    if(!state.composing && !event.isComposing)changed();
  }));
  el('author').addEventListener('compositionstart',()=>{state.composing=true;invalidate();});
  el('author').addEventListener('compositionend',()=>{state.composing=false;changed();});
  search.addEventListener('compositionstart',()=>{state.composing=true;invalidate();});
  search.addEventListener('compositionend',()=>{state.composing=false;if(indexed())changed();});
  search.addEventListener('input',event=>{if(indexed() && !state.composing && !event.isComposing)changed();});
  el('reset').onclick=()=>{el('author').value='';el('duration').value='all';ST[tab].duration='all';el('batch').value='';clearSearch();changed(true);};
  // Native controls own their keys. In a remote or explicit selection view,
  // suppress base O/X/navigation shortcuts that refer to the hidden local grid.
  document.addEventListener('keydown',event=>{
    if(document.getElementById('play').classList.contains('on'))return;
    if(event.target.closest('#library-tools, #lt-results') || ((indexed() || state.mode) && !event.target.closest('input,textarea,[contenteditable=true]'))){
      if(state.mode && event.target.matches('.lt-pick') && [' ','Enter'].includes(event.key) && !event.isComposing){capture(event);return;}
      event.stopPropagation();
    }
  },true);
  // The base clear-search button and Escape clear ST without an input event.
  const baseClearSearch=clearSearch;
  clearSearch=function(){const value=baseClearSearch.apply(this,arguments);if(indexed())changed();return value;};
  const favoriteMenu = document.createElement('button');
  favoriteMenu.type = 'button'; favoriteMenu.id = 'lt-favorite-menu';
  favoriteMenu.textContent = '移出收藏 · 本地回收站';
  favoriteMenu.hidden = true;
  document.body.append(favoriteMenu);
  let favoriteCard = null;
  function closeFavoriteMenu(restoreFocus){
    const card = favoriteCard;
    favoriteMenu.hidden = true; favoriteCard = null;
    if(restoreFocus === true && card && card.isConnected){
      const control = card.querySelector('[data-action="play"]');
      if(control)control.focus({preventScroll:true});
    }
  }
  grid.addEventListener('contextmenu',event=>{
    const card=event.target.closest('.card[data-id]');
    if(tab!=='fav' || indexed() || !card || !IDX.fav[card.dataset.id])return;
    event.preventDefault();
    if(state.busy)return;
    favoriteCard=card;favoriteMenu.hidden=false;
    const rect=card.getBoundingClientRect();
    const x=event.clientX || rect.left, y=event.clientY || rect.top;
    favoriteMenu.style.left=Math.max(4,Math.min(x,window.innerWidth-favoriteMenu.offsetWidth-4))+'px';
    favoriteMenu.style.top=Math.max(4,Math.min(y,window.innerHeight-favoriteMenu.offsetHeight-4))+'px';
    favoriteMenu.focus({preventScroll:true});
  });
  document.addEventListener('pointerdown',event=>{if(event.target!==favoriteMenu)closeFavoriteMenu();},true);
  window.addEventListener('scroll',closeFavoriteMenu,{passive:true});
  window.addEventListener('resize',closeFavoriteMenu);
  window.addEventListener('blur',closeFavoriteMenu);
  favoriteMenu.addEventListener('keydown',event=>{
    event.stopPropagation();
    if(event.key==='Escape'){event.preventDefault();closeFavoriteMenu(true);}
    if(event.key==='Tab')closeFavoriteMenu(true);
  });
  favoriteMenu.onclick=async()=>{
    const card=favoriteCard, id=card && card.dataset.id;
    closeFavoriteMenu(true);
    if(state.busy || tab!=='fav' || indexed() || !card || !grid.contains(card) || !IDX.fav[id])return;
    state.busy=true;updateSelection();let saved=false;
    try{
      const result=await api('/library/bulk',{account,action:'recycle',ids:[id],confirm:true});
      if(result.account!==account || result.action!=='recycle' || result.local_only!==true)throw new Error('无法确认本页账号的移出结果');
      saved=true;
      const row=IDX.fav[id];
      if(row)delete AUTH_CACHE[authKey(row)];
      DATA.fav=DATA.fav.filter(d=>d.aweme_id!==id);delete IDX.fav[id];delete ROAMB.fav;
      for(const batch of BATCHES.fav)batch.items=batch.items.filter(d=>d.aweme_id!==id);
      if(ST.fav.focus===id)ST.fav.focus=null;
      state.selected.delete(keyOf({id}));
      rebuildFollowing();renderNavKey='';paintCounts();render();invalidateFilterPlayback();
      toast('已移出收藏，正在更新本地回收站…');
      await rebuildLibrary(()=>{}, true);
    }catch(error){
      toast(saved?'已保存移出，但回收站页面更新失败，请稍后在设置中重建本地库。':'未确认移出，视频仍保留在当前页：'+error.message,{ms:11000});
    }finally{state.busy=false;updateSelection();}
  };
  async function rebuildLibrary(notify=say, keepSpot=false){
    notify('本地库修改已保存，正在提交本页账号的页面重建；尚未刷新显示…');
    const started=await api('/accounts/rebuild',{id:account}), task=started.task;
    if(!task || !task.id || task.account!==account || task.kind!=='rebuild')throw new Error('无法确认本页账号的重建任务；请在账号设置中确认状态');
    const taskId=task.id, deadline=Date.now()+120000;
    let current=task;
    while(true){
      if(current.id!==taskId || current.account!==account || current.kind!=='rebuild')throw new Error('重建任务已变化；未刷新页面，请在账号设置中确认本页账号状态');
      if(current.state==='complete')break;
      if(!['running','cancelling'].includes(current.state))throw new Error('本地页面重建未完成；请在账号设置中检查后手动重建');
      if(Date.now()>=deadline)throw new Error('等待本地页面重建超时；任务可能仍在执行，请在账号设置中确认后重载');
      notify('本地库修改已保存，正在等待本页账号的页面重建完成；仅处理本地数据…');
      await new Promise(resolve=>setTimeout(resolve,500));
      const status=await api('/accounts');current=status.task || {};
    }
    notify('本地页面重建成功，正在重新载入…');
    if(keepSpot){
      // Rebuild targets this page, not necessarily the manager's active account.
      saveSpot();location.reload();
    }else if(window.chrome && window.chrome.webview)window.chrome.webview.postMessage({bridgeAccounts:'reload'});
    else location.reload();
  }
  async function bulk(action){
    if(all() || state.busy || !state.selected.size)return;
    const ids=[...state.selected.values()].filter(d=>String(d.account || account)===account).map(idOf);
    if(ids.length!==state.selected.size){say('选择包含其他账号；请清空后重选。');return;}
    const label={recycle:'移入本地回收站',exclude:'本地排除',restore:'本地恢复'}[action];
    if(!window.confirm('确认将 '+ids.length+' 项'+label+'？仅影响本地库，不修改抖音收藏或喜欢。'))return;
    if(!config.managerToken){say('账号管理服务未配置，无法修改本地库。');return;}
    state.busy=true;updateSelection();let saved=false;
    try{
      await api('/library/bulk',{account,action,ids,confirm:true});saved=true;
      await rebuildLibrary();state.selected.clear();state.anchor=null;
    }catch(error){say(saved?'本地库修改已保存，但页面尚未更新：'+error.message+'。已保留选择，请勿重复提交。':label+'失败，结果未确认：'+error.message+'。已保留选择，请先确认本地库状态。');}
    finally{state.busy=false;updateSelection();}
  }
  root.querySelectorAll('[data-lt-action]').forEach(b=>b.onclick=()=>bulk(b.dataset.ltAction));
  el('export').onclick=async()=>{
    if(state.busy || !state.selected.size)return;
    const scope=all()?'all':account, selections=[...state.selected.values()].map(d=>({account:String(d.account || account),id:idOf(d)})), ids=[...new Set(selections.map(d=>d.id))];
    state.busy=true;updateSelection();
    try{
      const result=await api('/library/export',{account:scope,selections,format:el('format').value});
      if(typeof result.content!=='string')throw new Error('导出内容无效');
      const blob=new Blob([result.content],{type:result.mime || 'text/plain;charset=utf-8'}),url=URL.createObjectURL(blob),link=document.createElement('a');
      link.href=url;link.download=String(result.filename || 'library-export.txt').split(/[\\/]/).pop();document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);say('已导出 '+state.selected.size+' 项。');
    }catch(error){say('导出失败：'+error.message);}finally{state.busy=false;updateSelection();}
  };
  let ruleSeq=0;
  async function rules(){
    const seq=++ruleSeq,scope=all()?'all':account;
    try{
      const result=await api('/library/rules?account='+encodeURIComponent(scope));
      if(seq!==ruleSeq || scope!==(all()?'all':account))return;
      const rows=Array.isArray(result.rules)?result.rules:Object.entries(result.rules || {}).map(([name,value])=>({name,...(typeof value==='object'?value:{value})}));
      const summary=document.createElement('p');summary.textContent='规则 '+rows.length+' 条 · '+(all()?'全部账号只读':'本页账号');
      const list=document.createElement('ul');
      const count=value=>Number.isFinite(Number(value))?Math.max(0,Number(value)):0;
      const source=value=>value.account_name?value.account_name+(value.account?' ['+value.account+']':''):(value.account || '本页账号');
      rows.forEach(rule=>{const item=document.createElement('li');item.textContent=(rule.label || rule.name || '未命名规则')+' · '+source(rule)+' · 命中 '+count(rule.hits ?? rule.matched)+' 项 · 独占 '+count(rule.unique_hits)+' 项';list.append(item);});
      const stats=document.createElement('div');
      (Array.isArray(result.accounts)?result.accounts:[]).forEach(value=>{const p=document.createElement('p');p.textContent=source(value)+' · 共命中 '+count(value.matched)+' 项 · 多规则重叠 '+count(value.overlap_items)+' 项';stats.append(p);});
      (Array.isArray(result.overlaps)?result.overlaps:[]).forEach(value=>{const p=document.createElement('p');p.textContent=source(value)+' · '+(value.left_label || '规则一')+' / '+(value.right_label || '规则二')+' · 重叠 '+count(value.count)+' 项';stats.append(p);});
      el('rule-text').replaceChildren(summary,list,stats);
    }catch(error){if(seq===ruleSeq)el('rule-text').textContent='规则统计不可用：'+error.message;}
  }
  el('rules').addEventListener('toggle',()=>{if(el('rules').open)rules();});el('rule-refresh').onclick=rules;
  let maintenanceSeq=0;
  function healthText(result){
    const health=result.health || result;
    if((result.account && result.account!==account) || (health.account && health.account!==account))throw new Error('收到其他账号的维护状态，已忽略');
    const labels={idle:'空闲',running:'检查中',cancelling:'正在取消',cancelled:'已取消',complete:'检查完成',failed:'检查失败',deferred:'等待本地服务空闲',stopped:'已停止'};
    const count=value=>Number.isFinite(Number(value))?Math.max(0,Number(value)):0;
    return '健康检查：'+(labels[health.state] || '状态待确认')+' · 已检查 '+count(health.checked)+' / '+count(health.total)+' 项'+(result.error || health.error?' · 维护服务异常，请稍后刷新状态':'');
  }
  let healthPoll=null, healthPollCount=0;
  function followHealth(status){
    clearTimeout(healthPoll);
    const value=status && (status.health || status);
    if(!value || all() || !['running','cancelling'].includes(value.state) || healthPollCount++>=300)return;
    healthPoll=setTimeout(()=>{if(!all())maintenance();},2000);
  }
  window.addEventListener('pagehide',()=>clearTimeout(healthPoll));
  async function maintenance(){
    const seq=++maintenanceSeq;
    if(all()){el('maint-status').textContent='全部账号视图只读';return;}
    try{const [settings,status]=await Promise.all([api('/maintenance/settings?account='+encodeURIComponent(account)),api('/maintenance/status?account='+encodeURIComponent(account))]);
      if(seq!==maintenanceSeq || all())return;
      const value=settings.settings || settings;
      if(value.account && value.account!==account)throw new Error('收到其他账号的维护设置，已忽略');
      const text=healthText(status);el('daily').checked=!!value.enabled;el('time').value=value.daily_time || '09:00';el('health').checked=!!value.health_enabled;el('maint-status').textContent=text;followHealth(status);
    }catch(error){if(seq===maintenanceSeq && !all())el('maint-status').textContent='维护服务不可用：'+error.message;}
  }
  el('maintenance').addEventListener('toggle',()=>{if(el('maintenance').open)maintenance();});el('refresh').onclick=maintenance;
  async function maintain(path,body){
    if(all() || state.busy)return;
    const seq=++maintenanceSeq;state.busy=true;updateSelection();
    try{const result=await api(path,{account,...body});if(seq!==maintenanceSeq || all())return;if(result.account && result.account!==account)throw new Error('收到其他账号的维护结果，已忽略');el('maint-status').textContent=path==='/maintenance/settings'?'已提交：本页账号的维护计划已保存':'已提交：'+healthText(result);healthPollCount=0;followHealth(result);}
    catch(error){if(seq===maintenanceSeq && !all())el('maint-status').textContent='操作失败：'+error.message;}
    finally{state.busy=false;updateSelection();}
  }
  el('save').onclick=()=>{if(all())return;if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(el('time').value)){el('maint-status').textContent='请输入有效的每日时间 HH:MM';return;}maintain('/maintenance/settings',{enabled:el('daily').checked,daily_time:el('time').value,health_enabled:el('health').checked});};
  el('check').onclick=()=>{if(all())return;const limit=Number(el('limit').value);if(!Number.isInteger(limit)||limit<1||limit>10){el('maint-status').textContent='检查上限应为 1–10 的整数';return;}maintain('/maintenance/check',{limit});};
  el('cancel').onclick=()=>maintain('/maintenance/cancel',{});
  const baseSetDuration=setDuration;
  setDuration=function(){const result=baseSetDuration.apply(this,arguments);if(indexed())changed();return result;};
  el('duration').value=ST[tab].duration || 'all';batches();decorate();
})();
