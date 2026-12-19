// Account UI shares the existing settings panes and button styles.
(function accountMarkup(){
  // General desktop smoke tests audit commands and must never operate real accounts.
  if(window.__bridgeReadOnlySmoke && window.BRIDGE_ACCOUNT)window.BRIDGE_ACCOUNT.managed=false;
  const nav=document.getElementById('setnav'), panes=document.querySelector('#set .spane');
  const item=document.createElement('button'); item.className='snavitem'; item.dataset.pane='accounts'; item.textContent='账号';
  nav.insertBefore(item,nav.querySelector('.snone'));
  const pane=document.createElement('div');pane.id='account-panel';pane.className='pane';pane.dataset.pane='accounts';pane.setAttribute('role','tabpanel');
  pane.innerHTML='<div class="sec first"><h3>账号</h3><p id="account-current">正在连接账号服务…</p><div id="account-list"></div><div class="ctl"><button id="account-add">添加账号</button><button class="ghost" id="account-sync">完整同步</button><button class="ghost" id="account-cancel">取消任务</button></div><p id="account-login-result" role="status" aria-live="polite" hidden></p><p id="account-status" role="status" aria-live="polite"></p><p id="account-notice"></p></div>';
  panes.appendChild(pane);
  const guide=document.createElement('div');guide.id='account-guide';guide.setAttribute('role','dialog');guide.setAttribute('aria-modal','true');guide.setAttribute('aria-labelledby','account-guide-title');guide.hidden=true;
  guide.innerHTML='<div class="sheet"><h2 id="account-guide-title">欢迎使用 Local Box</h2><p>将抖音喜欢与收藏整理到本地，方便搜索、分类和播放。不影响抖音中的喜欢与收藏。</p><ol><li>在抖音官方窗口，用本人手机扫码确认。</li><li>登录后自动同步喜欢与收藏，可取消并稍后继续。</li><li>同步完成后进入本地库。账号可在设置中管理。</li></ol><p id="account-guide-notice"></p><p id="account-guide-login-result" role="status" aria-live="polite" hidden></p><p id="account-guide-status" role="status" aria-live="polite"></p><div class="row"><button id="account-guide-later" class="ghost">稍后再说</button><button id="account-guide-cancel" class="ghost">取消任务</button><button id="account-guide-login">扫码登录</button><button id="account-guide-add" class="ghost">添加账号</button><button id="account-guide-retry" class="ghost" hidden>继续同步 / 重试</button><button id="account-guide-enter" hidden>进入本地库</button></div></div>';
  document.body.appendChild(guide);
  // Put the task outcome before the caveat; keep the latter visible only once.
  guide.querySelector('ol').className='account-steps';
  guide.querySelector('.sheet > p').className='account-intro';
  getNoticeAfterStatus('account-guide');
  function getNoticeAfterStatus(prefix){
    const status=document.getElementById(prefix+'-status');
    status.after(document.getElementById(prefix+'-notice'));
  }
  const style=document.createElement('style'); style.textContent='#account-guide:not([hidden]){display:flex;position:fixed;inset:0;z-index:900;background:rgba(0,0,0,.65);align-items:center;justify-content:center;padding:24px}#account-guide .sheet{background:var(--s-2);border:1px solid var(--line-2);border-radius:16px;padding:32px;max-width:680px;max-height:85vh;overflow:auto}#account-guide p,#account-guide li{color:var(--dim);line-height:1.8}#account-guide .row,#account-list .account-row{display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-top:16px}#account-list .account-row{justify-content:space-between;padding:12px;border-bottom:1px solid var(--line)}#account-status,#account-guide-status{white-space:pre-line}#account-guide button,#account-panel button{border:1px solid var(--line-2);border-radius:var(--r-2);padding:8px 16px;background:var(--s-3);color:var(--ink);cursor:pointer}#account-guide button:not(.ghost),#account-panel button:not(.ghost){background:var(--mark);border-color:var(--mark);color:var(--bg);font-weight:600}#account-guide button:disabled,#account-panel button:disabled{opacity:.4;cursor:not-allowed}#account-guide button:focus-visible,#account-panel button:focus-visible{outline:2px solid var(--mark);outline-offset:3px}';document.head.appendChild(style);
})();

async function bridgeAccountCommand(action){
  const config=window.BRIDGE_ACCOUNT;
  if(!config||!config.managed)return Promise.reject(new Error('本页没有账号配置'));
  if(window.bridgeServicesReady)await window.bridgeServicesReady();
  return fetch('http://127.0.0.1:'+(config.managerPort||9022)+'/accounts/'+action,{
    method:'POST',headers:{'X-Bridge-Token':config.managerToken,'Content-Type':'application/json'},
    body:JSON.stringify({id:config.id})
  }).then(async response=>{const result=await response.json();if(!response.ok||!result.ok)throw new Error(result.message||'本地账号任务失败');return result;});
}

function initAccounts(){
  const config=window.BRIDGE_ACCOUNT;
  const get=id=>document.getElementById(id);
  const notice='隐藏、删除或私密作品可能无法获取，数量可能少于抖音显示。网络或登录失败会单独提示。';
  get('account-notice').textContent=notice; get('account-guide-notice').textContent=notice;
  if(!config || !config.managed){get('account-current').textContent='请从 Local Box 桌面入口管理账号。';return;}
  let snapshot=null,pending=false,requestedSync=null,errorMessage='';
  const help=get('account-update-help');
  if(help){
    help.querySelector('h3').textContent='更新喜欢与收藏';
    const texts=['更新库：只添加新喜欢与收藏，连续两页无新增即停止。完整重扫：扫描到末页并合并结果。两者均保留本地已有作品，不移除已取消的喜欢或收藏。','可随时取消；「继续同步 / 重试」保留原模式并从断点继续。新任务从第一页开始。','首次同步需验证账号。添加新账号会建立独立库，不改变旧库归属。'];
    help.querySelectorAll('p').forEach((p,i)=>{if(texts[i])p.textContent=texts[i];});
  }
  const fullLabel=updFullBtn.querySelector('.sidebar-update-copy strong');
  if(fullLabel){fullLabel.textContent='全量重扫';updFullBtn.querySelector('small').textContent='完整扫描喜欢与收藏';}
  else updFullBtn.textContent='全量重扫';
  updFullBtn.title='完整扫描喜欢与收藏，保留本地已有作品';
  const endpoint='http://127.0.0.1:'+(config.managerPort||9022);
  async function api(path,body){
    if(window.bridgeServicesReady){
      if(!snapshot)message('服务准备中，可先浏览。');
      await window.bridgeServicesReady();
    }
    const response=await fetch(endpoint+path,{method:body?'POST':'GET',headers:{'X-Bridge-Token':config.managerToken,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});
    const result=await response.json();if(!response.ok||!result.ok)throw new Error(result.message||'本地账号服务连接失败，请重试');return result;
  }
  function message(text,kind='info'){
    ['account-status','account-guide-status'].forEach(id=>{
      const status=get(id);status.replaceChildren();status.dataset.state=kind;
      String(text).split('\n').forEach((line,i)=>{
        const part=document.createElement('span');
        part.className=line.startsWith('任务账号：')?'account-owner':(i&& !String(text).split('\n')[i-1].startsWith('任务账号：')?'account-detail':'account-message');
        part.textContent=line;status.append(part);
      });
    });
  }
  function openGuide(){get('account-guide').hidden=false;const button=get('account-guide').querySelector('button:not([hidden]):not(:disabled)');if(button)button.focus();}
  function guideAccount(){const task=snapshot&&snapshot.task||{};return task.state==='duplicate'?task.existing:(task.account||config.id);}
  function navigate(){if(window.chrome&&chrome.webview)chrome.webview.postMessage({bridgeAccounts:'reload'});else location.reload();}
  async function act(path,body={}){
    if(pending)return;
    const switching=path==='/accounts/switch'&&personalAccount;
    if(switching&&personalAction){toast('请等待个人数据操作完成。');return;}
    pending=true;errorMessage='';
    try{
      if(switching){
        saveWatchProgress(true);
        personalAction='switch';paintPersonalStatus();
        if(!await flushPersonal())throw new Error('个人数据还有更改待保存，请在设置中重试后切换账号。');
      }
      const result=await api(path,body);
      if(path==='/accounts/sync')requestedSync=result.task && result.task.id;
      paint(result);
      if(path==='/accounts/switch')navigate();
    }
    catch(error){
      errorMessage=error.message;message(errorMessage,'failed');setSyncStatus('error',errorMessage);
      if(get('account-guide').hidden)toast(errorMessage,{ms:10000});
    }
    finally{
      if(switching){personalAction='';paintPersonalStatus();}
      pending=false;
    }
  }
  function paint(state){
    snapshot=state;
    const task=state.task||{}, busy=task.state==='running'||task.state==='cancelling';
    get('account-guide').dataset.phase=task.kind==='sync'?'sync':'login';
    const displayed=state.accounts.find(a=>a.id===config.id);
    const sessionState = displayed && displayed.session && displayed.session.state;
    const loginRequired=task.kind==='sync'&&task.account===config.id&&task.state==='failed'&&task.code==='session_expired'&&sessionState==='expired';
    get('account-guide-title').textContent=loginRequired?'抖音登录已失效':task.kind==='sync'
      ? (busy?'正在同步':task.state==='complete'?'同步完成':task.state==='failed'?'同步未完成':'同步已暂停')
      : '欢迎使用 Local Box';
    const current=state.accounts.find(a=>a.id===state.active);
    const otherTask = !!displayed && displayed.verified && task.account && task.account !== config.id;
    const completedSync = task.kind === 'sync' && task.state === 'complete' && !otherTask;
    const syncState = otherTask || busy ? 'warning' : task.state === 'failed' ? 'error'
      : sessionState === 'expired' || sessionState === 'logged_out' || task.state === 'cancelled' ? 'warning'
      : completedSync ? 'ready' : !displayed || !displayed.verified || sessionState !== 'logged_in' ? 'warning' : 'ready';
    setSyncStatus(syncState, otherTask ? '其他账号任务待处理' : busy ? '正在处理账号任务'
      : task.state === 'failed' ? '同步或账号任务失败' : syncState === 'warning' ? '同步已暂停或登录待确认' : '就绪');
    get('account-current').textContent=displayed?'本页账号：'+displayed.name:'本页尚未登录账号';
    if(current&&current.id!==config.id)get('account-current').textContent+=' · 待进入账号：'+current.name;
    const list=get('account-list');list.replaceChildren();
    state.accounts.forEach(account=>{
      const row=document.createElement('div');row.className='account-row';
      const session=account.session||{};
      const sessionLabel={logged_in:'当前登录已验证',expired:'登录已失效',logged_out:'尚未登录',unknown:'当前登录未确认'}[session.state]||'当前登录未确认';
      const label=document.createElement('span');label.textContent=account.name+(account.id===config.id?' · 本页':'')+(!account.verified?' · 待验证身份':'')+' · '+sessionLabel;
      if(session.message)label.title=session.message;
      row.appendChild(label);
      const check=document.createElement('button');check.className='ghost';check.textContent='检查登录状态';check.disabled=busy;check.onclick=()=>act('/accounts/check',{id:account.id});row.appendChild(check);
      const verify=document.createElement('button');verify.className='ghost';
      const legacyFailed=account.id==='legacy'&&!account.verified&&task.account==='legacy'&&['failed','cancelled'].includes(task.state);
      verify.textContent=legacyFailed?'添加新账号':(account.verified?'重新扫码验证':'验证原有账号');verify.disabled=busy;verify.onclick=()=>{openGuide();act('/accounts/login',legacyFailed?{}:{id:account.id});};row.appendChild(verify);
      if(account.id!==config.id){const choose=document.createElement('button');choose.textContent='切换';choose.disabled=busy;choose.onclick=()=>act('/accounts/switch',{id:account.id});row.appendChild(choose);}list.appendChild(row);
    });
    ['account-add','account-sync','account-guide-login','account-guide-add','account-guide-retry'].forEach(id=>get(id).disabled=busy);
    get('account-cancel').disabled=!busy;get('account-guide-cancel').disabled=!busy;
    const target=state.accounts.find(a=>a.id===guideAccount());
    const taskAccount=state.accounts.find(a=>a.id===task.account);
    const loginResult=task.login_result||{};
    const loginOwner=state.accounts.find(a=>a.id===loginResult.account);
    const loginSucceeded=loginResult.state==='success'&&loginResult.account===task.account&&!!loginOwner;
    ['account-login-result','account-guide-login-result'].forEach(id=>{
      get(id).hidden=!loginSucceeded||loginRequired;
      get(id).textContent=loginSucceeded&&!loginRequired?'登录成功 · '+loginOwner.name:'';
    });
    const pageFailed=loginSucceeded&&task.code==='page_failed';
    const completed=task.state==='complete'&&task.kind==='sync';
    const recoverable=['failed','cancelled'].includes(task.state);
    const legacyFailed=task.account==='legacy'&&taskAccount&&!taskAccount.verified&&recoverable;
    get('account-guide-enter').hidden=busy||!target;
    get('account-guide-enter').textContent=task.state==='duplicate'?'进入已存在账号':'进入本地库';
    get('account-guide-retry').hidden=busy||loginRequired||(!pageFailed&&(!recoverable||task.kind!=='sync'))||!taskAccount||!taskAccount.verified;
    get('account-guide-retry').textContent=pageFailed?'重试生成本地库':'继续同步 / 重试';
    get('account-guide-login').hidden=completed||task.state==='duplicate'||(!get('account-guide-retry').hidden);
    get('account-guide-login').textContent=legacyFailed?'添加新账号':(displayed&&!displayed.verified&&!recoverable?'验证原有账号':'扫码登录');
    let text=task.message||'请选择账号，或添加账号。';
    if(busy){
      const p=task.progress||{};
      const phase=p.phase||p.state&&p.state.phase||p.state;
      const progressMessage=p.message||p.state&&p.state.message;
      text=progressMessage||(task.kind==='check'?'正在检查登录…':task.kind==='login'?(phase==='qr_ready'?'二维码已就绪，请用本人手机扫码确认。':'正在打开抖音登录窗口…'):(p.kind==='verify'?'正在验证任务账号…':p.kind==='build'?'正在生成本地库…':'正在同步'+(p.kind==='likes'?'喜欢':'收藏')+' · '+(p.pages||0)+' 页 / 收到 '+(p.received||0)+' 条（未去重）'));
    }
    if(task.state==='cancelled')text=task.kind==='sync'?'已取消同步。本地库保留，可从断点继续。':task.kind==='login'?'已取消登录。原账号与本地库保留，可重新扫码。':'任务已取消，本地库保留。';
    if(task.state==='duplicate')text='账号已存在，请切换到该账号。';
    if(task.kind==='sync'&&task.state==='complete'){
      const progress=task.progress||{},c=progress.counts||{};
      const mode=progress.mode||task.mode;
      const incremental=mode==='incremental';
      const label=incremental?'增量同步完成：本轮新增':mode==='full'?'完整同步完成：本轮获取':'同步完成：本轮获取';
      text=label+'收藏 '+(c.favorites||0)+' 条，喜欢 '+(c.likes||0)+' 条。';
    }
    if(loginRequired)text='请重新扫码登录后再更新。本地库仍可浏览。';
    else if(task.kind==='sync'&&task.state==='failed')text='同步失败：'+text+'\n本地库保留，可继续同步 / 重试。';
    if(legacyFailed)text+='\n尚未确认原账号身份。可添加新账号建立独立库，原有本地库保留。';
    const owner=task.state==='duplicate'?target:taskAccount;
    if(owner)text='任务账号：'+owner.name+'\n'+text;
    if(!pending||busy)message(errorMessage&&!busy?errorMessage:text,errorMessage&&!busy?'failed':task.state);
    // Startup only reads local state. Historical tasks and cached session results
    // never open a dialog; only a sync requested in this page can prompt again.
    if(requestedSync&&task.id===requestedSync&&!busy){
      requestedSync=null;
      if(loginRequired)openGuide();
      else if(task.state==='failed'&&get('account-guide').hidden)toast('同步未完成：'+(task.message||'请重试'),{ms:10000});
    }
    get('account-sync').disabled=busy;
  }
  get('account-add').onclick=()=>{openGuide();act('/accounts/login');};
  function scan(mode,showProgress=false){
    const displayed=snapshot&&snapshot.accounts.find(a=>a.id===config.id);
    if(!snapshot){toast('账号服务准备中，请稍后重试',{ms:5000});return;}
    if(!displayed||!displayed.verified){
      openGuide();
      get('account-guide-login').hidden=false;
      get('account-guide-login').textContent=displayed?'验证原有账号':'扫码登录';
      get('account-guide-retry').hidden=true;
      errorMessage='请先验证本页账号，或添加新账号建立独立库。旧库归属不变；扫码确认后自动同步。';
      message(errorMessage);
      return;
    }
    if(showProgress)openGuide();
    act('/accounts/sync',{id:config.id,mode});
  }
  get('account-sync').onclick=()=>scan('full',true);
  get('account-guide-add').onclick=()=>act('/accounts/login');
  get('account-guide-login').onclick=()=>{
    const task=snapshot&&snapshot.task||{};
    const displayed=snapshot&&snapshot.accounts.find(a=>a.id===config.id);
    const failedLegacy=displayed&&displayed.id==='legacy'&&!displayed.verified&&task.account==='legacy'&&['failed','cancelled'].includes(task.state);
    act('/accounts/login',displayed&&!failedLegacy?{id:displayed.id}:{});
  };
  get('account-guide-retry').onclick=()=>{
    const task=snapshot&&snapshot.task||{};
    if(task.code==='page_failed')act('/accounts/rebuild',{id:task.account});
    else act('/accounts/sync',{id:task.account,mode:'resume'});
  };
  get('account-cancel').onclick=get('account-guide-cancel').onclick=()=>act('/accounts/cancel');
  get('account-guide-later').onclick=()=>{get('account-guide').hidden=true;};
  get('account-guide-enter').onclick=()=>{const id=guideAccount();get('account-guide').hidden=true;if(id)act('/accounts/switch',{id});};
  // Managed pages route update buttons through the same global task lock.
  updBtn.onclick=()=>scan('incremental');
  updFullBtn.onclick=()=>scan('full');
  const poll=async()=>{try{if(!pending)paint(await api('/accounts'));}catch(error){if(!pending){message(error.message,'failed');setSyncStatus('error','账号服务连接失败');}} };
  poll();setInterval(poll,1500);
}
queueMicrotask(initAccounts);
