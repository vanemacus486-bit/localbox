
const DATA = __DATA__;                        // {fav:[...], hot:[...], like:[...], bin:[...]}
const BATCH_META = __BATCHES__;               // {fav:[{name,ids}...], hot:[...], like:[...], bin:[...]}
// 分类（2026-10-25）：只有一栏、自动挑；标签名和"怎么挑的"都由脚本给，页面不写死规则。
const CAT_META = __CATS__;                    // {hot:{label, hint, terms:[...]}}
const CAT_KEYS = Object.keys(CAT_META);       // ['hot'] 或 ['hot','dance_only',...]
// 收藏夹只剩一个（2026-12-13 用户拍板）：常量必须放在所有使用者之前
// 2026-12-13 用户拍板：收藏夹只保留**一个**「一条收藏夹」，不再分格子。
// 老数据（version 1 的多夹子）在读取时合并成一份，同一作品只留一条。
const CLIP_ID = 'one';
const CLIP_NAME = '一条收藏夹';
function clipFolder(){ return {id: CLIP_ID, name: CLIP_NAME, order: 0, createdAt: 0}; }
const TABS = ['fav','hot','like','bin','follow','recent','clips']; // 1-5 保留原有数字键，6 = 最近播放，7 = 收藏夹
// 账号服务以当前页面的账号为准。旧无账号页面继续使用浏览器存储。
const personalAccount = window.BRIDGE_ACCOUNT?.managed && window.BRIDGE_ACCOUNT.id
  ? {...window.BRIDGE_ACCOUNT} : null;
let personalData = {};
let personalRevision;
let personalReady = false;
let personalLoading = false;
let personalNeedsMigration = false;
let personalCanMigrate = true;
let personalConflict = false;
let personalSaveFailed = false;
let personalAction = '';
const personalActionLabel = {backup: '正在备份…', restore: '正在恢复…', switch: '正在切换账号…'};
const personalErrorLabel = {
  revision_conflict: '其他窗口已保存更改。重试会读取最新版本，再保存本窗口的操作。',
  backup_not_found: '找不到该备份文件。',
  invalid_backup_path: '备份文件路径无效。',
  invalid_backup: '文件不是有效的 Local Box 备份。',
  backup_account_mismatch: '备份属于其他账号。',
  unknown_account: '此页面尚未登记账号。',
  local_busy: '本地资料库正在处理其他任务，请稍后重试。'
};
let personalError = '';
let personalResult = '';
let personalTimer;
let personalSaving;
const personalPending = [];
const personalSettings = {
  'bridge.theme': 'theme', 'bridge.cols': 'columns', 'bridge.setwide': 'settingsWide',
  'bridge.sidebar.collapsed': 'sidebarCollapsed', 'bridge.vol': 'volume', 'bridge.rot.per': 'rotation'
};
function personalObject(value){ return value !== null && typeof value === 'object' && !Array.isArray(value); }
function personalDirty(){ return personalNeedsMigration || personalPending.length > 0; }
function personalOwner(){
  const current = window.BRIDGE_ACCOUNT;
  return current?.managed && current.id === personalAccount.id && current.managerToken === personalAccount.managerToken;
}
async function personalRequest(action, body = {}){
  if (!personalOwner()) throw new Error('页面账号已变化，请重新进入资料库。');
  if (window.bridgeServicesReady) await window.bridgeServicesReady();
  if (!personalOwner()) throw new Error('页面账号已变化，请重新进入资料库。');
  const response = await fetch('http://127.0.0.1:' + (personalAccount.managerPort || 9022) + '/personal/' + action, {
    method: 'POST',
    headers: {'X-Bridge-Token': personalAccount.managerToken, 'Content-Type': 'application/json'},
    body: JSON.stringify({...body, account: personalAccount.id}),
    signal: AbortSignal.timeout(15000)
  });
  const result = response.status === 204 ? {} : await response.json().catch(() => null);
  if (!personalOwner()) throw new Error('页面账号已变化，请重新进入资料库。');
  if (!response.ok || !personalObject(result) || (action === 'load' ? result.ok !== true : result.ok === false)) {
    const code = result?.error;
    const message = Object.hasOwn(personalErrorLabel, code) ? personalErrorLabel[code] : result?.message || code;
    const error = new Error(message || '账号服务请求失败（' + response.status + '）');
    error.code = code;
    error.conflict = code === 'revision_conflict' || response.status === 412 ||
      (response.status === 409 && (!code || Object.hasOwn(result, 'revision')));
    throw error;
  }
  return result;
}
function personalFailure(label, error){
  personalError = label + '：' + (error.message || String(error));
  paintPersonalStatus();
  toast(personalError, {ms: 10000});
}
function personalEditAllowed(){
  if (!personalAccount) return true;
  if (personalReady && !personalAction && personalOwner()) return true;
  toast(personalError || (personalAction ? '请等待个人数据操作完成。' : '个人数据尚未载入，请稍后重试。'));
  return false;
}
function queuePersonal(change){
  if (!personalOwner() || personalAction === 'restore' || personalAction === 'switch') return;
  personalPending.push(change);
  personalData = change(personalData);
  if (personalReady && !personalConflict && !personalSaveFailed && !personalSaving) {
    clearTimeout(personalTimer);
    personalTimer = setTimeout(flushPersonal, 350);
  }
  paintPersonalStatus();
}
function changePersonalField(key, update){
  queuePersonal(data => ({...data, [key]: update(data[key])}));
}
function readPersonalSetting(key){
  if (!personalAccount) return localStorage.getItem(key);
  const value = personalData.settings?.[personalSettings[key]];
  if (value == null) return null;
  return key === 'bridge.theme' ? value : typeof value === 'boolean' ? String(Number(value)) : JSON.stringify(value);
}
function writePersonalSetting(key, value){
  if (!personalAccount) {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
    return;
  }
  const stored = value == null || key === 'bridge.theme' ? value : JSON.parse(value);
  const field = personalSettings[key];
  changePersonalField('settings', settings => ({...settings, [field]: stored}));
}
async function flushPersonal(){
  if (!personalAccount || !personalDirty()) return true;
  if (!personalReady || personalConflict || !personalOwner()) return false;
  if (personalSaving) return personalSaving;
  clearTimeout(personalTimer);
  personalSaving = (async () => {
    try {
      while (personalDirty()) {
        const count = personalPending.length;
        const result = await personalRequest('save', {data: personalData, revision: personalRevision});
        if (result.revision == null) throw new Error('账号服务未返回保存版本。');
        personalRevision = result.revision;
        personalPending.splice(0, count);
        personalNeedsMigration = false;
        personalCanMigrate = false;
      }
      personalSaveFailed = false;
      personalError = '';
      return true;
    } catch (error) {
      personalSaveFailed = true;
      personalConflict = !!error.conflict;
      personalFailure('个人数据未保存', error);
      return false;
    } finally {
      personalSaving = null;
      paintPersonalStatus();
    }
  })();
  return personalSaving;
}
const FOLLOW_KEY = 'bridge.following.v1';
function readFollowing(){
  try {
    const value = personalAccount ? personalData.following : JSON.parse(localStorage.getItem(FOLLOW_KEY) || '[]');
    return new Set(Array.isArray(value) ? value.filter(uid => typeof uid === 'string' && uid.trim()) : []);
  } catch(e){ return new Set(); }
}
let following = readFollowing();
DATA.follow = [];
// 用户自建数据在运行时按本页账号装载。
DATA.recent = [];
DATA.clips = [];
// 账号作用域前缀：非 legacy 账号的键挂在 bridge.account.<id>.* 下（legacy 用无前缀键）
function acctPref(id = window.BRIDGE_ACCOUNT?.id){
  return id && id !== 'legacy' ? 'bridge.account.' + id + '.' : '';
}
const followTab = document.createElement('button');
followTab.className = 'tab'; followTab.dataset.tab = 'follow';
followTab.title = '已关注作者的本地收藏和喜欢；不抓取新作品、不关联账号关注';
followTab.innerHTML = '关注<span id="n-follow">0</span>';
document.getElementById('tabs').appendChild(followTab);

// Reparent the original controls, including on pages generated before this layout.
// Keeping the same nodes preserves all existing listeners, counters and dialogs.
(function initLibrarySidebar(){
  const sidebar = document.createElement('aside');
  sidebar.id = 'librarySidebar';
  sidebar.className = 'library-sidebar';
  sidebar.setAttribute('aria-label', '资料库侧边栏');
  const icon = (paths) => '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + paths + '</svg>';
  const panelIcon = icon('<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16m6-12-3 4 3 4"/>');
  sidebar.innerHTML = '<div class="sidebar-top"><span class="sidebar-heading">资料库</span><div class="sidebar-tools"></div></div>' +
    '<div class="sidebar-updates" role="group" aria-label="更新资料库"></div>' +
    '<nav class="sidebar-nav" aria-label="资料库导航"></nav>' +
    '<div class="sidebar-divider" role="separator" aria-hidden="true"></div>' +
    '<div class="sidebar-cats" aria-label="分类"><div class="sidebar-cats-head"><span class="sidebar-cats-title">分类</span>' +
    '<button type="button" class="sidebar-cats-add" id="sidebarCatsAdd" title="新建分类（写入 categories.json，保存后自动重建）" aria-label="新建分类">＋</button></div>' +
    '<div class="sidebar-cats-inner" id="sidebarCatsInner"></div></div>' +
    '<div class="sidebar-bottom"></div>';
  const tools = sidebar.querySelector('.sidebar-tools');
  const searchButton = document.getElementById('searchBtn');
  tools.append(searchButton);
  searchButton.addEventListener('click', () => {
    if (matchMedia('(max-width: 760px)').matches) setCollapsed(true, false, false);
  });
  const close = document.createElement('button');
  close.id = 'sidebarClose'; close.type = 'button'; close.className = 'icon';
  close.title = '收起侧边栏'; close.setAttribute('aria-label', close.title);
  close.setAttribute('aria-controls', sidebar.id); close.innerHTML = panelIcon;
  tools.append(close);
  const updates = sidebar.querySelector('.sidebar-updates');
  const syncMenu = document.createElement('details');
  syncMenu.id = 'syncMenu'; syncMenu.className = 'sync-menu';
  syncMenu.innerHTML = '<summary id="syncToggle" aria-label="同步：状态待确认"><span>同步</span><span id="syncStatus" class="sync-status" data-state="warning" aria-hidden="true"></span><span class="sync-caret" aria-hidden="true">⌄</span></summary><div class="sync-options"></div>';
  updates.append(syncMenu);
  const syncOptions = syncMenu.querySelector('.sync-options');
  syncMenu.addEventListener('keydown', event => {
    if (event.key === 'Escape' && syncMenu.open){
      event.preventDefault(); event.stopImmediatePropagation(); syncMenu.open = false;
      document.getElementById('syncToggle').focus();
    }
  });
  syncOptions.addEventListener('click', event => {
    if (event.target.closest('button')) syncMenu.open = false;
  });
  [['upd','增量同步','只添加新喜欢与收藏'],['updfull','全量重扫','完整扫描喜欢与收藏']].forEach(([id,label,hint]) => {
    const button = document.getElementById(id);
    button.classList.add('sidebar-update');
    const text = document.createElement('span'); text.className = 'sidebar-update-copy';
    const title = document.createElement('strong'); title.textContent = label;
    const subtitle = document.createElement('small'); subtitle.textContent = hint;
    text.append(title, subtitle); button.append(text); syncOptions.append(button);
  });
  updates.append(document.getElementById('updbox'));
  // 先持引用再搬：append 进未挂载的 sidebar 之后，document.getElementById('tabs') 就找不到它了（BR-0031）
  const tabsBox = document.getElementById('tabs');
  sidebar.querySelector('.sidebar-nav').append(tabsBox);
  const icons = {
    fav:'<path d="M6 4h12v17l-6-4-6 4z"/>',
    hot:'<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    like:'<path d="M20.8 5.8a5.3 5.3 0 0 0-7.5 0L12 7.1l-1.3-1.3a5.3 5.3 0 0 0-7.5 7.5L12 22l8.8-8.7a5.3 5.3 0 0 0 0-7.5z" transform="translate(1 0) scale(.92)"/>',
    bin:'<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
    follow:'<circle cx="9" cy="8" r="4"/><path d="M2 21v-2a7 7 0 0 1 14 0v2m2-15a4 4 0 0 1 0 8m1 3a5 5 0 0 1 3 4"/>',
    recent:'<circle cx="12" cy="12" r="8"/><path d="M12 8v4l2.8 1.7"/>',
    clips:'<path d="M3 7h6l2 2h10v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>'
  };
  sidebar.querySelectorAll('.tab').forEach(button => {
    const key = button.dataset.tab;
    if (key === 'bin' && button.firstChild.nodeType === Node.TEXT_NODE) button.firstChild.textContent = '回收';
    button.insertAdjacentHTML('afterbegin', icon(icons[key] || icons.hot));
  });
  // 最近播放 / 收藏夹：运行时追加（HTML 里没有，不进构建载荷），排在「关注」后面
  const mkTab = (key2, text, count, title) => {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'tab'; b.dataset.tab = key2; b.title = title;
    b.innerHTML = icon(icons[key2]) + text + '<span id="' + count + '">0</span>';
    tabsBox.appendChild(b);
  };
  mkTab('recent', '观看历史', 'n-recent', '按日期查看观看历史');
  mkTab('clips', CLIP_NAME, 'n-clips', '一条收藏夹：点一下收入，再点一下移出');
  // 「回收」移到底部（设置之上）：先持引用再移动（BR-0031），.tab 全局点击绑定挂在节点上，移动后仍生效
  const binTab = sidebar.querySelector('.tab[data-tab="bin"]');
  const bottomBox = sidebar.querySelector('.sidebar-bottom');
  bottomBox.append(binTab);
  // 窄屏点「回收」和点导航标签一样自动收起
  bottomBox.addEventListener('click', event => {
    if (event.target.closest('.tab') && matchMedia('(max-width: 760px)').matches) setCollapsed(true, false, true);
  });
  // 「分类」标题行右侧的 ＋：和顶部 #catAdd 共用同一入口（新建规则面板）
  const catsAdd = sidebar.querySelector('.sidebar-cats-add');
  if (catsAdd) catsAdd.addEventListener('click', () => openCatRule(null));
  const settings = document.getElementById('setopen');
  settings.classList.add('sidebar-settings');
  const settingsLabel = document.createElement('span'); settingsLabel.textContent = '设置';
  settings.append(settingsLabel);
  sidebar.querySelector('.sidebar-bottom').append(settings);
  const reopen = document.createElement('button');
  reopen.id = 'sidebarOpen'; reopen.type = 'button'; reopen.className = 'icon sidebar-open';
  reopen.title = '展开侧边栏'; reopen.setAttribute('aria-label', reopen.title);
  reopen.setAttribute('aria-controls', sidebar.id); reopen.innerHTML = panelIcon;
  const scrim = document.createElement('button');
  scrim.id = 'sidebarScrim'; scrim.type = 'button'; scrim.tabIndex = -1;
  scrim.setAttribute('aria-label', '收起侧边栏');
  document.body.prepend(sidebar, scrim);
  document.getElementById('bar').prepend(reopen);
  const bar = document.getElementById('bar');
  const heading = document.createElement('div'); heading.className = 'view-heading';
  heading.innerHTML = '<h1 id="viewTitle">收藏</h1>';
  bar.insertBefore(heading, bar.querySelector('.searchline'));
  // 搜索框常显，占原来「第 N 批」那个位置（原先要按 / 或点放大镜才出现，不显眼）。
  heading.append(document.getElementById('searchline'));
  // 位置胶囊从导航行挪到排序行右侧：排序在左、位置在右，同一排。
  placeWhere();
  const brand = bar.querySelector('.brand'); brand.setAttribute('aria-label', 'Local Box');
  if (!brand.querySelector('svg,img')) brand.insertAdjacentHTML('afterbegin', icon('<path d="M3 17 9 6l5 8 7-7v11H3z"/>'));
  brand.querySelector('h1').hidden = true;

  const key = 'bridge.sidebar.collapsed';
  function setCollapsed(collapsed, save, focus){
    document.documentElement.toggleAttribute('data-sidebar-collapsed', collapsed);
    sidebar.inert = collapsed;
    sidebar.setAttribute('aria-hidden', String(collapsed));
    reopen.setAttribute('aria-expanded', String(!collapsed));
    close.setAttribute('aria-expanded', String(!collapsed));
    if (save && !narrowLibrary.matches) { try { writePersonalSetting(key, collapsed ? '1' : '0'); } catch(e){ toast('侧栏偏好未保存。'); } }
    if (focus) (collapsed ? reopen : close).focus();
    window.dispatchEvent(new Event('resize'));
  }
  const narrowLibrary = matchMedia('(max-width: 760px)');
  function applySidebarPreference(){
    setCollapsed(narrowLibrary.matches || readPersonalSetting(key) === '1', false, false);
  }
  narrowLibrary.addEventListener('change', applySidebarPreference);
  try { applySidebarPreference(); } catch(e){ setCollapsed(false, false, false); }
  document.addEventListener('bridge:personal-loaded', applySidebarPreference);
  close.onclick = () => setCollapsed(true, !personalAccount || personalEditAllowed(), true);
  scrim.onclick = close.onclick;
  reopen.onclick = () => setCollapsed(false, !personalAccount || personalEditAllowed(), true);
  sidebar.querySelector('.sidebar-nav').addEventListener('click', event => {
    if (event.target.closest('.tab') && matchMedia('(max-width: 760px)').matches) setCollapsed(true, false, true);
  });
  // 分类区（下半段）同 .tab：移动端点分类后自动收起侧栏让出内容区
  sidebar.querySelector('.sidebar-cats').addEventListener('click', event => {
    if (event.target.closest('.cat-nav') && matchMedia('(max-width: 760px)').matches) setCollapsed(true, false, true);
  });
  sidebar.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); close.onclick(); }
  });
})();

// 位置胶囊（#where + 换批按钮）归到排序行右侧；排序行还不存在（旧生成页）时先留在标题区，
// 等 initSortBar 建好行再调用一次。移动的是原节点，ID 和监听都不变（BR-0031：先持有引用再移动）。
function placeWhere(){
  const where = document.querySelector('nav.sub > .where') || document.querySelector('.view-heading .where');
  const bar = document.getElementById('sortBar');
  if (!where || !bar || where.parentNode === bar) return;
  bar.append(where);
}

// Keep concise help in existing generated pages without replacing their shell or controls.
(function initConciseCopy(){
  const sections = [["外观",["切换后立即生效，自动记住选择。"]],["每行视频数",["<b>4 列</b>看细节，<b>8 列</b>快速浏览；「默认」随窗口调整。窄于 680px 时固定为 4 列。"]],["这一页",["切换标签会保留各自的浏览位置和筛选，手动刷新会重置。<b>主题、列数、音量和旋转记忆会保留。</b>"]],["播放方式",["点封面或标题即可<b>页内播放</b>。播放服务未连接时，使用抖音官方播放器。","官方播放器需点画面开始播放；快捷键失效时，点右侧信息栏或按 <kbd>Tab</kbd> 移回焦点。","点画面暂停或继续；进度、音量和换条在右栏。图集和实况会自动播放动图与配乐。","<b>顺序</b>：从新到旧，跨批次、季度和年份连续播放。<b>单条循环</b>：重复当前作品。搜索时仅播放筛选结果。","<b>漫游</b>：在当前库中随机播放，一轮内不重复。搜索时限于筛选结果；上一条返回刚看过的作品。","右栏可打开抖音原页或复制链接；点文案、标签可复制。"]],["放不出来的怎么办",["加载失败会尝试跳过，连续失败时暂停。可点<b>「重试这一条」</b>，或检查服务和登录状态。"]],["时间导航与批次",["按<b>年份 → 季度 → 批次</b>定位，顺序从新到旧。<b>1/4</b> 表示本季第 1 批，共 4 批。"]],["分类（<kbd>2</kbd>）",["按规则从<b>收藏与喜欢</b>筛选作品，不复制或移动原数据。支持搜索、播放和漫游。","按标签、关键词和权重评分，达到门槛即入选；命中排除词则不收录。卡片下方显示命中理由，点击可搜索。","点<b>「规则」</b>编辑，保存后自动重建；点<b>「＋ 标签」</b>新建分类。自建分类可删除，内置分类只能恢复默认规则。"]],["回收站（<kbd>4</kbd>）",["播放查询确认已删除或转私密的作品会自动归档，重建后从本地收藏与喜欢中移出。","<b>仅供查看，暂不支持恢复。</b>点卡片可打开抖音原页。"]],["更新库 / 全量重扫",["<b>更新库</b>：后台增量同步喜欢与收藏，只添加新内容。","<b>全量重扫</b>：完整扫描收藏，移出已取消的收藏；喜欢仍为增量。写库前自动备份，扫描不完整或数量异常时改为只增不减。","侧栏显示进度，完成后自动刷新；播放或查看设置时延后刷新。"]],["已移出（分类）",["点<b>「移出」</b>或按 <kbd>X</kbd> 移出单条；点<b>「移出作者」</b>批量移出当前分类中的作品。<b>收藏与喜欢不受影响。</b>可在下方恢复。"]]];
  document.querySelectorAll('#set .sec').forEach(section=>{
    const heading=section.querySelector('h3');
    const entry=heading&&sections.find(([label])=>heading.innerHTML===label);
    if(!entry)return;
    if(entry[0]==='更新库 / 全量重扫')section.id='account-update-help';
    const paragraphs=section.querySelectorAll(':scope > p:not([id])');
    entry[1].forEach((text,i)=>{if(paragraphs[i])paragraphs[i].innerHTML=text;});
  });
  const copies = [["「跟随系统」= 跟随 Windows 的浅色 / 深色设置，切换系统主题时页面会跟着变","跟随 Windows 主题自动切换"],["选过就记住：刷新、重建 Bridge.html 都还在；「默认」= 跟着窗口宽度","自动记住选择"],["把焦点卡<b>移出分类</b>（只有分类页有；写进 <code>douyin_data\\exclude.json</code>，重建后连计数一起消失）","移出当前分类；不影响收藏与喜欢"],["页内播放一张（<kbd>Shift</kbd>+<kbd>O</kbd> 去抖音原页）","页内播放；<kbd>Shift</kbd>+<kbd>O</kbd> 打开抖音原页"],["搜索标题、作者、标签（搜索时批导航暂停 —— 命中结果是跨批次的，先 <kbd>Esc</kbd> 清掉）","搜索标题、作者、标签；清除筛选后可换批"],["打开这个设置","打开设置"],["音量 +5% / −5%（右栏那根音量条会跟着动；官方播放器兜底时不可用，得在播放器里调）","音量 ±5%；官方播放器内需手动调整"],["静音开 / 关（再往上调音量会自动取消静音）","切换静音；增大音量会取消静音"],["暂停 / 继续 —— <b>点画面也行</b>（图集、实况：播 / 停当前这张的动图）","暂停 / 继续，也可<b>点画面</b>；图集控制当前动图"],["旋转画面 90°（横躺的素材转正）。转到合适角度后点右栏的 <b>⇲</b> 就<b>只记住这一条</b> —— 以后播它还是这个角度，其他视频不受影响；存在本地，重建页面 / 关掉浏览器都还在；再点一次取消","旋转画面 90°；点右栏<b>「记住旋转角度」</b>仅保存本条，再点取消"],["关弹层（全屏时先退全屏，不关弹层）","关闭播放并返回列表"],["全屏时按 <kbd>Esc</kbd> 先退出全屏。","全屏时按 <kbd>Esc</kbd> 返回列表。"],["显示名（页面上那个标签）","分类名称"],["key（英文小写，存进 categories.json）","分类标识（英文小写）"],["一句话说明（标签 hover 与这里顶部显示）","分类说明"],["强信号标签 tags · 命中一个就按下面「tags 分」加分（逗号或换行分隔）","标签 · 按「tags 分」计分，逗号或换行分隔"],["文案关键词 kw · 弱信号（只按「kw 分」加分，通常凑不够门槛）","文案关键词 · 按「kw 分」计分"],["排除词 neg · 命中任意一条直接不收","排除词 · 命中任一项即排除"],["删除这个标签","删除标签"],["搜索标题 / 作者 · Esc 关闭","搜索标题 / 作者"]];
  document.querySelectorAll('#set .note,#set .kv > span:not(.k),#catrule label > span').forEach(node=>{
    const entry=copies.find(([old])=>node.innerHTML===old);
    if(entry)node.innerHTML=entry[1];
  });
  const modals = {"modal":["更新喜欢与收藏？","后台增量同步<b>喜欢与收藏</b>，只添加新内容。侧栏显示进度，完成后自动刷新。"],"modal2":["全量重扫收藏？","<b>已取消的收藏会从本地库移出。</b>写库前自动备份；扫描不完整或数量异常时只增不减。<br>喜欢仍为增量同步。完成后自动刷新。"]};
  Object.entries(modals).forEach(([id,[title,body]])=>{
    const box=document.getElementById(id);
    if(!box)return;
    box.querySelector('h2').textContent=title;box.querySelector('p').innerHTML=body;
  });
  document.getElementById('search').placeholder='搜索标题 / 作者';
  document.getElementById('crdelete').textContent='删除标签';
})();

const CatLabel = (CAT_META.hot && CAT_META.hot.label) || '分类';
const LABEL = {fav:'收藏', hot:CatLabel, like:'喜欢', bin:'回收站', follow:'关注', recent:'观看历史', clips:CLIP_NAME};
// 分类子标签：当前显示的子分类 key（'hot' 或用户自定义的任意 key）
let catKey = CAT_KEYS[0] || 'hot';
const PROTOCOL = __PROTOCOL__;
const PROTOCOL_FULL = 'tiktokbridge:full';   // 全量重扫（update.ps1 -Full）

// Native desktop host supplies this bridge; browser/file mode keeps its protocol launcher.
function launchBridge(uri){
  const managed=window.BRIDGE_ACCOUNT&&window.BRIDGE_ACCOUNT.managed;
  if(managed&&(uri==='tiktokbridge:play'||uri==='tiktokbridge:rebuild')){
    bridgeAccountCommand(uri==='tiktokbridge:play'?'ensure':'rebuild').catch(error=>toast(error.message,{ms:10000}));
    return;
  }
  if (typeof window.bridgeDesktop === 'function') window.bridgeDesktop(uri);
  else location.href = uri;
}

// Window controls are activated only by the trusted native host.
(function initDesktopCaption(){
  if (typeof window.bridgeWindow !== 'function') return;
  document.documentElement.setAttribute('data-desktop', '');
  const actions = {windowMinimize:'minimize', windowMaximize:'maximize', windowClose:'close'};
  Object.keys(actions).forEach(id => document.getElementById(id).addEventListener('click', () => window.bridgeWindow(actions[id])));
  chrome.webview.addEventListener('message', event => {
    const state = event.data;
    if (!state || state.bridgeWindowState !== true) return;
    document.documentElement.toggleAttribute('data-maximized', !!state.maximized);
    const maximize = document.getElementById('windowMaximize');
    maximize.title = state.maximized ? '向下还原' : '最大化';
    maximize.setAttribute('aria-label', maximize.title);
  });
})();

const BUILD = __BUILD__;                      // 本页的构建序号（单调递增，跟 stamp.png 的尺寸对暗号）

const IDX = {}, BATCHES = {};
const ROAMB = {};             // Initialize before any following rebuild can invalidate it.
// 顶栏四标签 + 每个分类子标签 key 各建一套索引/批次（分类 tab 渲染时按 catKey 取）
for (const t of TABS.concat(CAT_KEYS)) {
  IDX[t] = IDX[t] || {};
  for (const d of (DATA[t] || [])) IDX[t][d.aweme_id] = d;
  BATCHES[t] = BATCHES[t] || (BATCH_META[t] || []).map(b => ({
    name: b.name, q: b.q, part: b.part, parts: b.parts, count: b.count,
    items: b.ids.map(i => IDX[t][i]).filter(Boolean)
  }));
}
// 四档快排：null（默认，=现状"当前一批"原序 + keyed-diff 快路，零行为变化，守回归闸）
//   'new' 最新＝全部季度按"新季在上"堆叠下滑；'old' 最早＝"老季在上"；
//   'hot' 最热＝跨全部季度按点赞降序平铺；'long' 最长＝跨全部季度按时长降序平铺。
// 只有点了档（非 null）才启用跨季/全局渲染；搜索态下整组禁用（命中跨批，排序无意义，同换批）。
const SORT_MODES = ['new','old','hot','long'];
const SORT_LABEL = {new:'最新', old:'最早', hot:'最热', long:'最长'};
// 分类子标签：每个分类 key 各记一套批次/焦点/搜索词
const CAT_ST = {};
for (const k of CAT_KEYS) CAT_ST[k] = {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null};
// 每个标签各记一套位置（批次/焦点/搜索词），切回时不丢
// 每个标签各记一套：批次 / 焦点 / 搜索词 / 搜索页 / 滚到哪（sy）。全在内存里，刷新即丢
const ST = {fav:{batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null},
            hot:CAT_ST[catKey] || {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null},
            like:{batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null}, bin:{batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null}};
ST.follow = {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null};
ST.recent = {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null};
ST.clips = {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null};
let tab = 'fav';
const SEARCH_CAP = 300;   // 命中上万条时一次渲染会卡死，只展示前 N 条

function esc(s){ return (s||'').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
// 文案拆段（播放层右栏用）：#后到空白/行尾 = 标签（跟抖音自己的分词口径一致），
// 剩下的纯正文 = 文案。标签去重保序。返回 {text, tags}。
function splitDesc(raw){
  const s = (raw || '').trim();
  if (!s) return {text:'', tags:[]};
  const tags = [];
  const text = s.replace(/#\S+/g, m => {
    const t = m.slice(1);
    if (t && !tags.includes(t)) tags.push(t);
    return m;
  }).replace(/#\S+/g, '').replace(/[ \t]{2,}/g, ' ').trim();
  return {text, tags};
}
// 复制文本：clipboard API 优先，起不来（老内核）退回 execCommand。返回 Promise<boolean>。
function copyText(t){
  const legacy = () => {
    const ta = document.createElement('textarea');
    ta.value = t; ta.style.cssText = 'position:fixed;left:-9999px;top:0';
    const focused = document.activeElement;
    (document.fullscreenElement || document.body).appendChild(ta); ta.select();
    let ok = false; try { ok = document.execCommand('copy'); } catch(e){}
    ta.remove();
    if (document.activeElement === document.body) focused?.focus({preventScroll:true});
    return ok;
  };
  if (navigator.clipboard && navigator.clipboard.writeText)
    return navigator.clipboard.writeText(t).then(() => true, () => legacy());
  return Promise.resolve(legacy());
}
// 文案块 / 标签行：整段文案可点复制，标签单个 chip 可点复制（点了变紫 + 闪一下），行尾 ⧉ 复制全部。
function setSideText(pt, pg, raw){
  const {text, tags} = splitDesc(raw);
  pt.style.display = text ? '' : 'none';
  pt.textContent = text || '';
  pt.classList.remove('copied');
  pt.title = text ? '点一下复制整段文案' : '';
  pg.innerHTML = '';
  if (tags.length) {
    pg.style.display = '';
    for (const t of tags) {
      const b = document.createElement('button');
      b.className = 'ptag'; b.textContent = '#' + t; b.title = '复制 #' + t;
      b.onclick = () => {
        copyText('#' + t).then(() => {
          b.classList.add('on');
          setTimeout(() => b.classList.remove('on'), 900);
        });
      };
      pg.appendChild(b);
    }
    const all = document.createElement('button');
    all.className = 'pcopy'; all.textContent = '⧉ 复制全部';
    all.title = '复制全部标签（空格隔开）';
    all.onclick = () => {
      copyText(tags.map(t => '#' + t).join(' ')).then(() => {
        all.textContent = '✓ 已复制';
        setTimeout(() => { all.textContent = '⧉ 复制全部'; }, 900);
      });
    };
    pg.appendChild(all);
  } else pg.style.display = 'none';
  pt.onclick = text ? () => {
    copyText(text).then(() => {
      pt.classList.add('copied');
      setTimeout(() => pt.classList.remove('copied'), 900);
    });
  } : null;
}
// 当前视图的「实际数据 key」：分类 tab 下是子分类 catKey，别的 tab 就是 tab 本身
// （在所有用到 viewKey() 的函数之前定义一次，函数体里引用的是同一个函数）
function viewKey(){ if (tab === 'hot') return catKey; if (tab === 'clips') return clipKey; return tab; }

function pool(){ const b = (BATCHES[viewKey()] || [])[ST[tab].batch]; return b ? b.items : []; }
const SEARCH_TEXT = new WeakMap();
function searchText(d){
  let cached = SEARCH_TEXT.get(d);
  if (!cached || cached.desc !== d.desc || cached.author !== d.author){
    cached = {desc:d.desc, author:d.author, text:[(d.desc || '').toLowerCase(), (d.author || '').toLowerCase()]};
    SEARCH_TEXT.set(d, cached);
  }
  return cached.text;
}
const DURATION_RANGES = {
  all: '全部', short: '<1分钟', medium: '1–5分钟', long: '5–15分钟', longest: '≥15分钟', unknown: '未知'
};
function durationValue(d){
  // Never infer milliseconds from the rounded display seconds or an absent value.
  const nonVideo = ['image','album','live','photo','图文','图集','实况'];
  if ([d.media_kind,d.kind,d.media_type].some(k => nonVideo.includes(String(k || '').toLowerCase()))
      || String(d.aweme_type) === '68' || (Array.isArray(d.images) && d.images.length)
      || (d.image_post_info && Array.isArray(d.image_post_info.images) && d.image_post_info.images.length)
      || d.is_live === true || d.is_live_photo === true || d.is_image === true) return null;
  const ms = d.duration_ms;
  return typeof ms === 'number' && Number.isFinite(ms) && ms > 0 ? ms : null;
}
function durationMatches(d, range){
  if (range === 'all') return true;
  const ms = durationValue(d);
  if (range === 'unknown') return ms === null;
  if (ms === null) return false;
  if (range === 'short') return ms < 60000;
  if (range === 'medium') return ms >= 60000 && ms < 300000;
  if (range === 'long') return ms >= 300000 && ms < 900000;
  return range === 'longest' && ms >= 900000;
}
let searchHitsCache = null;
function hitAll(q){
  const state = ST[tab], duration = state.duration || 'all';
  const filters = LibrarySearch.settings(state), query = LibrarySearch.parse(q);
  const key = viewKey(), base = DATA[key] || [];
  if (!query.key && duration === 'all' && !LibrarySearch.active(filters)) return base;
  const watched = filters.watched ? watchedIds : null;
  const cached = searchHitsCache;
  if (cached && cached.key === key && cached.base === base && cached.q === query.key
      && cached.duration === duration && cached.filters === filters && cached.watched === watched) return cached.hits;
  const hits = LibrarySearch.matchRows(base, query, filters, watched, d => durationMatches(d, duration), searchText);
  searchHitsCache = {key, base, q:query.key, duration, filters, watched, hits};
  return hits;
}
function visible(matches){
  const q = ST[tab].q;
  if (!searching()) return pool();
  const hits = matches || hitAll(q), pg = ST[tab].spage;
  if (pg * SEARCH_CAP >= hits.length) ST[tab].spage = Math.max(0, Math.ceil(hits.length / SEARCH_CAP) - 1);
  const p = ST[tab].spage * SEARCH_CAP;
  return hits.slice(p, p + SEARCH_CAP);
}
function clearSearch(){
  cancelSearchRender();
  ST[tab].q = ''; ST[tab].spage = 0;
  document.getElementById('search').value = '';
  const c = document.getElementById('sclr'); if (c) c.hidden = true;
  focusFirst();
  invalidateFilterPlayback();
}
function hi(s, q){ return LibrarySearch.highlight(s, q, esc); }
// ---------------- 页内播放层（2026-10-10）----------------
// 点封面 / 标题 / 按 O：不再跳抖音，直接在本地页里用**官方开放平台播放器**播
// （open.douyin.com/player/video?vid=<id>，实测无 X-Frame-Options、可 iframe 嵌入）。
// iframe 的 sandbox 故意不给 allow-top-navigation / allow-popups：播放器自带的
// "去观看" 点不到本地页，也不会弹新窗口 —— 真要去抖音只有弹层里的「在抖音打开 ↗」。
// 只用这一条 iframe 通道，不下载视频、不起本地服务、不写任何文件。
function playerURL(id){ return 'https://open.douyin.com/player/video?vid=' + id + '&autoplay=1'; }
function fmtDur(sec){ const s = Math.max(0, Math.round(sec || 0));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); }
function openDouyin(id){ const d = itemOf(id); if (d) window.open(d.url, '_blank', 'noopener'); }
let playId = null;
const playBox = document.getElementById('play');
// 贯通视图的播放池 = 当前视图全部批次按展示顺序拼起来（页面上就是这一条长河）。
// 按「批次 items 数组的身份」缓存：移出 / 重建会换掉数组，缓存自然失效（BR-0007）。
let feedListCache = null;
function feedList(){
  const bs = BATCHES[viewKey()] || [];
  const c = feedListCache;
  if (c && c.key === viewKey() && c.refs.length === bs.length && c.refs.every((r, i) => r === bs[i].items)) return c.list;
  const list = bs.flatMap(b => b.items);
  feedListCache = {key: viewKey(), refs: bs.map(b => b.items), list};
  return list;
}
function feedBatchOf(id){
  const bs = BATCHES[viewKey()] || [];
  for (let i = 0; i < bs.length; i++) if (bs[i].items.some(d => d.aweme_id === id)) return i;
  return ST[tab].batch;
}
var organizeQueue = null;
function openLibraryQueue(id, rows, title){
  const origin = ST[tab];
  const before = {focus:origin.focus,seen:roamSeen,hist:roamHist,next:roamNext,round:roamRound,played:roamPlayed};
  organizeQueue = {rows, title};
  roamSeen = new Set(); roamHist = []; roamNext = null; roamRound = 1; roamPlayed = 0;
  document.addEventListener('bridge:playclose', () => {
    organizeQueue = null;
    origin.focus = before.focus;
    roamSeen = before.seen; roamHist = before.hist; roamNext = before.next;
    roamRound = before.round; roamPlayed = before.played;
  }, {once:true});
  openPlay(id, true);
}
function playList(){
  if (organizeQueue && !authorMode) return organizeQueue.rows;
  if (authorMode) return authorMode.list;        // 作者模式：池子 = 这个人的全部库内作品
  if (stackActive()) return stackList(ST[tab].sort);   // 全局快排：播放顺序 = 快排顺序（跨季度自然续走）
  if (feedActive()) return feedList();            // 贯通视图：播放顺序 = 页面从上到下的顺序
  return searching() ? hitAll(ST[tab].q) : pool();  // Playback spans every result page.
}
function searching(){
  const state = ST[tab];
  return !!state.q.trim() || (state.duration || 'all') !== 'all'
    || (!!state.advancedSearch && LibrarySearch.active(state.advancedSearch));
}
function invalidateFilterPlayback(){
  roamNext = null;
  // Preserve the current video and this item's album/live resources.
  clearPreload(true);
  if (playId) ensurePreload(playId);
}
function refreshSearchFilters(){
  cancelSearchRender();
  ST[tab].spage = 0;
  focusFirst(); closePos(); render();
  invalidateFilterPlayback();
  if (searching()) window.scrollTo({top:0});
}
function setDuration(range){
  if (!Object.prototype.hasOwnProperty.call(DURATION_RANGES, range) || ST[tab].duration === range) return;
  const menu = document.getElementById('durationMenu');
  if (menu.contains(document.activeElement) || document.activeElement?.id === 'durationClear')
    menu.querySelector('summary').focus({preventScroll:true});
  menu.open = false;
  ST[tab].duration = range;
  refreshSearchFilters();
}
function setAdvancedSearch(patch, resetDuration){
  const state = ST[tab], previous = LibrarySearch.settings(state);
  if (resetDuration) state.duration = 'all';
  else if (Object.keys(patch).every(key => patch[key] === previous[key])) return;
  state.advancedSearch = {...previous, ...patch};
  refreshSearchFilters();
}
function playable(d){ return d && !badIds.has(d.aweme_id) && !isSoftBad(d.aweme_id); }    // 已标记放不出来的，一律跳过

// ---------------- 作者模式（2026-11-06）----------------
// 点播放层右栏的作者行 → 播放池临时换成「同一个 author_uid 的全部库内作品」，再点一下 / Esc 退回。
// 三个不变量（docs/adr/0001、0002）：
//   ① 认身份用 author_uid，名字只做显示（同名多 uid 会被正确拆开：精确名字比 uid 少 125 个作者）；
//   ② 作者池天生跨批 → 不接「下一批」，网格/批次原地不动，全程只读（不写任何账本）；
//   ③ 进来压一份快照，出去时连播完模式、焦点、漫游抽过的路径一起还原。
var authorMode = null;        // 用 var 不用 let：playList() 等函数在它之前定义，var 提升成 undefined 才不踩 TDZ
const AUTH_CACHE = {};        // uid -> {name, list, byId}：切来切去不重建
const ANYIDX = {};            // 全库 id -> 条目：作者池横跨收藏/喜欢，取条目不能只看 IDX[tab]
for (const _at of ['fav', 'like', 'hot', 'bin'])
  for (const _ad of (DATA[_at] || [])) if (!ANYIDX[_ad.aweme_id]) ANYIDX[_ad.aweme_id] = _ad;
function itemOf(id){ return (authorMode && authorMode.byId[id]) || IDX[viewKey()][id] || ANYIDX[id]; }
function authKey(d){ return (d && d.author_uid) ? String(d.author_uid) : ''; }
function authorPool(uid){
  if (AUTH_CACHE[uid]) return AUTH_CACHE[uid];
  const byId = {};
  for (const t of ['like', 'fav']) for (const d of (DATA[t] || [])) {
    if (authKey(d) !== uid) continue;
    if (byId[d.aweme_id]) continue;          // 同一条两边都有：按喜欢那条走（不标来源，ADR 0002 决策 4）
    byId[d.aweme_id] = d;
  }
  const list = Object.keys(byId).map(k => byId[k])
    .sort((a, b) => String(b.publish || '').localeCompare(String(a.publish || '')));
  // 显示名 = 最近发布的那条的 author（"这个人现在叫什么"），不是曾用名清单
  return (AUTH_CACHE[uid] = {name: (list[0] && list[0].author) || '', list: list, byId: byId});
}
// Derived view only: the account ledgers remain untouched; identity is always UID.
function rebuildFollowing(){
  const state = ST.follow;
  const snap = tab === 'follow' && authorMode ? authorMode.snap : null;
  const playing = tab === 'follow' && (snap ? snap.playId : playId);
  const anchor = IDX.follow[playing] ? playing : (snap ? snap.focus : state.focus);
  const oldIds = (BATCHES.follow || []).flatMap(b => b.items.map(d => d.aweme_id));
  const oldPosition = oldIds.indexOf(anchor);
  const byId = Object.create(null);
  for (const source of ['like','fav']) for (const d of (DATA[source] || []))
    if (following.has(authKey(d)) && !byId[d.aweme_id]) byId[d.aweme_id] = d;
  const rows = Object.values(byId).sort((a,b) =>
    String(b.publish || b.create_time || '').localeCompare(String(a.publish || a.create_time || ''))
    || String(b.aweme_id).localeCompare(String(a.aweme_id)));
  DATA.follow = rows; IDX.follow = byId;
  const groups = new Map();
  for (const d of rows){
    const q = d.q || d.win || '时间未知';
    if (!groups.has(q)) groups.set(q, []);
    groups.get(q).push(d);
  }
  BATCHES.follow = [];
  const quarters = [...groups.keys()].sort((a,b) =>
    (a === '时间未知') - (b === '时间未知') || b.localeCompare(a));
  for (const q of quarters){
    const items = groups.get(q);
    const parts = Math.ceil(items.length / 600);
    for (let i = 0; i < parts; i++){
      const chunk = items.slice(i * 600, (i + 1) * 600);
      BATCHES.follow.push({name:q, q, part:i+1, parts, count:chunk.length, items:chunk});
    }
  }
  BATCH_META.follow = BATCHES.follow.map(b => ({...b, ids:b.items.map(d => d.aweme_id)}));
  delete ROAMB.follow; // Rebuilt positions invalidate even a previously populated roam index.
  // Retain the playing/focused item. If removed, prefer its next surviving
  // successor in the old feed, then its closest predecessor, then the first item.
  let focus = byId[anchor] ? anchor : null;
  if (!focus && oldPosition >= 0){
    focus = oldIds.slice(oldPosition + 1).find(id => byId[id])
      || oldIds.slice(0, oldPosition).reverse().find(id => byId[id]);
  }
  if (!focus) focus = BATCHES.follow[0]?.items[0]?.aweme_id || null;
  state.focus = focus;
  const batch = BATCHES.follow.findIndex(b => b.items.some(d => d.aweme_id === focus));
  state.batch = batch < 0 ? 0 : batch;
  if (snap){ snap.batch = state.batch; snap.focus = focus; }
}
function followButton(uid){
  const on = following.has(uid);
  return '<button type="button" class="ghost follow-author" style="flex:none;max-width:100%;box-sizing:border-box;overflow:hidden;text-overflow:ellipsis;padding:2px 5px;font-size:11px;white-space:nowrap" data-action="follow" data-uid="' + esc(uid) +
    '" aria-pressed="' + on + '"' + (uid ? '' : ' disabled') +
    ' title="' + (uid ? '仅关注本地库作者，不同步抖音账号、不抓取新作品' : '缺少稳定作者 UID，无法关注') + '">' +
    (on ? '已关注 · 取消' : '＋ 关注') + '</button>';
}
function paintFollowButton(d){
  let box = document.getElementById('plfollow');
  if (!box){
    box = document.createElement('div'); box.id = 'plfollow';
    document.getElementById('plmeta').insertAdjacentElement('afterend', box);
    box.onclick = e => { const b = e.target.closest('[data-action="follow"]'); if (b) toggleFollowing(b.dataset.uid); };
  }
  box.innerHTML = followButton(authorMode ? authorMode.uid : authKey(d || itemOf(playId)));
}
function updateFollowing(){
  rebuildFollowing();
  if (tab === 'follow'){
    // Old random history and preload slots must not reintroduce an unfollowed author.
    if (!authorMode){ roamSeen = new Set(); roamHist = []; roamNext = null; }
    else { authorMode.snap.roam = {seen:new Set(), hist:[], next:null, round:1, played:0}; }
    invalidateFilterPlayback();
  }
  paintCounts(); render();
  if (playId) paintFollowButton(itemOf(playId));
}
function toggleFollowing(uid){
  if (!uid || !personalEditAllowed()) return;
  const next = readFollowing();
  const add = !next.has(uid);
  if (add) next.add(uid); else next.delete(uid);
  try {
    if (personalAccount) changePersonalField('following', value => {
      const ids = Array.isArray(value) ? value.filter(id => id !== uid) : [];
      return add ? [...ids, uid] : ids;
    });
    else localStorage.setItem(FOLLOW_KEY, JSON.stringify([...next]));
  }
  catch(e){ toast('关注未保存，请检查本地存储权限。'); return; }
  following = next; updateFollowing();
}
window.addEventListener('storage', e => {
  const physicalKey = (window.BRIDGE_ACCOUNT && window.BRIDGE_ACCOUNT.id !== 'legacy') ? 'bridge.account.' + window.BRIDGE_ACCOUNT.id + '.' + FOLLOW_KEY : FOLLOW_KEY;
  if (personalAccount || (e.key !== physicalKey && e.key !== null)) return;
  following = readFollowing(); updateFollowing();
});
// 用户自建数据仍按作品 ID 与资料库连接，失效作品保留占位。
const RECENT_KEY = 'bridge.recent';
const CLIPS_KEY = 'bridge.clips';
function recentKey(){ return acctPref() + RECENT_KEY; }
function clipsKey(){ return acctPref() + CLIPS_KEY; }
function historyDay(t){
  const d = new Date(t * 1000);
  if (!(t > 0) || !Number.isFinite(+d)) return '时间未知';
  return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, '0')).join('-');
}
function normalizeHistory(raw){
  const days = new Map();
  const out = [];
  const entries = Array.isArray(raw) ? raw.filter(e => e && typeof e.id === 'string' && e.id) : [];
  entries.sort((a, b) => (Number(b.t) || 0) - (Number(a.t) || 0));
  for (const e of entries){
    const t = Number(e.t) || 0, day = historyDay(t);
    if (!days.has(day)) days.set(day, new Set());
    const seen = days.get(day);
    if (seen.has(e.id)) continue;
    seen.add(e.id);
    out.push({id: e.id, t});
  }
  return out;
}
function readRecent(){
  if (personalAccount) return normalizeHistory(personalData.history);
  try { return normalizeHistory(JSON.parse(localStorage.getItem(recentKey()) || '[]')); }
  catch(e){ return []; }
}
function editHistory(update){
  if (personalAccount) changePersonalField('history', value => update(Array.isArray(value) ? value : []));
  else {
    try { localStorage.setItem(recentKey(), JSON.stringify(update(readRecent()))); }
    catch(e){ toast('观看历史未保存，请检查本地存储。'); return; }
  }
  updateRecent();
}
let recent = readRecent();
let watchedIds = new Set(recent.map(entry => entry.id));
let recentDays = new Map();
let recentDay;
function recordRecent(id){
  if (!id) return;
  const entry = {id: String(id), t: Math.floor(Date.now() / 1000)};
  const day = historyDay(entry.t);
  editHistory(list => {
    if (list.some(e => e.id === entry.id && historyDay(e.t) === day && e.t > entry.t)) return list;
    return [entry, ...list.filter(e => e.id !== entry.id || historyDay(e.t) !== day)];
  });
}
function normalizeClips(raw){
  const seen = new Set(), items = [];
  for (const it of (raw && Array.isArray(raw.items) ? raw.items : [])){
    if (!it || typeof it.vid !== 'string' || !it.vid || seen.has(it.vid)) continue;
    seen.add(it.vid);
    items.push({vid: it.vid, folderId: CLIP_ID, addedAt: Number(it.addedAt) || 0});
  }
  return {version: 2, folders: [clipFolder()], items};
}
function readClips(){
  if (personalAccount) return normalizeClips(personalData.clips);
  try { return normalizeClips(JSON.parse(localStorage.getItem(clipsKey()) || 'null')); }
  catch(e){ return normalizeClips(null); }
}
function saveClips(value = clips){
  try { localStorage.setItem(clipsKey(), JSON.stringify(value)); return true; }
  catch(e){ toast('收藏夹未保存，请检查本地存储。'); return false; }
}
function editClips(vid, entry){
  const update = value => {
    const next = normalizeClips(value);
    next.items = next.items.filter(it => it.vid !== vid);
    if (entry) next.items.unshift(entry);
    return next;
  };
  if (personalAccount) changePersonalField('clips', update);
  else if (!saveClips(update(readClips()))) return false;
  rebuildClips(); paintCounts(); paintClipState();
  if (tab === 'clips') render();
  return true;
}
let clips = readClips();
const clipKey = CLIP_ID;         // 只有一个夹子，固定指向「一条收藏夹」
let CLIP_FOLDERS = [];          // rebuildClips 后当前夹子清单（按 order 排好）
function clipsFolderList(){
  return clips.folders.slice().sort((a, b) => (a.order - b.order) || (a.createdAt - b.createdAt));
}
function clipsInFolder(fid){ return clips.items.filter(it => it.folderId === fid); }
function clipHas(vid, fid){ return clips.items.some(it => it.vid === vid && it.folderId === fid); }
function removeClipItem(vid, fid){
  if (clipHas(vid, fid) && personalEditAllowed()) editClips(vid, null);
}
function removeRecentEntry(id){
  if (!personalEditAllowed()) return;
  const day = recentDay;
  editHistory(list => list.filter(e => e.id !== id || historyDay(e.t) !== day));
}
// 一条收藏夹：点一下加入、再点一下移出，不做任何「挑格子」的选择
function inOneClip(vid){ return clipHas(vid, CLIP_ID); }
function clipToggle(vid){
  if (!vid || !resolveRow(vid)) return false;
  const had = inOneClip(vid);
  if (!personalEditAllowed() || !editClips(vid, had ? null : {
    vid, folderId: CLIP_ID, addedAt: Math.floor(Date.now() / 1000)
  })) return had;
  if (!personalAccount) toast(had ? '已从' + CLIP_NAME + '移出' : '已加入' + CLIP_NAME, {ms: 1600});
  return !had;
}
// 播放器里的收藏按钮跟着当前这条变：已收藏 = 实心 + 按下态
function paintClipState(){
  const btn = document.getElementById('plfavorite');
  const wide = document.getElementById('plclips');
  const on = !!playId && inOneClip(playId);
  if (btn){
    btn.setAttribute('aria-pressed', String(on));
    btn.title = on ? '从' + CLIP_NAME + '移出' : '加入' + CLIP_NAME;
    btn.setAttribute('aria-label', btn.title);
    btn.classList.toggle('on', on);
  }
  if (wide) wide.textContent = on ? '从' + CLIP_NAME + '移出' : '加入' + CLIP_NAME;
}
// ── 收藏夹 tab 的 UI：总览列夹子（新建/重命名/删除/排序），点进夹子看网格。全部走 #grid 事件委托，热换不重绑。
// 只有一个夹子：切到「一条收藏夹」就是全部内容，没有「进夹子/回总览」这一步
function enterClipFolder(){
  if (tab !== 'clips') setTab('clips', false);
  else render();
}
function clipFolderDead(fid){ return (DATA[fid] || []).filter(r => r.dead).length; }
function paintClipFolderHead(f){
  const wrap = document.getElementById('wrap');
  let head = document.getElementById('clipHead');
  if (tab !== 'clips' || !f){
    if (head && head.parentNode === wrap) head.remove();
    return;
  }
  if (!head){
    head = document.createElement('div');
    head.id = 'clipHead';
    head.className = 'clip-head';
    wrap.insertBefore(head, wrap.firstChild);
  }
  const n = clipsInFolder(f.id).length, dead = clipFolderDead(f.id);
  head.innerHTML = '<b class="clip-name">' + esc(f.name) + '</b>' +
    '<span class="clip-meta">' + n + ' 条' + (dead ? ' · <i>' + dead + ' 条失效</i>' : '') + '</span>';
}
// id → 库内行；解析不到 = 失效（被回收 / 库已删），保留占位不静默清理
function resolveRow(id){
  return (IDX.fav && IDX.fav[id]) || (IDX.like && IDX.like[id]) || (IDX.bin && IDX.bin[id]) || ANYIDX[id] || null;
}
function deadRow(id){
  return {aweme_id: id, dead: true, desc: '', author: '', author_uid: '', dur: 0, digg: null, publish: '', q: ''};
}
function quarterOfTs(t){
  const d = new Date((Number(t) || 0) * 1000);
  if (!(Number(t) > 0) || isNaN(d.getTime())) return '';
  return String(d.getFullYear()) + 'Q' + (Math.floor(d.getMonth() / 3) + 1);
}
// 按季分组切批（同 follow）：新季在上、未知垫底、每 600 条一片
function quarterBatches(rows){
  const groups = new Map();
  for (const d of rows){
    const q = d.q || d.win || '时间未知';
    if (!groups.has(q)) groups.set(q, []);
    groups.get(q).push(d);
  }
  const out = [];
  const quarters = [...groups.keys()].sort((a, b) =>
    (a === '时间未知') - (b === '时间未知') || String(b).localeCompare(String(a)));
  for (const q of quarters){
    const items = groups.get(q);
    const parts = Math.ceil(items.length / 600);
    for (let i = 0; i < parts; i++){
      const chunk = items.slice(i * 600, (i + 1) * 600);
      out.push({name: q, q, part: i + 1, parts, count: chunk.length, items: chunk});
    }
  }
  return out;
}
// 热换/重建后把 focus/batch 按 id 锚点重定位（BR-0007/BR-0042：不用下标当键）
function reanchorState(state, batches, idxOf, oldBatches){
  const oldIds = (oldBatches || []).flatMap(b => b.items.map(d => d.aweme_id));
  let focus = idxOf[state.focus] ? state.focus : null;
  const oldPos = oldIds.indexOf(state.focus);
  if (!focus && oldPos >= 0)
    focus = oldIds.slice(oldPos + 1).find(id => idxOf[id]) || oldIds.slice(0, oldPos).reverse().find(id => idxOf[id]);
  if (!focus) focus = batches[0] && batches[0].items[0] ? batches[0].items[0].aweme_id : null;
  state.focus = focus;
  const bi = batches.findIndex(b => b.items.some(d => d.aweme_id === focus));
  state.batch = bi < 0 ? 0 : bi;
}
function rebuildRecent(){
  recent = readRecent();
  const ids = new Set(recent.map(entry => entry.id));
  if (ids.size !== watchedIds.size || [...ids].some(id => !watchedIds.has(id))) watchedIds = ids;
  recentDays = new Map();
  for (const e of recent){
    const day = historyDay(e.t);
    if (!recentDays.has(day)) recentDays.set(day, []);
    recentDays.get(day).push(e);
  }
  if (!recentDays.has(recentDay)) recentDay = recentDays.keys().next().value;
  const old = BATCHES.recent || [];
  const rows = (recentDays.get(recentDay) || []).map(e => resolveRow(e.id) || deadRow(e.id));
  DATA.recent = rows;
  IDX.recent = Object.fromEntries(rows.map(r => [r.aweme_id, r]));
  BATCHES.recent = rows.length ? [{name: recentDay, q: recentDay, part: 1, parts: 1, count: rows.length, items: rows}] : [];
  BATCH_META.recent = BATCHES.recent.map(b => ({...b, ids: b.items.map(d => d.aweme_id)}));
  delete ROAMB.recent;
  reanchorState(ST.recent, BATCHES.recent, IDX.recent, old);
}
function rebuildClips(){
  clips = readClips();
  const folders = clipsFolderList();
  CLIP_FOLDERS = folders;
  const seen = new Set();
  DATA.clips = [];
  for (const f of folders){
    const old = BATCHES[f.id] || [];
    const rows = clipsInFolder(f.id).map(it => {
      const row = resolveRow(it.vid);
      if (row) return row;
      const d = deadRow(it.vid);
      d.q = quarterOfTs(it.addedAt) || '时间未知';
      return d;
    });
    DATA[f.id] = rows; IDX[f.id] = {};
    for (const r of rows){ IDX[f.id][r.aweme_id] = r; }
    BATCHES[f.id] = quarterBatches(rows);
    BATCH_META[f.id] = BATCHES[f.id].map(b => ({...b, ids: b.items.map(d => d.aweme_id)}));
    delete ROAMB[f.id];
    const st = ST[f.id] || (ST[f.id] = {batch: 0, focus: null, q: '', duration: 'all', spage: 0, sy: 0, sort: null});
    reanchorState(st, BATCHES[f.id], IDX[f.id], old);
    for (const r of rows)
      if (!r.dead && !seen.has(r.aweme_id)){ seen.add(r.aweme_id); DATA.clips.push(r); }
  }
  // 已删夹子的运行期键清掉，避免 applyPayload 第七步误碰
  for (const k of Object.keys(ST)) if (k.slice(0, 2) === 'f_' && !folders.some(f => f.id === k)) delete ST[k];
  for (const k of Object.keys(DATA)) if (k.slice(0, 2) === 'f_' && !folders.some(f => f.id === k)){
    delete DATA[k]; delete IDX[k]; delete BATCHES[k]; delete BATCH_META[k]; delete ROAMB[k];
  }
  BATCHES.clips = []; BATCH_META.clips = [];
  ST.clips = ST[CLIP_ID] || ST.clips;
}
function readLegacyPersonal(){
  const prefix = acctPref(personalAccount.id);
  // Storage 的命名属性直接读取原始键，避开旧账号脚本对 getItem 的自动加前缀。
  const read = (key, valid) => {
    const raw = localStorage[key];
    if (raw == null) return undefined;
    const invalid = () => new Error('旧个人数据格式异常（' + key + '），原记录已保留。');
    let value;
    try { value = key.endsWith('bridge.theme') ? raw : JSON.parse(raw); }
    catch (error) { throw invalid(); }
    if (!valid(value)) throw invalid();
    return value;
  };
  const scoped = (key, valid) => (prefix ? [prefix + prefix + key, prefix + key] : [key])
    .map(k => read(k, valid)).filter(value => value !== undefined);
  const history = scoped(RECENT_KEY, value => Array.isArray(value)
    && value.every(e => personalObject(e) && typeof e.id === 'string' && e.id));
  const clipLists = scoped(CLIPS_KEY, value => personalObject(value) && Array.isArray(value.items)
    && value.items.every(e => personalObject(e) && typeof e.vid === 'string' && e.vid));
  const data = {};
  if (history.length) data.history = normalizeHistory(history.flat());
  if (clipLists.length) data.clips = normalizeClips({items: clipLists.flatMap(value => value.items)});
  const followed = read(prefix + FOLLOW_KEY, value => Array.isArray(value) && value.every(uid => typeof uid === 'string'));
  if (followed !== undefined) data.following = followed;
  const settings = {};
  for (const [key, field] of Object.entries(personalSettings)){
    // 旧版的共享外观偏好只交给沿用无前缀存储的 legacy 页。
    if (prefix && ['theme', 'columns', 'settingsWide'].includes(field)) continue;
    const value = read(prefix + key, v => {
      if (field === 'theme') return ['light', 'dark', 'auto'].includes(v);
      if (field === 'rotation' || field === 'volume') return personalObject(v);
      return typeof v === 'number' || typeof v === 'boolean';
    });
    if (value !== undefined) settings[field] = value;
  }
  if (Object.keys(settings).length) data.settings = settings;
  return data;
}
async function loadPersonal(){
  if (!personalAccount || personalLoading) return false;
  personalLoading = true;
  personalReady = false;
  personalError = '';
  paintPersonalStatus();
  try {
    const result = await personalRequest('load');
    if (!personalOwner()) throw new Error('页面账号已变化，请重新进入资料库。');
    if (!Object.hasOwn(result, 'revision') || (result.data !== null && !personalObject(result.data)))
      throw new Error('账号服务返回的个人数据格式异常。');
    const migrated = result.data === null && personalCanMigrate ? readLegacyPersonal() : {};
    if (result.data !== null) personalCanMigrate = false;
    const base = result.data || migrated;
    personalData = personalPending.reduce((data, change) => change(data), base);
    personalRevision = result.revision;
    personalNeedsMigration = Object.keys(migrated).length > 0;
    personalConflict = false;
    personalSaveFailed = false;
    personalReady = true;
    applyPersonalData();
    return true;
  } catch (error) {
    personalReady = false;
    personalFailure('个人数据未载入', error);
    return false;
  } finally {
    personalLoading = false;
    paintPersonalStatus();
  }
}
function applyPersonalData(){
  const anchor = captureAnchor();
  const previousWatched = watchedIds;
  following = readFollowing();
  rebuildFollowing();
  rebuildRecent();
  rebuildClips();
  applyTheme(readTheme(), false);
  setCols(readCols(), false);
  setWide(readPersonalSetting(EXPAND_KEY) === '1', false);
  ({v: volLevel, m: volMuted} = loadVol());
  applyVolume();
  rotKeep = readRotKeep();
  if (playId) {
    if (!rotMap.has(playId)) playRot = rotKeepFor(playId);
    applyRot();
    paintRotKeep();
    paintFollowButton(itemOf(playId));
  }
  paintClipState();
  paintCounts();
  document.dispatchEvent(new Event('bridge:personal-loaded'));
  render();
  if (previousWatched !== watchedIds && LibrarySearch.settings(ST[tab]).watched) invalidateFilterPlayback();
  restoreAnchor(anchor);
}
function paintRecentControls(){
  const toolbar = document.getElementById('recentControls');
  toolbar.hidden = tab !== 'recent';
  if (toolbar.hidden) return;
  const select = document.getElementById('recentDate');
  const days = [...recentDays.keys()];
  if (JSON.stringify(days) !== select.dataset.days){
    select.dataset.days = JSON.stringify(days);
    select.replaceChildren(...days.map(day => new Option(day, day)));
  }
  select.value = recentDay || '';
  select.disabled = !days.length;
  document.getElementById('recentClear').disabled = !recent.length;
}
function initRecentControls(){
  const toolbar = document.createElement('div');
  toolbar.id = 'recentControls'; toolbar.hidden = true;
  toolbar.innerHTML = '<label>观看日期 <select id="recentDate"></select></label><button type="button" id="recentClear" class="ghost">清空历史</button>';
  document.getElementById('wrap').prepend(toolbar);
  document.getElementById('recentDate').onchange = e => {
    recentDay = e.target.value;
    ST.recent.focus = null;
    ST.recent.spage = 0;
    ST.recent.sy = 0;
    updateRecent();
    window.scrollTo({top: 0});
  };
  document.getElementById('recentClear').onclick = () => {
    if (!recent.length || !personalEditAllowed()) return;
    ask3('清空观看历史？', '将删除本账号所有日期的观看记录。', '清空历史', () => {
      if (personalEditAllowed()) editHistory(() => []);
    });
  };
}
function updateRecent(){
  const previous = watchedIds;
  rebuildRecent();
  paintCounts();
  const watchFilterChanged = previous !== watchedIds && !!LibrarySearch.settings(ST[tab]).watched;
  if (tab === 'recent' || watchFilterChanged) render();
  if (watchFilterChanged) invalidateFilterPlayback();
}
function updateClips(){
  rebuildClips();
  paintCounts();
  if (tab === 'clips') render();
}
// 跨窗口同步：监听只绑一次（页面加载时），新建/更新 UI 全部走事件委托，热换不重绑
window.addEventListener('storage', e => {
  if (personalAccount) return;
  if (e.key === recentKey() || e.key === null) updateRecent();
  if (e.key === clipsKey() || e.key === null) { updateClips(); paintClipState(); }
});
// 收藏夹统一成「一条收藏夹」：没有挑格子的弹层，卡片右键 / 播放器按钮都是直接切换。
let clipPickEl = null;   // 只留清理钩子（历史遗留弹层会在这里被摘掉）
function closeClipPicker(){
  if (!clipPickEl) return;
  clipPickEl.remove();
  clipPickEl = null;
}
function paintAuthorRow(d){
  paintFollowButton(d);
  paintClipState();          // 收藏按钮跟着这一条走（换条/重开都要对）
  document.getElementById('plexc').hidden = (tab !== 'hot') || !!authorMode || !!organizeQueue;
  const el = document.getElementById('plmeta'); if (!el) return;
  el.setAttribute('aria-expanded', String(!!authorMode));
  if (authorMode){
    el.textContent = '← ' + (authorMode.name || '（无作者）') +
      (authorMode.empty ? '' : ' · ' + authorMode.list.length + ' 条') + ' · Esc 返回';
    el.classList.add('back');
    el.title = '点一下（或 Esc）：退回之前的模式';
  } else {
    const x = d || itemOf(playId) || {};
    el.textContent = (x.author || '') + ' · ♥ ' + (x.digg == null ? '-' : x.digg) +
      (x.dur ? ' · ' + fmtDur(x.dur) : '');
    el.classList.remove('back');
    el.title = '点一下：看 TA 在库里的所有作品';
  }
  if (authorMode) paintAuthorList();
}
function paintAuthorList(){
  const box = document.getElementById('pauth');
  if (!box || !authorMode) return;
  box.querySelectorAll('.arow').forEach(b => b.classList.toggle('on', b.dataset.id === playId));
  // 只滚列表自己：用 scrollIntoView 会连整个右栏一起滚，把上面的文案顶出可视区（2026-11-06 实测）
  const cur = box.querySelector('.arow.on');
  if (cur){
    const top = cur.offsetTop - box.offsetTop;
    box.scrollTop = Math.max(0, top - box.clientHeight / 2 + cur.offsetHeight / 2);
  }
}
function renderAuthorPanel(){
  const box = document.getElementById('pauth'); if (!box) return;
  if (!authorMode){ box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  if (authorMode.empty){
    // 只有 author_uid 缺失 / 对不上的老条目才会走到这儿。库里没有 sec_uid，拼不出主页 URL，
    // 所以去处是抖音搜索页（ADR 0002 决策 3）—— 名字要 encodeURIComponent（库里全是 emoji）。
    const nm = encodeURIComponent(authorMode.name || '');
    box.innerHTML = '<div class="anone">库里没有 TA 的作品' +
      (nm ? '<br><a href="https://www.douyin.com/search/' + nm +
            '?type=user" target="_blank" rel="noopener">去抖音看 TA ↗</a>' : '') + '</div>';
    return;
  }
  box.innerHTML = '<div class="ahead">TA 的作品 <b>' + authorMode.list.length + '</b> 条</div>' +
    authorMode.list.map(function(x, i){
      const ok = playable(x);
      return '<button class="arow" data-id="' + esc(x.aweme_id) + '"' + (ok ? '' : ' disabled') +
        ' title="' + esc(x.desc || '') + '">' +
        '<span class="n">' + (i + 1) + '</span>' +
        '<span class="t">' + esc((x.desc || '（无标题）').slice(0, 48)) + '</span>' +
        '<span class="c">' + (x.dur ? fmtDur(x.dur) : '图文') + '</span></button>';
    }).join('');
  box.querySelectorAll('.arow').forEach(b => b.onclick = function(ev){
    ev.stopPropagation();
    if (!b.dataset.id) return;
    gotoPlay({id: b.dataset.id, batch: ST[tab].batch});   // 批次给当前批：作者模式不切批
  });
  paintAuthorList();
}
function paintModeSeg(){
  document.querySelectorAll('#iMode button').forEach(function(b){
    b.setAttribute('aria-pressed', b.dataset.mode === playMode ? 'true' : 'false');
  });
}
function openAuthorMode(){
  const d = itemOf(playId); if (!d) return;
  const uid = authKey(d);
  const pool = uid ? authorPool(uid) : {name: (d.author || ''), list: [], byId: {}};
  authorMode = {
    uid: uid, name: pool.name || d.author || '',
    list: pool.list, byId: pool.byId, empty: !pool.list.length,
    snap: {batch: ST[tab].batch, q: ST[tab].q, focus: ST[tab].focus,
           playMode: playMode, playId: playId,
           roam: {seen: roamSeen, hist: roamHist.slice(), next: roamNext,
                  round: roamRound, played: roamPlayed}},
  };
  // 池子换了 → 漫游的「抽过 / 走过的路径」必须换新的一轮，否则作者池里全是"抽过"的 id，空转
  roamSeen = new Set(playId ? [playId] : []);
  roamHist = playId ? [playId] : [];
  roamNext = null; roamRound = 1; roamPlayed = 0;
  clearPreload();                       // 旧的「下一条」预载是按旧池子灌的，作废
  renderAuthorPanel();
  paintAuthorRow(d);
  setStat('');
  if (!authorMode.byId[playId] && authorMode.list.length){
    gotoPlay({id: authorMode.list[0].aweme_id, batch: ST[tab].batch});   // 当前这条不在池子里 → 播第一条
  } else if (playId) {
    ensurePreload(playId);              // 按作者池重灌上/下一条
  }
}
function dropAuthorMode(){              // 只还原状态，不重开哪一条（关播放层那条路）
  if (!authorMode) return;
  const s = authorMode.snap;
  playMode = s.playMode;
  roamSeen = s.roam.seen; roamHist = s.roam.hist; roamNext = s.roam.next;
  roamRound = s.roam.round; roamPlayed = s.roam.played;
  ST[tab].focus = s.focus;
  authorMode = null;
  renderAuthorPanel();
  paintModeSeg();
}
function exitAuthorMode(){              // Esc / 再点一次作者行：整套还原，并回到进作者模式时那条
  if (!authorMode) return;
  const back = authorMode.snap.playId;
  dropAuthorMode();
  if (back && back !== playId) openPlay(back);
  else { paintAuthorRow(itemOf(playId)); setStat(''); }
}
document.getElementById('plmeta').onclick = function(){
  if (authorMode) exitAuthorMode(); else openAuthorMode();
};
function batchItems(b){ const x = BATCHES[viewKey()][b]; return (x && x.items) ? x.items : []; }
function firstIdOf(b){
  const it = batchItems(b);
  for (const d of it) if (playable(d)) return d.aweme_id;
  return null;
}
function lastIdOf(b){
  const it = batchItems(b);
  for (let i = it.length - 1; i >= 0; i--) if (playable(it[i])) return it[i].aweme_id;
  return null;
}
function nextIdOf(id){        // Full filtered playback pool; batch fallback lives in nextForPlay.
  const list = playList();
  let i = list.findIndex(d => d.aweme_id === id);
  // 正在播的那条已经不在池子里（作者被取关 / 库里没了）：从当前锚点（焦点卡）往后接，
  // 不要退回池子开头 —— 贯通视图下那等于把顺序倒回去。
  if (i < 0 && ST[tab].focus){
    const f = list.findIndex(d => d.aweme_id === ST[tab].focus);
    if (f >= 0) i = f - 1;    // 锚点本身算「下一条」，所以从它前面一位起扫
  }
  // If the still-playing item was filtered out, start the new result pool on advance.
  for (let k = i + 1; k < list.length; k++) if (playable(list[k])) return list[k].aweme_id;
  return null;
}
// 顺序播放的「下一条」：先在批内走；走到本批末尾就接**下一批（更老的一批）的第一条**。
// 批次表已经是「新 -> 老」排好的，所以跨季度、跨年都不用另写逻辑。
// 跨批时返回 {id, batch}，调用方负责 setBatch()，让网格跟着播放走。
function nextForPlay(id){
  if (playMode === 'roam') return roamNextFor(id);   // 漫游：随机下一条（已抽好并预载的就是它）
  const nx = nextIdOf(id);
  if (nx) return {id: nx, batch: feedActive() ? feedBatchOf(nx) : ST[tab].batch};
  if (authorMode || organizeQueue) return null;       // 独立队列：走完就是走完，不许接「下一批」
  if (searching()) return null;                      // 搜索是在筛东西，不替你跨批
  // 贯通视图：池子已经是全部批次，播到最后就是播完，不能再「接下一批」绕回开头
  if (feedActive()) return null;
  for (let b = ST[tab].batch + 1; b < BATCHES[viewKey()].length; b++){
    const fid = firstIdOf(b);
    if (fid) return {id: fid, batch: b, crossed: true};
  }
  return null;
}
function prevForPlay(id){
  if (playMode === 'roam') return roamPrevFor(id);   // 漫游：回到刚才那条，不是又随机一条
  const list = playList();
  const i = list.findIndex(d => d.aweme_id === id);
  for (let k = i - 1; k >= 0; k--) if (playable(list[k])){
    return {id: list[k].aweme_id, batch: feedActive() ? feedBatchOf(list[k].aweme_id) : ST[tab].batch};
  }
  if (i < 0) return null;
  if (authorMode || organizeQueue) return null;       // 独立队列：不往上一批退
  if (searching()) return null;
  if (feedActive()) return null;     // 贯通视图：池子已含全部批次，没有「上一批」可退
  for (let b = ST[tab].batch - 1; b >= 0; b--){
    const lid = lastIdOf(b);
    if (lid) return {id: lid, batch: b, crossed: true};
  }
  return null;
}
function gotoPlay(t){
  if (!t) return;
  // 网格 / 批次条 / “第 N/M 批”跟着走 —— 但**搜索态下不切批**：setBatch() 会把搜索词清掉
  // （它本来是给批导航用的），漫游会在命中集里跨批乱跳，一切批搜索就没了（实测：q 变空、池子从 200 条涨回 26232 条）。
  // 作者模式：池子横跨好几个季度，跟着切批会把网格甩走 —— 原地不动（ADR 0001 决策 5）
  // 贯通视图：滚到那条所在的批（不打断播放层），位置胶囊同步。
  if (!authorMode && !organizeQueue && t.batch !== ST[tab].batch && !searching()){
    if (feedActive()){
      feedGoTo(t.batch, false);
      const sec = feedSecs.get(t.batch);
      const card = sec && sec.querySelector('[data-id="' + t.id + '"]');
      if (card) card.scrollIntoView({block:'center'});
    } else setBatch(t.batch);
  }
  openPlay(t.id);
}
// ---------------- 漫游：随机顺序看（2026-10-14）----------------
// 抽「下一条」有两件事必须一起处理，不然会露馅：
//   ① **预载的那条和真正播的那条必须是同一条** —— 预载完再重抽一把就白预载（看着像卡），
//      所以抽出来的下一条存进 roamNext，播到它之后再抽新的。
//   ② **抽过的不再抽**（roamSeen，内存，刷新即丢）：一轮走完自动开下一轮，不打断你。
// 池子 = 当前标签的**全库**（漫游就是满库乱走，不是当前批次）；搜索态 = 你筛出来的结果
// （和顺序模式一致：你在筛东西，就别乱跳）。随机跳到的条目可能在很远的批次里 →
// roamBatchOf() 给出它的批次，gotoPlay() 顺手 setBatch()，网格/批次条跟着走。
let roamSeen = new Set();     // 抽过 / 看过的
let roamNext = null;          // 已抽好（并已预载）的下一条 {id, batch}
let roamHist = [];            // 走过的路径：← 回到刚刚那条，而不是又随机一条
let roamRound = 1;            // 第几轮（一轮 = 池子里每条都抽过一次）
let roamPlayed = 0;           // 本次漫游播了几条（只做显示）
function roamPool(){
  if (organizeQueue && !authorMode) return organizeQueue.rows;
  if (authorMode) return authorMode.list;        // 漫游也只在 TA 的作品里抽
  return searching() ? playList() : (DATA[viewKey()] || []);
}
function roamIndex(){
  // 漫游索引按「实际数据 key」（分类 tab 下 = 子分类 catKey）建，别跟子标签串台
  const vk = viewKey();
  if (!ROAMB[vk]) {
    const m = {};
    (BATCHES[vk] || []).forEach((b, i) => { for (const d of b.items) m[d.aweme_id] = i; });
    ROAMB[vk] = m;
  }
  return ROAMB[vk];
}
function roamBatchOf(id){ const i = roamIndex()[id]; return (i == null) ? ST[tab].batch : i; }
function roamPick(){          // 从「没抽过且能播」的里等概率抽一条；都没有 → null
  const rest = [];
  for (const d of roamPool()) if (playable(d) && !roamSeen.has(d.aweme_id)) rest.push(d);
  if (!rest.length) return null;
  const d = rest[(Math.random() * rest.length) | 0];
  roamSeen.add(d.aweme_id);
  // Result pages share one pool; only view/query/duration changes invalidate the pick.
  return {id: d.aweme_id, batch: roamBatchOf(d.aweme_id), tab: tab, q: ST[tab].q,
          view: viewKey(), duration: ST[tab].duration || 'all'};
}
function roamRestart(){       // 一轮走完：清空重来（当前这条也算看过，别立刻抽回自己）
  roamSeen = new Set(playId ? [playId] : []);
  roamRound++;
}
function roamNextFor(id){
  // 池子变了（换了标签 / 改了搜索词）→ 之前抽好的那条作废：它可能压根不在新池子里
  if (roamNext && (roamNext.tab !== tab || roamNext.q !== ST[tab].q
      || roamNext.view !== viewKey() || roamNext.duration !== (ST[tab].duration || 'all')
      || !playable(itemOf(roamNext.id))
      || !roamPool().some(d => d.aweme_id === roamNext.id))) roamNext = null;
  if (roamNext && roamNext.id !== id) return roamNext;   // 已经抽好并预载的就是它，别重抽
  roamSeen.add(id);
  let t = roamPick();
  if (!t) { roamRestart(); t = roamPick(); }              // 整个池子走完一轮 → 开下一轮
  if (!t) { roamNext = null; return null; }               // 除当前这条外全放不出来 / 池子里只有一条
  roamNext = t;
  return t;
}
function roamPrevFor(id){     // ← 沿历史找当前池里仍能播的上一条
  const i = roamHist.lastIndexOf(id);
  if (i <= 0) return null;
  const pool = new Map(roamPool().map(d => [d.aweme_id, d]));
  for (let k = i - 1; k >= 0; k--) {
    const p = roamHist[k];
    if (playable(pool.get(p))) return {id: p, batch: roamBatchOf(p)};
  }
  return null;
}
function roamMark(id){        // 每真播一条记一次路径
  // 手动点开的那条也算「抽过」—— 不然一轮里又会被随机抽回它自己（踩过）。
  roamSeen.add(id);
  const i = roamHist.lastIndexOf(id);
  if (i >= 0) roamHist.length = i + 1;   // 往回走：退到历史里那一点，别把同一批再压一遍
  else roamHist.push(id);                // （压一遍的话，连按两次 ← 会在最近两条之间来回弹）
  if (roamHist.length > 200) roamHist.shift();            // 只留最近一段，别让会话内存一直涨
  roamPlayed++;
}
// 状态行前缀：只在漫游模式下有（第几轮 —— 一轮走完会自己从头开始，得让你看得见）。
function roamTag(){ return playMode === 'roam' ? ('漫游 · 第 ' + roamRound + ' 轮 · ') : ''; }
// ---------------- 直链播放（点一下就播）----------------
// 官方 iframe 播放器在浏览器里**不能自动播**（跨域 iframe 的自动播放策略；mute/muted/
// volume/isAutoPlay 参数实测一概无效），所以默认走这条：本地解析服务给出抖音直链，
// 用**我们自己的 <video>** 播 —— 同文档视频在用户点过页面之后允许带声音自动播，
// 而且无水印、无抖音 UI、键盘不会被 iframe 抢走。
// 解析服务是按需启动 + 空闲自退的：不在就通过 tiktokbridge 协议让 Windows 隐藏窗口拉起，
// 还是不行就退回官方 iframe（那种情况下才需要「点一下画面」）。
const RESOLVER = 'http://127.0.0.1:' + ((window.BRIDGE_ACCOUNT || {}).port || 9021);
function bridgeFetch(url, options) {
  const token = window.BRIDGE_AUTH;
  if (!token) return Promise.reject(new Error('Local Box credentials missing; prepare bridge-auth.js and reload.'));
  const opt = Object.assign({}, options || {});
  opt.headers = Object.assign({}, opt.headers || {}, {'X-Bridge-Token': token});
  return fetch(url, opt);
}


// ---- 播放质量打点（给以后优化用）------------------------------------------
// 为什么要有：play_resolve.log 只记「解析成功/失败」，但真正要优化的是**用户感知**：
// 多久出画面、多久起播、卡了多久、走的是直链还是退回 iframe。这些只有页面知道。
// 全程 fire-and-forget：带能力头的 fetch keepalive（关页面时尽力送达），
// 任何异常吞掉 —— 日志绝不能影响播放。
let tOpen = (typeof performance !== 'undefined' ? performance.now() : Date.now());
let plogSong = 0;                    // 本会话累计打点数（只做统计，不再用来封顶）
let plogRing = [];                   // 最近 20 条打点，F9 自诊面板直接显示
let plogWinT = 0, plogWinN = 0;      // 限速窗口：每 60 秒最多 600 条
function _plog(ev, extra) {
  try {
    plogSong++;
    plogRing.push(ev + (extra && extra.err ? ':' + extra.err : ''));
    if (plogRing.length > 20) plogRing.shift();
    // 2026-11-06：原来 `plogSong++ > 4000` 就直接 return —— 页面开几个小时就永久静默，
    // 正好错过「刷太久才黑屏」的现场。play_log.jsonl 里 10-26 ~ 11-05 的用户时段
    // **一条前端事件都没有**（只有解析服务打的 open），那十几天的「修好了」全是盲修，
    // 根子就在这里。现在只限速，不封顶。
    const now = Date.now();
    // 关键证据（失败 / 自诊 / 看门狗）永不被限速：黑屏现场就靠这几条
    const CRIT = { fail: 1, diag: 1, stuck_recover: 1 };
    if (!CRIT[ev]) {
      if (now - plogWinT < 60000) { if (plogWinN >= 600) return; }
      else { plogWinT = now; plogWinN = 0; }
      plogWinN++;
    }
    const body = Object.assign({ ev: ev, t: Math.round(Date.now() / 1000), ver: '1' }, extra || {});
    const json = JSON.stringify(body);
    const url = RESOLVER + '/log';
    bridgeFetch(url, { method: 'POST', body: json, keepalive: true,
                        headers: { 'Content-Type': 'application/json' } }).catch(() => {});
  } catch (e) { /* 打点永远不抛 */ }
}
// ---- 现场自诊（F9）--------------------------------------------------------
// 为什么要有：用户报「黑屏」永远说不清是哪一段 —— 是没取到直链、还是取了但解不出画面、
// 还是看门狗救过又放弃。这里把这一刻的真实状态直接画在画面上，按一下 F9 就能截图取证，
// 同时把同一份内容打一条 diag 进 play_log.jsonl（事后可查）。
let diagEl = null, diagTimer = null;
function diagText(){
  const v = screenBox().querySelector('video.vp:not(.vplive)');
  const st = document.querySelector('.stat') || document.getElementById('stat');
  const out = [];
  out.push('playId=' + (playId || '-') + '  playToken=' + playToken + '  mode=' + playMode
           + '  resolverUp=' + resolverUp + '  frame=' + (document.querySelector('#play iframe') ? 'yes' : 'no'));
  out.push('badIds=' + badIds.size + '  softBad=' + softBad.size + '  skipRun=' + skipRun + '  preFails=' + preFails);
  if (!v) {
    out.push('video=无（图集/实况/iframe 兜底/已清屏）' + (imgState ? '  imgState=on' : ''));
  } else {
    out.push('video rs=' + v.readyState + ' net=' + v.networkState + ' size=' + v.videoWidth + 'x' + v.videoHeight
             + ' vis=' + getComputedStyle(v).visibility + ' paused=' + v.paused
             + ' ct=' + (Math.round(v.currentTime * 100) / 100) + ' dur=' + (isFinite(v.duration) ? Math.round(v.duration) : '?')
             + ' err=' + (v.error ? v.error.code : 0));
    out.push('src=' + String(v.currentSrc || '').replace(/\?.*$/, ''));
  }
  out.push('状态行=' + (st ? st.textContent.trim().replace(/\s+/g, ' ').slice(0, 80) : '-'));
  out.push('最近打点=' + plogRing.slice(-14).join(' '));
  return out.join('\n');
}
function toggleDiag(){
  if (diagEl) {
    diagEl.remove(); diagEl = null;
    if (diagTimer) { clearInterval(diagTimer); diagTimer = null; }
    return;
  }
  diagEl = document.createElement('pre');
  diagEl.id = 'diag';
  diagEl.style.cssText = 'position:fixed;left:10px;bottom:10px;z-index:99999;margin:0;padding:10px 12px;'
    + 'max-width:92vw;max-height:42vh;overflow:auto;border-radius:8px;background:rgba(8,7,15,.93);'
    + 'color:rgba(255,255,255,.92);font:12px/1.55 ui-monospace,Consolas,monospace;border:1px solid rgba(255,255,255,.05);'
    + 'white-space:pre-wrap;word-break:break-all;pointer-events:none';
  (playBox.classList.contains('on') ? playerViewport : document.body).append(diagEl);
  const tick = () => { if (diagEl) diagEl.textContent = diagText(); };
  tick();
  diagTimer = setInterval(tick, 500);
  const t = diagText();
  _plog('diag', { text: t.slice(0, 700) });      // 同一份内容进日志，事后可查
  if (navigator.clipboard) { try { navigator.clipboard.writeText(t); } catch (e) {} }
}

let resolverUp = null;        // null=还没试 / 待重试 · true=在 · false=刚试过起不来（下次仍会重试）
const RESOLVER_COOLDOWN_MS = 10000;   // 10 秒内不重复让 Windows 拉起（避免连点堆进程）
let resolverAskedAt = 0;              // 上次拉起的时间 —— 不再「一个页面生命周期只拉一次」
let playToken = 0;            // 换条就 +1，晚到的响应直接丢弃
let playMode = 'seq';         // 播完怎么办（三态）：'seq' 顺序 / 'loop' 单条循环 / 'roam' 漫游（随机）
const MODE_TIP = {seq: '下一条自动播；本季播完接下一季、本年播完接上一年，下一条提前预载好',
                  loop: '这一条反复播',
                  roam: '随机下一条：整个库（搜索时只在你筛出来的结果里）不重复地抽，抽到哪条网格就跳到哪一批；← 回到刚才那条'};
const MODE_NEXT = {seq: 'loop', loop: 'roam', roam: 'seq'};   // L 键的循环顺序
let badIds = new Set();       // 本次会话里**真没了**的（抖音说 gone：已删 / 转私密 / 编码解不了）—— 永久跳过
// 「暂时拉不到」是另一类：直链签名过期 / 镜像 403 / CDN 抖动。这类**不能进 badIds** —— 旧逻辑把它们
// 永久标死后，刷得越久被误杀的条越多、池子越空（用户报的「刷太久视频没法显示、刷新才好」就是它：
// 刷新清空了 badIds）。现在走 softBad：90 秒后自动复活，期间跳过不反复撞，到期重新取直链再试。
const SOFT_BAD_TTL = 90000;
const softBad = new Map();    // aweme_id -> 复活时间戳（Date.now() + SOFT_BAD_TTL）
function markSoftBad(id){
  if (!id) return;
  softBad.set(id, Date.now() + SOFT_BAD_TTL);
  // 临时坏不甩掉已抽好的漫游「下一条」/预载槽：它 90 秒后还在，重灌成本低
}
function isSoftBad(id){
  const t = softBad.get(id);
  if (!t) return false;
  if (Date.now() > t) { softBad.delete(id); return false; }   // 到期自动复活，无需刷新页面
  return true;
}
let skipRun = 0;              // 连续跳过计数：跳太多就停下报一声，别一路跳完整库
const SKIP_MAX = 6;
let preFails = 0;             // 预载连续失败次数（真播成功一次就清零）
let preRoamRetry = 0;         // 漫游下一条预载失败后重抽的次数（上限 2，防抽到一片坏条时空转）
function markBad(id){
  if (!id) return;
  badIds.add(id);
  // 已经抽好的「下一条」如果正好是这条坏了的：作废，让 roamNextFor 重新抽一条。
  // 不然漫游会把坏条一直递回来（roamNext 存着它，nextForPlay 就直接返回它）。
  if (roamNext && roamNext.id === id) roamNext = null;
  // 预载槽里那份也丢掉，别让 takePreMain 再搬一次坏元素进画面。
  if (preFwd && preFwd.id === id) { dropSlot(preFwd); preFwd = null; }
  if (preBwd && preBwd.id === id) { dropSlot(preBwd); preBwd = null; }
}
let statBase = '';            // 状态行前半段（直链 / 清晰度），后半段是预载情况
let preFwd = null;
let preBwd = null;
let preSelf = null;           // 当前图集只预载附近的静图
let preBox = null;            // 离屏预载容器

function setStatus(t){
  const el = document.getElementById('plstat'); if (el) el.textContent = t || '';
  clearRetry();          // 任何新状态都撤掉上一条留下的按钮，别让它们挂在那儿点错
}
function setStat(extra){
  setStatus((authorMode ? '作者模式 · Esc 返回\n' : '') + statBase + (extra ? '\n' + extra : ''));
}
// ---- 停住之后的出口（2026-10-28）----
// 连续跳过 SKIP_MAX 条时以前只留一句「先停一下」，没有任何出路 —— 漫游随机抽到一片
// 老视频（签名过期）时就卡死在那儿。这里给两个按钮：重试这一条 / 继续下一条。
function retryBox(){
  let b = document.getElementById('plretry');
  if (b) return b;
  const st = document.getElementById('plstat');
  if (!st || !st.parentNode) return null;
  b = document.createElement('div'); b.id = 'plretry'; b.className = 'retry';
  st.parentNode.insertBefore(b, st.nextSibling);
  return b;
}
function clearRetry(){ const b = document.getElementById('plretry'); if (b) b.remove(); }
function renderRetry(id, canNext){
  const box = retryBox(); if (!box) return;
  box.textContent = '';
  const mk = (txt, fn, title) => {
    const x = document.createElement('button');
    x.type = 'button'; x.textContent = txt; if (title) x.title = title;
    x.onclick = fn; box.appendChild(x);
  };
  mk('重试这一条', () => {
    badIds.delete(id); softBad.delete(id); skipRun = 0; clearRetry(); openPlay(id);
  }, '把这条从「放不出来」名单里去掉，重新取一次直链');
  if (canNext) mk('继续下一条', () => {
    skipRun = 0; clearRetry(); gotoPlay(nextForPlay(id));
  }, '跳过这条接着往下（漫游 = 再随机抽一条）');
}
// 放不出来 / 取不到 时**整行只留原因**：别再把「直链 · 1080p」和「这条放不出来」用 ｜ 串起来 ——
// 那读着像一句话，实际是两件事，用户 2026-10-14 说这样「很丑」。
// retryId：传了就在状态行下面给出「重试 / 继续」两个按钮。
function setBad(t, retryId){
  statBase = ''; setStatus(t);
  if (retryId) renderRetry(retryId, !!nextForPlay(retryId));
}
// 占位文案（#ph）的总开关。它曾经是**一直显形**的，靠 <video> 盖住；于是每次切条的空档都会
// 露出「正在载入抖音播放器…」两行（用户 2026-10-14：「很丑，每次加载下一条都看到」）。
// 现在改成按需显：只有官方 iframe 兜底那条路才亮（那里它才是真的说明文案）。
function setPh(on){
  const p = document.getElementById('ph');
  if (p) p.style.display = on ? '' : 'none';
}
function screenBox(){ return playBox.querySelector('.player-media') || playBox.querySelector('.screen'); }
// ---------------- 画面留在正中，两侧空当做"软"（2026-10-25 第二次）----------------
// 经过：
//   ① 原来是 整格居中 + contain：竖版两边各一大片**实心** #08070f，像画框边（用户第一次说「白边」）。
//   ② 我第一次的改法是**把这一格收窄到视频比例**，结果画面被推到左边、右边整片空着 ——
//      用户 2026-10-25 直接回：「你把视频放侧面干嘛，改回去」。**这就是改回去**：
//      画面永远居中，尺寸/定位不再动一个像素。
//   ③ 两侧空当交给**背景**：JS 从当前画面取一个平均色（paintBackdrop），写进 .screen 的
//      --tint / --tintDark 变量（CSS 里是那圈 radial-gradient），于是两侧不是死黑，
//      视觉重心仍在正中的画面上。取不到色（图集 / 兜底播放器 / 跨域被拒）就保持原底色。
//      为什么不画 canvas：canvas + mask + filter 在 Zen 上反复合成失败，纯背景渐变最稳。
// stillBox 因此退化成"清理"：只清掉旧版本写上去的内联宽度，不改布局。
function stillBox(){
  const scr = screenBox(); if (!scr) return;
  scr.querySelectorAll('video,img').forEach(el => {
    if (el.closest('.gallery-spread')) return;
    el.style.width = ''; el.style.maxWidth = ''; el.style.height = '';
  });
  applyRot();                           // 清理内联尺寸后按当前角度重新适配
}
// 保持媒体框架为中性灰阶；不再从作品生成彩色光晕。
function avgColorOf(){
  return null;   // 留着这个函数名：命中同源的浏览器/以后换方案时可以从这里接回真实取色
}
function paintBackdrop(){
  const scr = screenBox(); if (!scr) return;
  const v = scr.querySelector('video.vp:not(.vplive)');
  if (!v || !v.videoWidth) return;             // 图集 / 兜底播放器：保持原底色
  const id = v.dataset.aid || '';
  if (scr.dataset.key === id) return;          // 这条已经染过色了
  scr.dataset.key = id;
  // 固定使用界面表面色，不向缩略图之外引入颜色。
  scr.style.setProperty('--tint', '#141416');
  scr.style.setProperty('--tintDark', '#0B0B0C');
}
// 稳定的"每条一个色相"：同一 id 永远同一个颜色（刷新也不变），不同条不一样。
function hueOf(id){
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) % 360;
  return hslToRgb(h, 62, 56);
}
function hslToRgb(h, s, l){
  s /= 100; l /= 100;
  const k = n => (n + h / 30) % 12;
  const a = s * Math.min(l, 1 - l);
  const f = n => Math.round(255 * (l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)))));
  return 'rgb(' + f(0) + ',' + f(8) + ',' + f(4) + ')';
}
// 尺寸都按 CSS 走（这一格铺满 flex 剩余空间），窗口变了只需要重取一次色
window.addEventListener('resize', () => { stillBox(); });
window.addEventListener('resize', () => { const c = screenBox(); if (c) c.dataset.key = ''; paintBackdrop(); });
function clearScreen(){
  const scr = screenBox();
  clearImageSpread();
  scr.querySelectorAll('iframe,video,img,audio').forEach(el => {
    if (el.tagName === 'VIDEO' || el.tagName === 'AUDIO') {
      for (const ev of ['ended','playing','loadeddata','error','waiting','stalled','play','pause','timeupdate','durationchange'])
        el['on' + ev] = null;
      try { el.pause(); el.removeAttribute('src'); el.load(); } catch (e) {}
    } else if (el.tagName === 'IMG') {
      el.onload = el.onerror = el.onclick = null;
      try { el.removeAttribute('src'); } catch (e) {}
    }
    el.remove();
  });
  setPh(false);                       // 换条 / 关弹层的空档一律不露占位（要显的路径自己 setPh(true)）
  stillBox();                         // 清掉旧版本可能写上去的内联尺寸（画面回到居中默认）
}
function showFrame(id, note){
  setRotEnabled(false);
  clearPreload();
  clearScreen();
  setPh(true);                        // 官方 iframe 兜底：这里是它唯一该出现的地方（iframe 加载中/失败时的说明）
  imgState = null;
  hideCtlBar();                       // iframe 兜底：没有我们的 <video>，隐藏自绘条、改回角落 ‹/›
  const d = itemOf(id) || {};
  const f = document.createElement('iframe');
  f.className = 'vp';
  f.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-presentation');
  f.setAttribute('allow', 'autoplay; fullscreen; encrypted-media; picture-in-picture');
  f.setAttribute('referrerpolicy', 'no-referrer');
  f.setAttribute('title', d.desc || '抖音视频');
  f.src = playerURL(id);
  screenBox().appendChild(f);
  setStatus(note || '');
  setVolEnabled(false);               // 跨域 iframe：控不了音量，整行置灰
}
function statLine(j){
  // 状态行只写形态/分辨率：图集不写「p」（那是图片尺寸，写了等于骗人 —— 2026-10-11）
  if (j.kind === 'image') return '图片';
  if (j.kind === 'album') return '图集 · ' + j.n + ' 张';
  if (j.kind === 'live')  return '实况';      // 默认看的是照片（动图按需播），别报那段 mp4 的分辨率/时长
  return '直链 · ' + (j.h ? j.h + 'p' : (j.gear || ''));      // 给用户看的只要分辨率，档位名太长会把状态行挤成两行
}
function showVideo(j, id){
  dropSlot(preSelf); preSelf = null;   // 离开图集后释放自身预载，保留可复用的相邻视频槽
  setRotEnabled(true);
  setVolEnabled(true);                 // 直链模式：有自己的 <video>，音量可调
  imgState = null;                     // 回到视频模式：图集状态作废
  const scr = screenBox();
  const fe = document.fullscreenElement;
  // 原生视频全屏时，全屏元素**就是那个 <video>**：换条时绝不能拆它（拆掉浏览器立刻退出全屏，
  // 而换全屏元素要新的用户手势，自动接续没有 → 报 Permissions check failed）。
  // 所以这种场景复用同一个元素、只换 src —— 代价是这一跳用不上预载，属于全屏下的必要妥协。
  const keep = (fe && fe.tagName === 'VIDEO' && scr.contains(fe)) ? fe : null;
  if (keep) clearPreload();            // 全屏复用画面元素：预载槽那份搬不进来，断开免白占带宽（末行 ensurePreload 会重灌）
  // 预载好的那条：把**已经缓冲过的元素**直接搬进画面（搬 DOM 不会丢缓冲），所以是瞬间切。
  // 两个方向都可能命中：顺序播完换到下一条 = 命中 preFwd；循环里按 ← 换到上一条 = 命中 preBwd。
  let v = keep || takePreMain(id);
  if (v && v !== keep) {
    if (v.parentNode) v.parentNode.removeChild(v);
    v.muted = volMuted;                    // 预载时是静音的，真播按当前音量设置出声（见 applyVolume）
  }
  if (!v) {
    v = document.createElement('video');
    v.autoplay = true;
  }
  // 只清掉别的帧（正在全屏的那个要留着）
  scr.querySelectorAll('iframe,video').forEach(el => { if (el !== v) el.remove(); });
  v.className = 'vp';
  v.controls = false; v.playsInline = true;   // 自绘控制条 .ctl：不画音量/全屏，右下角不再拥挤
  v.loop = false;                          // 循环在 ended 里自己处理：切模式立刻生效，不用重建元素
  v.setAttribute('referrerpolicy', 'no-referrer');
  if (v.parentNode !== scr) scr.appendChild(v);       // keep 的那个本来就在这一格里
  // 2026-10-28：**先挂事件、后设 src**。以前顺序反了 —— 预载搬进来的元素 dataset.aid
  // 已经等于 id，这里不会再设 src，于是 loadeddata / error 早在 handler 挂上之前就
  // 发生完了：元素要么永远不显示（readyState=0 被藏起来），要么已经报错却没人知道，
  // 画面就这么停住不动。漫游随机跳到老视频时最容易撞上。
  const videoToken = playToken;
  const isCurrentVideo = () => videoToken === playToken && playId === id
    && screenBox().querySelector('video.vp:not(.vplive)') === v;
  v.onended = () => {
    if (!isCurrentVideo()) return;
    saveWatchProgress(true, true);
    onEnded();
  };
  // 点画面 = 暂停 / 继续（和图片模式「点画面播 / 停动图」同一个手感）。
  // 控制条和两角箭头是另一层，点它们不会落到这儿，所以不冲突。
  v.onclick = () => { if (v.paused) startPlay(v, id); else v.pause(); };
  // 拿到的地址不是视频时（音频/图片 —— <video> 照样 loadeddata、时间也在走，但 videoWidth=0），
  // 画面上什么都没有。这是 2026-10-11 那批「只有声音没有画面」的最后一道闸门：
  // 解析端已经按 kind 分流，这里保证万一还有漏的也不会把空框端给用户。
  const noPic = () => (!v.videoWidth && !v.videoHeight);
  v.onloadeddata = () => {
    cancelWatchdog(v);                          // 拿到画面了，取消「卡死自愈」定时器
    if (noPic()) {
      if (j && j.images && j.images.length) { v.pause(); v.remove(); showImages(j, id); return; }
      // 有数据但解不出画面：多半是 H.265 / AV1 这类 Firefox 系（含 Zen）在 file:// 下
      // 解不了的编码。解析端已经优先挑 H.264，这里是最后一道：**说人话**，别只留黑屏。
      _plog('fail', { id: id, err: 'nocodec', gear: j && j.gear, h265: j && j.h265, mode: 'direct' });
      onBadVideo(id, 'nocodec'); return;
    }
    v.style.visibility = ''; skipRun = 0; preFails = 0;
    stillBox();                        // 清掉旧版本写上去的内联尺寸；两侧空当由 paintBackdrop 铺模糊底
    paintBackdrop();                   // 拿这一帧做背景：画面居中，两侧不再是死黑
    _plog('ready', { id: id, gear: j && j.gear, h: j && j.h, mode: 'direct',
                     ready_ms: Math.round(performance.now() - tOpen), buf: Math.round((v.buffered && v.buffered.length ? v.buffered.end(0) : 0) * 10) / 10 });
  };
  v.onplaying = () => {
    if (!isCurrentVideo()) return;
    cancelWatchdog(v);                          // 在播了，同样取消
    if (v.dataset.stallAt) {
      const ms = Date.now() - Number(v.dataset.stallAt);
      delete v.dataset.stallAt;
      if (ms > 250) _plog('recover', { id: id, stall_ms: ms,
                                       pos: Math.round(v.currentTime * 10) / 10, mode: 'direct' });
    }
    if (noPic()) {
      if (j && j.images && j.images.length) { v.pause(); v.remove(); showImages(j, id); return; }
      onBadVideo(id, 'novideo'); return;
    }
    noteWatch(id, v);
    v.style.visibility = ''; skipRun = 0; preFails = 0;
    setStat(roamTag() + statPreloaded());
    paintBackdrop();                   // 已经在播的（预载搬进来的那条）不会有 loadeddata：这里补一次背景
    applyRot();
    if (!v.dataset.plogFirst) {
      v.dataset.plogFirst = '1';
      _plog('first_play', { id: id, gear: j && j.gear, h: j && j.h, mode: 'direct',
                            play_ms: Math.round(performance.now() - tOpen) });
    }
  };
  // 卡顿：waiting/stalled 开始计时，恢复播放时上报停了多久（优化要的是这个数，不是次数）
  v.onwaiting = () => { if (!v.dataset.stallAt) v.dataset.stallAt = String(Date.now()); };
  v.onstalled = () => { if (!v.dataset.stallAt) v.dataset.stallAt = String(Date.now()); };
  v.onerror = () => {
    if (!isCurrentVideo()) return;
    const code = v.error && v.error.code;
    cancelWatchdog(v);
    // 2 = 网络中断 · 4 = 源不支持 / 取不到（签名刚过期、镜像刚挂）。两种都先重试，别冤枉一条好视频。
    // 2026-11-06 改法：code 4 光把 src 拆了重设**同一条链**没用（同一条 403 还是 403）——
    // 旧逻辑注定二次失败后把这条**永久**标进 badIds，刷得越久误杀越多（用户报「刷太久视频
    // 没法显示、刷新才好」的根）。现在第一道重试先**多试几个镜像**（j.urls 按 host 偏好排好序，
    // 浏览器实际播放和 1KB 探测的鉴权条件不一样，探不通的那条可能正好能播）；镜像全挂再
    // fresh 重新取一遍直链（新签名）；还不成才记**软坏**（90 秒自动复活），绝不永久误杀。
    if ((code === 2 || code === 4) && !v.dataset.retried) {
      v.dataset.retried = '1';
      const tried = new Set([j && j.url]);
      const urls = ((j && j.urls) || []).filter(u => u && !tried.has(u));
      setStat('这条加载断了，换一个镜像试…');
      const i0 = parseInt(v.dataset.try || '0', 10);
      const step = k => {
        if (!isCurrentVideo()) return;              // 旧元素或旧会话的重试作废
        const u = urls[k];
        if (!u) { reFresh(); return; }
        v.dataset.try = String(k + 1);
        try { v.removeAttribute('src'); v.load(); } catch (e) {}
        v.src = u; v.load();
        const p = v.play(); if (p && p.catch) p.catch(() => {});
      };
      const reFresh = () => {
        if (!isCurrentVideo()) return;
        setStat('直链取不到了，重新取一次…');
        resolveUrl(id, true).then(j2 => {
          if (!isCurrentVideo()) return;
          if (j2 && j2.ok && j2.url && !tried.has(j2.url)) {
            j.url = j2.url;
            try { v.removeAttribute('src'); v.load(); } catch (e) {}
            v.src = j2.url; v.load();
            const p = v.play(); if (p && p.catch) p.catch(() => {});
            return;
          }
          failTransient(code);
        }).catch(() => failTransient(code));
      };
      const failTransient = c => {
        if (!isCurrentVideo()) return;
        _plog('fail', { id: id, err: 'media' + (c || 0), mode: 'direct', retried: 1 });
        onBadVideo(id, c, true);                     // 临时坏：softBad 90 秒后自动再试
      };
      step(i0);
      return;
    }
    _plog('fail', { id: id, err: 'media' + (code || 0), mode: 'direct' });
    // 数字 code 走到这儿 = 同 URL 已试过多次仍取不到（临时）；gone/nocodec/novideo 是字符串、走上面
    onBadVideo(id, code, typeof code === 'number');
  };
  // handler 全部挂好，现在才真正设源（顺序见上面的注释）。
  if (v.dataset.aid !== id) { v.dataset.aid = id; v.src = j.url; delete v.dataset.retried; delete v.dataset.stallAt; v.dataset.try = '0'; }
  // 用户要求：文件坏了 / 放不出来就别卡在那儿，**连坏画面都不要露** —— 所以先藏着，
  // 真拿到画面（loadeddata）或已经在播（预载好的那条）才显示；报错就直接跳过。
  if (v.readyState < 2) v.style.visibility = 'hidden';
  // 复用的元素可能在我们接手之前就已经坏了（预载失败 / 上一轮的错源）：立刻跳过，别等事件。
  if (v.error) {
    cancelWatchdog(v);
    _plog('fail', { id: id, err: 'media' + (v.error.code || 0), mode: 'direct', stale: 1 });
    onBadVideo(id, v.error.code, true); return;
  }
  applyVolume();                       // 新视频（含预载搬进来的）继承当前音量/静音
  showCtlBar();                        // 直链模式：显示自绘控制条（切换按钮进条里，不再和原生条打架）
  statBase = statLine(j);
  setStat('');
  startPlay(v, id);                    // 手势还在，通常直接起播；被浏览器拦了就静音兜底（见 startPlay）
  armWatchdog(v, id);                  // 2026-11-06：卡死自愈——15 秒还没画面/没在播，自动 fresh 重取
  ensurePreload(id);
  applyRot();
}
// ---------------- 卡死自愈（2026-11-06）----------------
// 用户报的「刷视频刷太久，画面就再也不显示，F5 才活」的最后兜底：上面那套（镜像轮换 +
// fresh 重取 + softBad）都失败、或事件压根没触发（stalled 卡死、自动播放被拦死、解码器抽风）
// 时，画面会停在黑底上**没人管**——以前只有手动刷新能救。现在每次开播起一个 15 秒看门狗：
// 到期时这条还没 readyState>=2、没在播、也没被用户主动暂停 → 自己 fresh 重新取一遍直链。
// 刷新页面能做到的事，页面自己做一遍。同一时刻只有一个看门狗（换条时旧的自动作废）。
let _wdTimer = null;
function cancelWatchdog(v){
  if (_wdTimer) { clearTimeout(_wdTimer); _wdTimer = null; }
  if (v) delete v.dataset.wd;
}
function armWatchdog(v, id){
  cancelWatchdog();
  const token = playToken;
  const isCurrentWatchdog = () => token === playToken && playId === id
    && screenBox().querySelector('video.vp:not(.vplive)') === v;
  v.dataset.wd = String(token);
  _wdTimer = setTimeout(() => {
    _wdTimer = null;
    const scr = screenBox();
    const cur = scr ? scr.querySelector('video.vp:not(.vplive)') : null;
    // 画面上的必须还是这一条、元素没换过（dataset.wd 对得上这次）才动手
    if (!cur || cur.dataset.aid !== id || cur.dataset.wd !== String(token)) return;
    if (!isCurrentWatchdog()) return;
    // 出画面了 / 在播 / 用户主动暂停的 —— 都不是「卡死」，别乱动
    if (cur.readyState >= 2 || cur.currentTime > 0.5) return;
    if (cur.paused && cur.ended) return;
    if (cur.readyState >= 2) return;
    setStat('画面卡住了，正在重新取直链…');
    _plog('stuck_recover', { id: id, rs: cur.readyState, pos: cur.currentTime });
    // 走一遍完整重开：重新 resolve（fresh）+ 重建 <video>。onBadVideo 的软名单让这条 90 秒后可再试。
    resolveUrl(id, true).then(j2 => {
      if (!isCurrentWatchdog()) return;
      if (j2 && j2.ok && j2.url) {
        // 不能只 openPlay(id)：showVideo 的复用守卫是「id 没变就不重设 src」，
        // 卡死的这条 id 正好没变 → src 永远灌不回去 → 画面永远黑（2026-11-06 实测，
        // test_long_session 第 7 条红的）。先把身份清掉，让它按"新条目"重开一遍。
        const live = screenBox() ? screenBox().querySelector('video.vp:not(.vplive)') : null;
        if (live && live.dataset.aid === id) {
          live.dataset.aid = '';
          live.removeAttribute('src');
          live.load();
        }
        openPlay(id);
        return;
      }
      onBadVideo(id, 'stuck', true);               // 重新取也失败 → 软坏，跳到下一条（90 秒后可回来）
    }).catch(() => { if (isCurrentWatchdog()) onBadVideo(id, 'stuck', true); });
  }, 15000);
}
// ---------------- 图文 / 图集 / 实况（2026-10-11）----------------
// 抖音这三类**不是视频**：外层 video 是空壳（bit_rate 空、play_addr 指向配乐 mp3），内容在
// images[] 里。解析端已把 kind 分好：image 单图 · album 多图（第一张、第二张…）· live 实况动图。
// 所以我们自己渲染：静态图铺满画面 + 底部翻页条；带实况的那张点一下（空格）播它那几秒 mp4。
// 契约没破：不写任何文件，翻到第几张只在这个会话的内存里。
let imgState = null;                    // {id, j, i, n, spread, spreadStart, renderVersion}；i 从 0 起
function imgBar(){ return document.getElementById('imgbar'); }
function imgNow(){ return imgState ? imgState.j.images[imgState.i] : null; }
function releaseImageEl(el){
  if (!el) return;
  el.onload = el.onerror = el.onclick = null;
  if (el.tagName === 'IMG') { try { el.removeAttribute('src'); } catch (_) {} }
  el.remove();
}
function resetMediaInline(el){
  if (!el) return;
  for (const prop of ['left','top','right','bottom','width','height','transform','visibility']) el.style[prop] = '';
}
function galleryImageUrls(entry){
  return [entry && entry.url, ...((entry && entry.urls) || [])].filter((u, i, a) => u && a.indexOf(u) === i);
}
function spreadCurrent(id, token, version){
  return !!(imgState && String(imgState.id) === String(id) && imgState.spread &&
    playBox.dataset.media === 'gallery' && playToken === token && String(playId) === String(id) &&
    imgState.renderVersion === version);
}
// 图集/图片的状态行**底**：形态 + 第 x/n 张（+ 有没有动图）。走 statBase，
// 这样预载的「下一条已预载」只占「额外」那格，两边不打架。
function imgBase(){
  if (!imgState) return '';
  const e = imgNow() || {};
  let s = statLine(imgState.j);
  if (imgState.spread && imgState.n > 1) {
    s += ' · 第 ' + (imgState.spreadStart + 1) + '–' + (imgState.spreadStart + 2) + '/' + imgState.n + ' 张拼合';
  } else if (imgState.n > 1) {
    s += ' · 第 ' + (imgState.i + 1) + '/' + imgState.n + ' 张';
  }
  if (!imgState.spread && e.live) s += ' · 动图';
  return s;
}
function syncGalleryButton(){
  const scr = screenBox();
  const live = (!imgState || imgState.spread) ? null : scr.querySelector('video.vplive');
  const button = document.getElementById('cplay');
  if (!button) return;
  button.disabled = !live;
  const sync = () => { button.dataset.state = live && !live.paused ? 'playing' : 'paused'; };
  if (live) live.onplay = live.onpause = sync;
  sync();
}
function takeSpreadImage(scr, id, index){
  const wrap = scr.querySelector('.gallery-spread');
  if (!wrap) return null;
  let keep = null;
  for (const img of [...wrap.querySelectorAll('img')]) {
    const match = img.dataset.aid === String(id) && Number(img.dataset.index) === index;
    if (match && !keep) {
      img.remove();
      img.onload = img.onerror = img.onclick = null;
      keep = img;
    } else releaseImageEl(img);
  }
  wrap.remove();
  return keep;
}
function clearImageSpread(){
  const scr = screenBox(); if (!scr) return;
  const wrap = scr.querySelector('.gallery-spread');
  if (wrap) {
    for (const img of [...wrap.querySelectorAll('img')]) releaseImageEl(img);
    wrap.remove();
  }
  if (imgState) { imgState.spread = false; imgState.spreadStart = 0; }
}
function makeGalleryImg(){
  const img = document.createElement('img');
  img.alt = '';
  img.setAttribute('referrerpolicy', 'no-referrer');
  img.decoding = 'async';
  return img;
}
function ensureSpreadDom(scr){
  let wrap = scr.querySelector('.gallery-spread');
  if (wrap) return wrap;
  wrap = document.createElement('div');
  wrap.className = 'gallery-spread';
  wrap.innerHTML = '<div class="spread-side spread-left"><img alt="" referrerpolicy="no-referrer" decoding="async"></div>'
    + '<div class="spread-main"><img class="spread-image" alt="" referrerpolicy="no-referrer" decoding="async">'
    + '<img class="spread-image" alt="" referrerpolicy="no-referrer" decoding="async"></div>'
    + '<div class="spread-side spread-right"><img alt="" referrerpolicy="no-referrer" decoding="async"></div>';
  scr.appendChild(wrap);
  return wrap;
}
function layoutImageSpread(){
  if (!imgState || !imgState.spread) return;
  const scr = screenBox(); if (!scr) return;
  const wrap = scr.querySelector('.gallery-spread'); if (!wrap) return;
  const mainHost = wrap.querySelector('.spread-main'); if (!mainHost) return;
  const mains = Array.from(mainHost.querySelectorAll('.spread-image'));
  if (!mains.length) return;
  const mainInfo = mains.map(img => {
    const ok = img.dataset.failed !== '1' && img.complete && img.naturalWidth > 0 &&
      img.naturalHeight > 0 && img.style.display !== 'none';
    return {img, ok, ratio: ok ? img.naturalWidth / img.naturalHeight : 0};
  });
  const totalRatio = mainInfo.reduce((sum, m) => sum + m.ratio, 0);
  const W = scr.clientWidth, H = scr.clientHeight;
  if (totalRatio <= 0 || !W || !H) return;
  const swap = playRot % 180 !== 0;
  const h = swap ? Math.min(W * 0.88, H * 0.96 / totalRatio)
                 : Math.min(H * 0.96, W * 0.88 / totalRatio);
  const widths = mainInfo.map(m => m.ratio * h);
  const totalW = widths.reduce((a, b) => a + b, 0);
  const left = (W - totalW) / 2, top = (H - h) / 2;
  mainInfo.forEach((m, k) => {
    if (!m.ok) { m.img.style.display = 'none'; m.img.style.width = '0px'; m.img.style.height = '0px'; return; }
    m.img.style.display = 'block';
    m.img.style.width = widths[k] + 'px';
    m.img.style.height = h + 'px';
  });
  mainHost.style.left = left + 'px';
  mainHost.style.top = top + 'px';
  mainHost.style.width = totalW + 'px';
  mainHost.style.height = h + 'px';
  wrap.style.transform = playRot ? ('rotate(' + playRot + 'deg)') : '';
  wrap.dataset.rotation = String(playRot || 0);
  wrap.dataset.mainHeight = String(h);
  wrap.dataset.spreadWidth = String(totalW);
  wrap.dataset.mainLeft = String(left);
  wrap.dataset.mainTop = String(top);
  const sideH = h * 0.90;
  const sideTop = top + h * 0.04;
  const peek = Math.min(W * 0.065, Math.max(0, left));
  const leftHost = wrap.querySelector('.spread-left');
  const rightHost = wrap.querySelector('.spread-right');
  if (leftHost) {
    const img = leftHost.querySelector('img');
    const ok = img && img.dataset.failed !== '1' && img.complete && img.naturalWidth > 0 && img.naturalHeight > 0;
    if (!ok) leftHost.hidden = true;
    else {
      leftHost.hidden = false;
      leftHost.style.left = (left - peek) + 'px';
      leftHost.style.top = sideTop + 'px';
      leftHost.style.width = peek + 'px';
      leftHost.style.height = sideH + 'px';
      img.style.height = sideH + 'px';
    }
  }
  if (rightHost) {
    const img = rightHost.querySelector('img');
    const ok = img && img.dataset.failed !== '1' && img.complete && img.naturalWidth > 0 && img.naturalHeight > 0;
    if (!ok) rightHost.hidden = true;
    else {
      rightHost.hidden = false;
      rightHost.style.left = (left + totalW) + 'px';
      rightHost.style.top = sideTop + 'px';
      rightHost.style.width = peek + 'px';
      rightHost.style.height = sideH + 'px';
      img.style.height = sideH + 'px';
    }
  }
}
function renderImageSpread(){
  const scr = screenBox(); if (!scr || !imgState) return;
  const s = imgState, id = s.id, token = playToken, version = s.renderVersion;
  if (s.n < 2) { s.spread = false; imgRender(); return; }
  const live = scr.querySelector('video.vplive');
  if (live) {
    live.pause(); live.onloadeddata = live.onerror = null;
    live.removeAttribute('src'); live.remove();
  }
  const wrap = ensureSpreadDom(scr);
  wrap.dataset.spread = String(s.spreadStart);
  const leftHost = wrap.querySelector('.spread-left');
  const mainHost = wrap.querySelector('.spread-main');
  const rightHost = wrap.querySelector('.spread-right');
  const slots = [
    {kind:'left', index: s.spreadStart - 1, host: leftHost, main:false},
    {kind:'main-left', index: s.spreadStart, host: mainHost, main:true, pos:0},
    {kind:'main-right', index: s.spreadStart + 1, host: mainHost, main:true, pos:1},
    {kind:'right', index: s.spreadStart + 2, host: rightHost, main:false}
  ];
  const pool = new Map();
  for (const img of [...wrap.querySelectorAll('img')]) {
    img.remove();
    img.onload = img.onerror = img.onclick = null;
    const idx = Number(img.dataset.index);
    if (img.dataset.aid === id && Number.isInteger(idx) && !pool.has(idx)) pool.set(idx, img);
    else releaseImageEl(img);
  }
  const single = scr.querySelector('img.vp:not(.spread-image)');
  if (single) {
    single.remove();
    single.onload = single.onerror = single.onclick = null;
    const idx = Number(single.dataset.index);
    if (single.dataset.aid === id && Number.isInteger(idx) && !pool.has(idx)) pool.set(idx, single);
    else releaseImageEl(single);
  }
  const usePre = idx => {
    if (!preSelf || !Array.isArray(preSelf.els)) return null;
    const k = preSelf.els.findIndex(el => el.dataset.aid === id && Number(el.dataset.index) === idx);
    if (k < 0) return null;
    return preSelf.els.splice(k, 1)[0];
  };
  for (const host of [leftHost, mainHost, rightHost]) {
    if (host) for (const img of [...host.querySelectorAll('img')]) releaseImageEl(img);
  }
  for (const slot of slots) {
    if (slot.index < 0 || slot.index >= s.n) {
      if (!slot.main && slot.host) slot.host.hidden = true;
      continue;
    }
    const entry = s.j.images[slot.index] || {};
    const urls = galleryImageUrls(entry);
    let img = pool.get(slot.index) || usePre(slot.index);
    if (img) pool.delete(slot.index);
    else { img = makeGalleryImg(); img.dataset.aid = id; img.dataset.index = String(slot.index); }
    img.className = slot.main ? 'spread-image' : 'spread-side-image';
    img.dataset.aid = id;
    img.dataset.index = String(slot.index);
    img.dataset.slot = slot.kind;
    img.dataset.loaded = '0';
    img.dataset.failed = '';
    resetMediaInline(img);
    img.alt = '';
    img.referrerPolicy = 'no-referrer';
    img.decoding = 'async';
    img.onclick = null;
    if (slot.main) mainHost.appendChild(img);
    else { slot.host.hidden = false; slot.host.appendChild(img); }
    const currentSrc = img.getAttribute('src') || '';
    let startTry = urls.indexOf(currentSrc);
    if (startTry < 0) startTry = 0;
    img.dataset.try = String(startTry);
    const fail = () => {
      if (!spreadCurrent(id, token, version)) return;
      const k = parseInt(img.dataset.try || '0', 10) + 1;
      if (k < urls.length) {
        img.dataset.try = String(k);
        img.style.visibility = 'hidden';
        img.src = urls[k];
        return;
      }
      img.dataset.failed = '1';
      img.dataset.loaded = '0';
      img.style.visibility = 'hidden';
      if (slot.main) { img.style.display = 'none'; layoutImageSpread(); }
      else if (slot.host) slot.host.hidden = true;
    };
    const markLoaded = () => {
      if (!spreadCurrent(id, token, version)) return;
      if (!img.naturalWidth || !img.naturalHeight) { fail(); return; }
      img.dataset.loaded = '1';
      img.style.visibility = '';
      if (!slot.main && slot.host) slot.host.hidden = false;
      layoutImageSpread();
    };
    img.onload = markLoaded;
    img.onerror = fail;
    if (!urls.length) { fail(); continue; }
    if (currentSrc && urls.includes(currentSrc)) {
      if (img.complete && img.naturalWidth) markLoaded();
      else if (img.complete) { img.style.visibility = 'hidden'; img.src = urls[startTry]; }
      else img.style.visibility = 'hidden';
    } else {
      img.style.visibility = 'hidden';
      img.src = urls[0];
    }
  }
  for (const img of pool.values()) releaseImageEl(img);
  const bar = imgBar();
  if (bar) {
    bar.style.display = '';
    const n = bar.querySelector('.n');
    if (n) n.textContent = (s.spreadStart + 1) + '–' + (s.spreadStart + 2) + ' / ' + s.n;
  }
  syncGalleryButton();
  statBase = imgBase();
  setStat('');
  primeSelf();
  applyRot();
}
function renderSingleImage(){
  const scr = screenBox(); if (!scr || !imgState) return;
  const e = imgNow(); if (!e) return;
  const bar = imgBar();
  if (bar) { bar.style.display = ''; const n = bar.querySelector('.n');
             if (n) n.textContent = (imgState.i + 1) + ' / ' + imgState.n; }
  const reused = takeSpreadImage(scr, imgState.id, imgState.i);
  let im = scr.querySelector('img.vp:not(.spread-image)');
  if (reused && im && im !== reused) releaseImageEl(im);
  if (reused) im = reused;
  if (!im) {
    im = makeGalleryImg();
    scr.appendChild(im);
  }
  im.className = 'vp';
  resetMediaInline(im);
  im.alt = '';
  im.setAttribute('referrerpolicy', 'no-referrer');
  im.decoding = 'async';
  im.dataset.aid = imgState.id;
  im.dataset.index = String(imgState.i);
  im.onclick = () => imgToggleLive();
  const token = playToken, id = imgState.id;
  const urls = galleryImageUrls(e);
  const currentSrc = im.getAttribute('src') || '';
  let startTry = urls.indexOf(currentSrc);
  if (startTry < 0) startTry = 0;
  im.dataset.try = String(startTry);
  const show = () => {
    if (token !== playToken || String(playId) !== String(id) || !scr.contains(im) || !im.naturalWidth) return;
    noteWatch(id);
    im.style.visibility = ''; skipRun = 0; preFails = 0; paintBackdrop(); applyRot();
  };
  im.onload = show;
  im.onerror = () => {
    if (token !== playToken || String(playId) !== String(id) || !scr.contains(im)) return;
    const k = parseInt(im.dataset.try || '0', 10) + 1;
    if (k < urls.length) { im.dataset.try = String(k); im.style.visibility = 'hidden'; im.src = urls[k]; return; }
    onBadImage(id);
  };
  if (!urls.length) { onBadImage(id); return; }
  if (!currentSrc || !urls.includes(currentSrc)) {
    im.style.visibility = 'hidden';
    im.src = urls[0];
  } else if (im.complete && im.naturalWidth) {
    show();
  } else if (im.complete) {
    im.style.visibility = 'hidden';
    im.src = urls[startTry];
  } else {
    im.style.visibility = 'hidden';
  }
  imgLiveAuto();
  syncGalleryButton();
  statBase = imgBase();
  setStat('');
  applyRot();
}
function imgRender(){
  const scr = screenBox(); if (!scr || !imgState) return;
  imgState.renderVersion = (imgState.renderVersion || 0) + 1;
  if (imgState.spread) { renderImageSpread(); return; }
  renderSingleImage();
}
function toggleImageSpread(){
  if (!imgState || playBox.dataset.media !== 'gallery' || imgState.n < 2) return false;
  imgState.spread = !imgState.spread;
  if (imgState.spread) imgState.spreadStart = Math.min(imgState.i, imgState.n - 2);
  imgRender();
  return true;
}
function stepImageSpread(delta){
  const s = imgState;
  if (!s || !s.spread || s.n < 2) return false;
  const next = Math.max(0, Math.min(s.n - 2, s.spreadStart + delta));
  if (next === s.spreadStart) return false;
  s.spreadStart = next;
  s.i = next;
  imgRender();
  return true;
}
function imgStep(d){
  if (!imgState) return false;
  if (imgState.spread) return stepImageSpread(d);
  const i = imgState.i + d;
  if (i < 0 || i >= imgState.n) return false;     // 到头了：调用方去换条（末张 → 下一条）
  imgState.i = i;
  imgRender();
  primeSelf();
  return true;
}
// ---- 配乐（2026-10-11）：图集/实况帖 = 照片 + 一段配乐。进图片模式就自动放（循环），
// 关弹层/换条/换形态由 clearScreen 连 <audio> 一起拆掉。
// **不提供开关**（用户 2026-10-14：「不需要提供关闭配乐的功能」）：原来有「♪ 音乐」按钮 +
// M 键 + 「配乐开/关」状态行，现在全部删掉，只放、不给关。
function imgMusicEl(){ const s = screenBox(); return s ? s.querySelector('audio.imgmusic') : null; }
function imgMusicStart(j){
  const u = (j && j.music && j.music.url) || '';
  if (!u) return;
  let a = imgMusicEl();
  if (!a) { a = document.createElement('audio'); a.className = 'imgmusic'; screenBox().appendChild(a); }
  if (!a.dataset.aid || a.dataset.aid !== imgState.id) { a.dataset.aid = imgState.id; a.src = u; }
  a.loop = true;
  a.volume = volLevel; a.muted = volMuted;   // 配乐跟着侧栏音量走
  startPlay(a, imgState && imgState.id);     // 被自动播放策略拦了就静音兜底，别让配乐把整条卡住
}
// 实况动图的「播 / 停」：点画面或按空格。
// 注意：这个函数以前**只被引用、从来没有定义**（`im.onclick = () => imgToggleLive()` 那行
// 一跑就抛 ReferenceError，点图集里的图片直接没反应 —— 2026-10-14 发现并补上）。
// 没有动图的那张（纯静图）什么都不做，别报错。
function imgToggleLive(){
  if (imgState && imgState.spread) return;
  const scr = screenBox(); if (!scr) return;
  const v = scr.querySelector('video.vplive');
  if (!v) return;
  if (v.paused) { const p = v.play(); if (p && p.catch) p.catch(() => {}); }
  else v.pause();
}
// 实况的那张动图：**自动**循环播，不用按键（用户 2026-10-11：「实况动图，默认就是自己动啊」）。
// 静音：动图那段只有 3~5 秒、自带一段 aac；帖子的配乐是另一条几十秒的曲子 —— 两路一起放就成了
// 两个声音，所以这里压掉动图那路，声音统一交给配乐（配乐只放、不给关，见上）。
// 由 imgRender 调用：翻到哪张就播哪张的动图；翻到不带动图的就把它撤掉。
function imgLiveAuto(){
  if (!imgState) return;
  const scr = screenBox(); if (!scr) return;
  const e = imgNow();
  const cur = scr.querySelector('video.vplive');
  const want = e && e.live ? (imgState.id + ':' + imgState.i) : '';
  if (!want) { if (cur) { cur.pause(); cur.remove(); } return; }
  if (cur && cur.dataset.aid === want) {                 // 已经是这张了：确保在动
    const p = cur.play(); if (p && p.catch) p.catch(() => {});
    return;
  }
  if (cur) { cur.pause(); cur.remove(); }
  const v = document.createElement('video');
  v.className = 'vp vplive'; v.playsInline = true; v.controls = false;
  v.loop = true; v.muted = true; v.autoplay = true;
  v.setAttribute('referrerpolicy', 'no-referrer');
  v.style.objectFit = 'contain';
  v.style.visibility = 'hidden';
  v.dataset.aid = want;
  v.src = e.live.url;
  applyPlaybackRate(v);
  v.onloadeddata = () => { v.style.visibility = ''; };
  v.onerror = () => { v.remove(); };            // 动图取不到就退回看静图，不打断浏览
  scr.appendChild(v);
  const p = v.play(); if (p && p.catch) p.catch(() => {});
}
function onBadImage(id){
  // 图取不到 = 镜像挂了 / 签名过期 —— **临时**的（本地封面才真正是永久源），走 softBad，
  // 90 秒后自动可再试，别再像旧逻辑那样把「签名过期」当「这条没了」永久杀掉（刷太久池子被掏空的另一半来源）。
  markSoftBad(id); skipRun++;
  const nx = nextForPlay(id);
  if (!nx) { setBad('图片暂时无法加载，暂无下一条。请点「重试这一条」。', id); return; }
  if (skipRun > SKIP_MAX) { setBad('多条图片加载失败，已暂停。请稍后点「重试这一条」。', id); return; }
  setBad('图片暂时无法加载，已跳过');
  gotoPlay(nx);
}
function showImages(j, id){
  setRotEnabled(true);
  setVolEnabled(true);                 // 配乐 audio.imgmusic 由我们控制

  dropSlot(preSelf); preSelf = null;   // 只清当前条自己的旧预热；上下条（preFwd/preBwd）留着别砸
  clearScreen();
  hideCtlBar();                                   // 没有 <video>：藏自绘控制条
  const n = (j.images || []).length;
  if (!n) { imgState = null; onBadImage(id); return; }
  imgState = {id: id, j: j, i: 0, n: n, spread: false, spreadStart: 0, renderVersion: 0};
  playBox.dataset.media = 'gallery';
  imgMusicStart(j);                    // 图集/实况的「内容」就是照片 + 配乐（抖音也这么放）
  imgRender();
  primeSelf();
  ensurePreload(id);
  applyRot();
}
function preloadImage(entry, id){
  const url = entry && (entry.url || (entry.urls && entry.urls[0]));
  if (!url) return null;
  const img = new Image();
  img.referrerPolicy = 'no-referrer';
  img.dataset.aid = id;
  img.src = url;
  return img;
}
// 主画面负责当前张和实况。离屏只保留前一张、后两张的静图。
function primeSelf(){
  if (!imgState) return;
  const {id, j, i} = imgState;
  let keep;
  if (imgState.spread) {
    const inSpread = new Set();
    screenBox().querySelectorAll('.gallery-spread img').forEach(img => {
      if (img.dataset.aid === id && img.dataset.index !== undefined) inSpread.add(Number(img.dataset.index));
    });
    keep = [imgState.spreadStart - 2, imgState.spreadStart + 3]
      .filter(index => index >= 0 && index < imgState.n && !inSpread.has(index));
  } else {
    keep = [i + 1, i + 2, i - 1];
  }
  const slot = preSelf || {els: []};
  const retained = slot.els.filter(img => keep.includes(Number(img.dataset.index)) && img.dataset.aid === id);
  dropSlot({els: slot.els.filter(img => !retained.includes(img))});
  for (const index of keep) {
    if (retained.some(img => Number(img.dataset.index) === index)) continue;
    const img = preloadImage(j.images[index], id);
    if (!img) continue;
    img.dataset.index = index;
    preBoxEl().appendChild(img);
    retained.push(img);
  }
  slot.els = retained;
  preSelf = slot;
}
// ---- 放不出来的：标记 + 跳过（不卡、不露）----
// 「真没了」和「暂时拉不到」是两类，标法不一样（2026-11-06 用户报「刷太久视频没法显示」）：
//   * gone / nocodec / novideo —— **永久**：抖音明确说删了/转私密，或这个浏览器解不了这编码。
//     进 badIds，本会话跳过，gone 的还进回收站。
//   * media2 / media4（源取不到）—— **临时**：多半是直链签名过期 / 镜像 403 / CDN 抖动，
//     重新 resolve 一次拿新链大概率就好。进 softBad（90 秒复活），**不进 badIds** —— 旧逻辑
//     把它们永久标死，刷得越久误杀越多，池子被掏空后整批都「放不出来」，只能刷新救。
function onBadVideo(id, code, isTransient){
  if (isTransient) markSoftBad(id); else markBad(id);
  skipRun++;
  const v = screenBox().querySelector('video.vp:not(.vplive)');
  if (v && v.dataset.aid === id) v.style.visibility = 'hidden';   // 坏画面立刻藏起来，连一帧都不留
  if (preFwd && preFwd.id === id) { dropSlot(preFwd); preFwd = null; }
  if (preBwd && preBwd.id === id) { dropSlot(preBwd); preBwd = null; }
  const nx = nextForPlay(id);                    // 已经跳过坏条目（playable 过滤）
  // 「有数据但解不出画面」和「这条没了」是两回事，别混成一句话
  const why = (code === 'nocodec')
    ? '当前播放器不支持此编码（H.265）'
    : (code === 'stuck')
      ? '加载失败，已重试一次'
      : (isTransient)
        ? '视频暂时无法加载'
        : '视频无法播放，可能已删除或设为私密';
  if (!nx) { setBad(why + '。暂无下一条，请点「重试这一条」。', id); return; }
  if (skipRun > SKIP_MAX) {
    setBad(isTransient
      ? '多条视频加载失败，已暂停。请稍后点「重试这一条」。'
      : '连续 ' + skipRun + ' 条播放失败，已暂停。请检查服务或登录状态。', id);
    return;
  }
  setBad(why + '，已跳过');
  gotoPlay(nx);
}
// ---- 播完怎么办 ----
function onEnded(){
  if (playMode === 'loop') {
    const v = curVideo();
    if (v) { v.currentTime = 0; startPlay(v, playId); }   // 重播也可能被自动播放策略拦，走统一入口
    return;
  }
  const t = nextForPlay(playId);            // 顺序：下一条（跨批自动接）；漫游：随机那条（已预载，瞬间切）
  if (!t) {
    setStat(playMode === 'roam' ? '漫游 · 池子里能播的都看过了'
           : (searching() ? '搜索结果到头了' : '整个库到最后一条了'));
    return;
  }
  gotoPlay(t);
}
function setMode(m){
  playMode = m;
  document.querySelectorAll('#iMode button').forEach(b =>
    b.setAttribute('aria-pressed', b.dataset.mode === m ? 'true' : 'false'));
  // 三种模式都维持预载：seq = 下一条；loop / roam = 上 + 下（换方向按 ←/→ 都不卡）
  clearPreload(true);                   // 模式只改变相邻目标，当前图集自身资源继续保留
  if (m === 'roam') {
    // 进漫游：从当前这条开始记路径（刚开始没得「回」），抽过的清空 = 新一轮
    roamSeen = new Set(playId ? [playId] : []);
    roamNext = null;                    // 上一轮抽的那条作废，重新抽
    roamHist = playId ? [playId] : [];
    roamRound = 1; roamPlayed = 0;
  } else {
    roamNext = null;                    // 离开漫游：别把「随机的下一条」带进顺序模式
  }
  if (playId) ensurePreload(playId);
}
function cycleMode(){ setMode(MODE_NEXT[playMode] || 'seq'); }
// ---- 预载下一条 ----
// fresh=1 时带上服务端「跳过本地 25 分钟缓存、重新取一遍直链」：直链签名会过期，
// media4 之后重取必须拿**新签名**的链，命中旧缓存等于拿同一条坏链再撞一次白试。
function resolveUrl(id, fresh){
  const qs = 'aweme_id=' + encodeURIComponent(id) + (fresh ? '&fresh=1' : '') + '&t=' + Date.now();
  return bridgeFetch(RESOLVER + '/resolve?' + qs).then(r => r.json());
}
function preBoxEl(){
  if (!preBox) { preBox = document.createElement('div'); preBox.id = 'prebox'; document.body.appendChild(preBox); }
  return preBox;
}
function dropSlot(p){
  if (!p) return;
  for (const el of p.els) {
    el.onended = el.onplaying = el.onerror = el.onload = null;
    if (el.parentNode) el.parentNode.removeChild(el);
    try { el.removeAttribute('src'); el.load(); } catch (e) {}   // 断开 = 停止缓冲，别占着带宽
  }
}
let preloadGeneration = 0;    // 清理或新一批预载使旧异步任务失效
function clearPreload(keepSelf = false){
  preloadGeneration++;
  dropSlot(preFwd); dropSlot(preBwd);
  preFwd = preBwd = null;
  if (!keepSelf) { dropSlot(preSelf); preSelf = null; }
}
function statPreloaded(){
  const s = [];
  if (preFwd) s.push('下一条已预载');
  if (preBwd) s.push('上一条已预载');
  const ready = preSelf ? preSelf.els.filter(img => img.complete && img.naturalWidth).length : 0;
  if (ready) s.push('本条 ' + ready + ' 张已预载');
  return s.join(' · ');
}
// 取走某方向预载槽里的**主视频**元素（搬进画面复用它已缓冲的字节）。
// 只有视频形态的槽才有主 <video>；图集/实况靠浏览器隐式缓存，不显式 take。
// 取走后该方向槽作废（主视频用完了，槽里其余的对该条没意义）。
function takePreMain(id){
  const pair = preFwd && preFwd.id === id ? preFwd
           : (preBwd && preBwd.id === id ? preBwd : null);
  if (!pair) return null;
  // 2026-10-28：预载时已经报错的槽直接作废 —— 以前照样把坏元素搬进画面，
  // 于是拿到一个 readyState=0 的 <video>：藏起来、play() 被拒、也不跳过（看着像卡死）。
  if (pair.dead) { dropSlot(pair); if (preFwd === pair) preFwd = null; else preBwd = null; return null; }
  const main = pair.els[0];
  if (!main || main.tagName !== 'VIDEO' || main.error) return null;
  // main 留着（调用方会把它从 preBox 搬进画面）；槽里其余元素拆掉
  for (const el of pair.els) if (el !== main) {
    el.onended = el.onplaying = el.onerror = el.onload = null;
    if (el.parentNode) el.parentNode.removeChild(el);
    try { el.removeAttribute('src'); el.load(); } catch (e) {}
  }
  if (preFwd === pair) preFwd = null; else preBwd = null;
  return main;
}
// 相邻图集只预载首张静图。视频仍可直接搬进画面复用。
function primeSlot(want, j, slotName){
  if (!(j && j.ok) || playId === null) return;
  const isImg = (j.kind === 'album' || j.kind === 'image' || j.kind === 'live');
  const p = {id: want, meta: j, els: []};
  if (isImg) {
    const img = preloadImage(j.images && j.images[0], want);
    if (img) p.els.push(img);
  } else {
    // 视频：静音预载（真播时复用这个元素、去掉 muted）
    // 2026-10-28：预载失败必须留痕 —— 以前设完 src 就没人管，坏元素照样被 takePreMain
    // 搬进画面，于是「画面永久黑屏、也不跳过」（漫游随机抽老视频时最容易撞上）。
    const el = document.createElement('video');
    el.preload = 'auto'; el.muted = true; el.playsInline = true; el.dataset.aid = want;
    el.setAttribute('referrerpolicy', 'no-referrer');
    el.onerror = () => {                  // 先挂 handler 再设 src：否则错误事件早于 handler
      p.dead = true;
      try { el.removeAttribute('src'); el.load(); } catch (e) {}
    };
    el.src = j.url; el.load();
    p.els.push(el);
  }
  for (const el of p.els) preBoxEl().appendChild(el);
  (slotName === 'fwd' ? (preFwd = p) : (preBwd = p));
}
function ensurePreload(id){
  const generation = ++preloadGeneration;
  const session = playToken;
  const isCurrent = () => generation === preloadGeneration && session === playToken && playId === id;
  // 顺序：下一条（跨批时 = 下一批第一条）；循环 / 漫游：上一条 + 下一条（都预热，换方向不卡）。
  // 漫游的「下一条」是抽好的那条（roamNextFor 保证不重抽），所以预载的就是真播的那条。
  const fwd = (nextForPlay(id) || {}).id;
  const bwd = ((playMode === 'loop' || playMode === 'roam') ? (prevForPlay(id) || {}).id : null);
  if (!fwd && preFwd) { dropSlot(preFwd); preFwd = null; }
  if (!bwd && preBwd) { dropSlot(preBwd); preBwd = null; }
  if (!fwd && !bwd) {
    clearPreload(true);
    setStat(playMode === 'roam' ? '漫游 · 这一轮能播的都看过了' : '已经到最后一条');
    return;
  }
  // 两个方向各自要一份完整的 meta（图集/实况要全张 + 实况 + 配乐，视频要主 url）
  const jobs = [];
  if (fwd && !(preFwd && preFwd.id === fwd)) {
    dropSlot(preFwd); preFwd = null;
    jobs.push({dir: 'fwd', want: fwd});
  }
  if (bwd && !(preBwd && preBwd.id === bwd)) {
    dropSlot(preBwd); preBwd = null;
    jobs.push({dir: 'bwd', want: bwd});
  }
  if (!jobs.length) { // 两个方向都已就位
    setStat(roamTag() + ((fwd ? '下一条已预载' : '') + (bwd ? ' · 上一条已预载' : '') || ''));
    return;
  }
  setStat(roamTag() + '正在预载…');
  const wait = [];
  for (const jb of jobs) {
    wait.push(resolveUrl(jb.want).then(j => {
      // 关闭、重开同一条、清理或重启预载后，旧响应一律作废
      if (!isCurrent()) return;
      if (!j || !j.ok) {
        // 预载失败（签名过期 / 已删）：漫游抽好的「下一条」如果是它，作废重抽一次，
        // 不然整轮漫游都卡在这条取不到的条目上（以前这里静默留个空槽，表现就是「不动了」）。
        if (jb.dir === 'fwd' && playMode === 'roam' && roamNext && roamNext.id === jb.want) {
          roamNext = null;
          if (preRoamRetry < 2) {
            preRoamRetry++;
            setTimeout(() => { if (isCurrent()) ensurePreload(id); }, 0);
          }
        }
        return;
      }
      preRoamRetry = 0;
      primeSlot(jb.want, j, jb.dir);
    }).catch(() => {}));
  }
  Promise.all(wait).then(() => {
    if (!isCurrent()) return;
    const doneF = preFwd ? '下一条已预载' : '';
    const doneB = preBwd ? ' · 上一条已预载' : '';
    setStat(roamTag() + (doneF || doneB || ''));
  });
}
function pingResolver(ms){
  const ctl = ('AbortController' in window) ? new AbortController() : null;
  const t = setTimeout(() => { if (ctl) ctl.abort(); }, ms || 1200);
  const opt = ctl ? {signal: ctl.signal} : {};
  return bridgeFetch(RESOLVER + '/ping?t=' + Date.now(), opt)
    .then(r => r.json()).then(() => { clearTimeout(t); return true; })
    .catch(() => { clearTimeout(t); return false; });
}
// 让 Windows 隐藏窗口起解析服务。带冷却的重试：真拉起了返回 true；
// 冷却没到（刚试过）返回 false —— 调用方据此决定「再等等」还是「直接用官方 iframe 兜底」。
function startResolver(){
  if (Date.now() - resolverAskedAt < RESOLVER_COOLDOWN_MS) return false;
  resolverAskedAt = Date.now();
  setStatus('正在启动解析服务…');
  launchBridge('tiktokbridge:play');     // 交给 Windows：隐藏窗口起 play_resolve.py
  return true;
}
function playMedia(id, d){
  const token = ++playToken;
  hideCtlBar();
  // 全屏元素是画面里那个 <video> 时**不能在这里清屏**：一清就退出全屏（见 showVideo 的注释）。
  // 留着它继续播到最后一步再换 src，顺带也没了切换时的黑屏空档。
  const feNow = document.fullscreenElement;
  if (!(feNow && feNow.tagName === 'VIDEO' && screenBox().contains(feNow))) clearScreen();
  hideCtlBar();
  setStatus('正在取直链…');
  // 2026-11-06 加 `fresh` 重载：软坏名单里的条目再播时**跳过 25 分钟本地缓存**重取一遍直链
  // （签名可能已过期，拿缓存里的旧链等于原样再撞一次 403 白试）。
  const go = () => resolveUrl(id, isSoftBad(id))    // 软坏名单里的：直接 fresh 重取（跳过 25min 旧缓存）
    .then(j => {
      if (token !== playToken) return;
      if (j && j.ok && j.url) {
        resolverUp = true;
        softBad.delete(id);                            // 重新取成功了：软坏名单除名
        _plog('mode', { id: id, mode: 'direct', kind: j.kind, gear: j.gear, h: j.h });
        // 图集/单图/实况都不是视频：自己渲染（见 showImages 的注释）。
        // 实况（live）**也先给静图** —— 用户 2026-10-11：「实况应该提供直接选照片的功能，
        // 现在这种形式太麻烦了」（原来直接播那段 3~5 秒 mp4、播完就跳下一条）。想看动的那一下：
        // 空格 / 点画面，见 imgToggleLive。
        if (j.kind === 'album' || j.kind === 'image' || j.kind === 'live') { showImages(j, id); return; }
        showVideo(j, id); return;
      }
      // 已删 / 所有镜像都出不来字节：**不退回官方播放器**（那会露出「当前内容无法播放」），直接跳过
      if (j && j.err === 'gone') { onBadVideo(id, 'gone'); return; }
      if (j && j.err === 'unavailable') { onBadVideo(id, 'unavailable', true); return; }
      const why = (j && j.err === 'cookie') ? '登录态过期，跑一次「更新库」' : '直链取不到';
      _plog('mode', { id: id, mode: 'iframe', err: (j && j.err) || '', play_ms: Math.round(performance.now() - tOpen) });
      showFrame(id, '官方播放器 · ' + why);
    })
    // 只降级**当前这一条**：resolverUp 回 null（待重试），下一条点击会重新 ping/拉起，
    // 而不是整页从此都走官方 iframe（旧行为）。
    .catch(() => { if (token !== playToken) return; resolverUp = null;
                   _plog('mode', { id: id, mode: 'iframe', err: 'noservice', play_ms: Math.round(performance.now() - tOpen) });
                   showFrame(id, '官方播放器 · 解析服务没接上（下一条会自动重试）'); });

  const connect = () => {
  if (token !== playToken) return;
  if (resolverUp === true) { go(); return; }
  // 2026-10-11 修「一粘到底」：false 不再等于「这一页废了」——
  //   · 冷却已到：重新拉起服务，往下走（ping + 轮询）
  //   · 冷却没到：刚试过，多半是真起不来 → 立刻退回官方 iframe，别让你对着空画面等 10 秒
  if (resolverUp === false && !startResolver()) {
    _plog('mode', { id: id, mode: 'iframe', err: 'cooldown', play_ms: Math.round(performance.now() - tOpen) });
    showFrame(id, '官方播放器 · 解析服务不在（点一下画面开始播）');
    return;
  }
  pingResolver().then(ok => {
    if (token !== playToken) return;
    if (ok) { resolverUp = true; go(); return; }
    startResolver();
    let tries = 0;
    const tick = () => {
      if (token !== playToken) return;
      pingResolver(900).then(up => {
        if (token !== playToken) return;
        if (up) { resolverUp = true; go(); return; }
        if (++tries < 20) { setTimeout(tick, 500); return; }      // wscript/pwsh 起腿慢时给够时间（10 秒）
        resolverUp = null;                                        // 不粘死：下一条点击会再试
        showFrame(id, '官方播放器 · 解析服务起不来（点一下画面开始播；下一条会自动重试）');
      });
    };
    setTimeout(tick, 700);
  });
  };
  if(window.bridgeServicesReady){
    setStatus('本地服务正在后台准备…');
    window.bridgeServicesReady().then(connect).catch(error=>{
      if(token===playToken)setStatus(error.message+' 可重新点击播放重试。');
    });
  }else connect();
}
/* 旋转：少数上传者把横版素材塞进竖版画布。**只按单个视频记**（2026-10-31 用户要求）：
   用户原话「记忆只针对单个视频，不要影响其他视频」—— 上一版的全局默认角度会串味，
   A 转了 90°，B 开播也跟着歪，所以那套删了。现在是 aweme_id -> 角度 的持久化表：
     · rotMap —— 本次会话里转过的（含临时转、还没点记住的）；
     · rotKeep —— 点过 ⇲ 的，随个人数据保留。
   两个都不做任何自动猜测，全是手动点出来的。 */
const ROT_KEY = 'bridge.rot.per';
function readRotKeep(){
  const keep = Object.create(null);
  try {
    const raw = JSON.parse(readPersonalSetting(ROT_KEY) || '{}');
    if (personalObject(raw)) for (const [id, angle] of Object.entries(raw)) {
      const v = parseInt(angle, 10);
      if (v === 90 || v === 180 || v === 270) keep[id] = v;
    }
  } catch (e) {}
  return keep;
}
const rotMap = new Map();
let rotKeep = readRotKeep();
let playRot = 0;
function saveRotKeep(id){
  try {
    if (personalAccount) {
      const angle = rotKeep[id];
      changePersonalField('settings', current => {
        const rotation = {...current?.rotation};
        if (angle) rotation[id] = angle;
        else delete rotation[id];
        return {...current, rotation};
      });
    } else writePersonalSetting(ROT_KEY, Object.keys(rotKeep).length ? JSON.stringify(rotKeep) : null);
  } catch (e) { toast('旋转偏好未保存。'); }
}
function rotKeepFor(id){ const v = rotKeep[id]; return (v === 90 || v === 180 || v === 270) ? v : 0; }
function rotTarget(){
  const scr = screenBox(); if (!scr) return null;
  if (imgState && imgState.spread) return scr.querySelector('.gallery-spread');
  return scr.querySelector('video.vp:not(.vplive), img.vp:not(.spread-image)');
}
function applyRot(){
  if (imgState && imgState.spread) { layoutImageSpread(); return; }
  const el = rotTarget(); if (!el) return;
  if (!playRot) {
    el.style.left = ''; el.style.top = ''; el.style.right = ''; el.style.bottom = '';
    el.style.width = ''; el.style.height = ''; el.style.transform = '';
    return;
  }
  const w = el.videoWidth || el.naturalWidth || 0;
  const h = el.videoHeight || el.naturalHeight || 0;
  const scr = screenBox();
  if (!w || !h || !scr) return;
  const cw = scr.clientWidth, ch = scr.clientHeight;
  const swap = playRot % 180 !== 0;
  const dw = swap ? h : w, dh = swap ? w : h;
  const s = Math.min(cw / dw, ch / dh);
  el.style.left = '50%'; el.style.top = '50%';
  el.style.right = 'auto'; el.style.bottom = 'auto';
  el.style.width = (w * s) + 'px'; el.style.height = (h * s) + 'px';
  el.style.transform = 'translate(-50%,-50%) rotate(' + playRot + 'deg)';
}
function setRot(angle, id){
  playRot = ((angle % 360) + 360) % 360;
  if (id) { if (playRot) rotMap.set(id, playRot); else rotMap.delete(id); }
  applyRot();
  paintRotKeep();                     // 角度一变，「记住」按钮的按下态跟着走
}
function cycleRot(){
  if (!rotTarget()) { if (playBox.classList.contains('on')) toast('官方播放器不支持旋转'); return; }
  setRot(playRot + 90, playId);
}
/* 按钮表示「这一个视频已经记住了当前角度」。只跟 playId 走，跟别的视频无关。
   官方 iframe 兜底时按钮禁用，但状态照画，免得回到直链后顶着旧状态。 */
function paintRotKeep(){
  const b = document.getElementById('plrotkeep'); if (!b) return;
  const kept = rotKeepFor(playId);
  const on = kept !== 0 && playRot === kept;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.title = on
    ? '这条已经记住转 ' + kept + '° —— 点一下取消'
    : '只记住这一条：把当前角度 ' + (playRot ? playRot + '°' : '0°') + ' 设为默认（其他视频不受影响）';
}
/* 只给 id 这一个视频写角度；angle=0 就是删掉它的记录。 */
function setRotKeep(id, angle){
  const a = ((angle % 360) + 360) % 360;
  if (!id) return;
  if (a === 90 || a === 180 || a === 270) rotKeep[id] = a;
  else delete rotKeep[id];
  saveRotKeep(id);
  paintRotKeep();
}
/* 点 ⇲：这条已记住当前角度 → 取消（画面转正）；否则记住当前角度。 */
function toggleRotKeep(){
  if (!rotTarget()) { if (playBox.classList.contains('on')) toast('官方播放器不支持旋转'); return; }
  if (!personalEditAllowed()) return;
  const id = playId;
  const kept = rotKeepFor(id);
  if (kept !== 0 && playRot === kept) {
    setRotKeep(id, 0);
    if (playRot !== 0) setRot(0, id);
    toast('已取消旋转记忆');
  } else if (playRot === 0) {
    setRotKeep(id, 0);
    toast('已恢复默认角度');
  } else {
    setRotKeep(id, playRot);
    toast('已记住本条旋转角度：' + playRot + '°');
  }
}
function setRotEnabled(on){
  const b = document.getElementById('plrot');
  if (b) { b.disabled = !on; b.title = on ? '旋转画面（R）' : '官方播放器不支持旋转'; }
  const k = document.getElementById('plrotkeep');
  if (k) k.disabled = !on;
  if (k && !on) k.title = '官方播放器不支持旋转';
  if (on) paintRotKeep();
}
document.getElementById('plrot').onclick = cycleRot;
document.getElementById('plrotkeep').onclick = toggleRotKeep;
paintRotKeep();     // 初始角度要立刻反映在按钮上

const playerViewport = playBox.querySelector('.screen');
const playerHud = document.getElementById('playerHud');
const playerMore = document.getElementById('playerMore');
const playerMoreBtn = document.getElementById('plmore');
if (playerHud) new ResizeObserver(applyRot).observe(screenBox());
function focusPlayer(){ (playerHud ? playerViewport : document.getElementById('plclose')).focus({preventScroll:true}); }
let playerOperationMode = false;
let hudIdleTimer, hudFadeTimer;
let hudDrag = null;
const hudReducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const hudControls = 'button,select,input,.player-panel,.clip-pick,#plvol';
function playerHudVisible(){ return playBox.classList.contains('show-controls'); }
function topDialogOpen(){
  if (document.querySelector('dialog[open]')) return true;
  return ['modal','modal2','modal3','catrule','set','posPop'].some(id =>
    document.getElementById(id)?.classList.contains('on'));
}
function togglePlayerControls(){
  if (!playerHud || !playBox.classList.contains('on')) return;
  setPlayerHud(!playerHudVisible());
}
function showPlayerHud(){
  clearTimeout(hudFadeTimer);
  playerHud.hidden = false;
  playerHud.inert = false;
  playBox.classList.add('show-controls');
}
function hidePlayerHud(animate){
  clearTimeout(hudFadeTimer);
  if (playerHud.contains(document.activeElement)) focusPlayer();
  playBox.classList.remove('show-controls');
  playerHud.inert = true;
  if (animate && !hudReducedMotion.matches) {
    hudFadeTimer = setTimeout(() => { playerHud.hidden = true; }, 150);
  } else playerHud.hidden = true;
}
function scheduleHudFade(){
  clearTimeout(hudIdleTimer);
  if (!playerOperationMode || !playerHudVisible()) return;
  if (topDialogOpen()) return;
  const playing = Array.from(screenBox().querySelectorAll('video:not(.vplive),audio')).some(media => !media.paused && !media.ended);
  if (!playing || hudDrag || (playerHud.hasAttribute('data-keyboard') && playerHud.contains(document.activeElement)) ||
      playerHud.querySelector(`:is(${hudControls}):hover,.player-panel:not([hidden])`)) return;
  hudIdleTimer = setTimeout(() => {
    const speed = document.getElementById('plspeed');
    // The native picker can outlive pointer hover without changing the value.
    const waitForPicker = () => {
      if (speed.matches(':open')) hudIdleTimer = setTimeout(waitForPicker, 100);
      else scheduleHudFade();
    };
    if (speed.matches(':open')) waitForPicker();
    else hidePlayerHud(true);
  }, 3000);
}
function setPlayerHud(visible){
  if (!playerHud) return;
  playerOperationMode = visible;
  if (visible){
    showPlayerHud();
    scheduleHudFade();
    return;
  }
  clearTimeout(hudIdleTimer);
  clearHudDrag();
  if (!playerHud.hidden){
    closeClipPicker();
    setPlayerMore(false);
    const comments = document.getElementById('commentsToggle');
    if (comments?.getAttribute('aria-expanded') === 'true') comments.click();
    focusPlayer();
  }
  hidePlayerHud(false);
}
// Ctrl 单击切换操作面板：按下只记录，松开确认本次没有参与任何组合/鼠标操作。
const ctrlGesture = {code: null, allowed: false, playId: null, token: null};
function ctrlTargetAllowed(target){
  if (!(target instanceof Element) || !playBox.classList.contains('on') || !playerHud) return false;
  if (topDialogOpen()) return false;
  if (target.isContentEditable || target.closest('input,textarea,select,[role="textbox"],#playerFramePreview')) return false;
  return true;
}
function cancelCtrlGesture(){ ctrlGesture.code = null; ctrlGesture.allowed = false; }
function cancelCtrlIfPending(){ if (ctrlGesture.code) cancelCtrlGesture(); }
window.addEventListener('keydown', e => {
  if (e.code !== 'ControlLeft' && e.code !== 'ControlRight') { cancelCtrlIfPending(); return; }
  if (e.repeat) return;
  if (ctrlGesture.code) { cancelCtrlGesture(); return; }
  ctrlGesture.code = e.code;
  ctrlGesture.allowed = ctrlTargetAllowed(e.target) && !e.shiftKey && !e.altKey && !e.metaKey &&
    !e.isComposing && e.keyCode !== 229;
  ctrlGesture.playId = playId;
  ctrlGesture.token = playToken;
}, true);
window.addEventListener('keyup', e => {
  if (e.code !== 'ControlLeft' && e.code !== 'ControlRight') return;
  const pending = ctrlGesture;
  if (pending.code !== e.code) { cancelCtrlIfPending(); return; }
  const allowed = pending.allowed && !e.shiftKey && !e.altKey && !e.metaKey &&
    !e.isComposing && e.keyCode !== 229 && playBox.classList.contains('on') &&
    playId === pending.playId && playToken === pending.token &&
    ctrlTargetAllowed(e.target);
  cancelCtrlGesture();
  if (allowed) togglePlayerControls();
}, true);
window.addEventListener('blur', cancelCtrlIfPending);
document.addEventListener('visibilitychange', () => { if (document.hidden) cancelCtrlIfPending(); });
window.addEventListener('compositionstart', cancelCtrlIfPending, true);
for (const type of ['pointerdown','mousedown','touchstart','wheel']) {
  window.addEventListener(type, cancelCtrlIfPending, {capture:true, passive:true});
}
document.addEventListener('bridge:playchange', cancelCtrlIfPending);
document.addEventListener('bridge:playclose', cancelCtrlIfPending);
function clearHudDrag(event){
  if (!hudDrag || (event && event.pointerId !== hudDrag.pointerId)) return;
  hudDrag.target.closest('#plvol')?.removeAttribute('data-dragging');
  hudDrag = null;
  scheduleHudFade();
}
function setPlayerMore(visible, restoreFocus = false){
  if (!playerMore || playerMore.hidden === !visible) return;
  const comments = document.getElementById('commentsToggle');
  if (visible && comments?.getAttribute('aria-expanded') === 'true') comments.click();
  playerMore.hidden = !visible;
  playerMoreBtn.setAttribute('aria-expanded', String(visible));
  if (restoreFocus) playerMoreBtn.focus({preventScroll:true});
}
function dockPlayerNotices(target){
  for (const el of [document.getElementById('toast'), freshPill, diagEl]){
    if (el && el.parentElement !== target) target.append(el);
  }
}
let playReturnFocus = null;
let playReturnCard = null;
let playReturnView = null;
let watchSession;
function noteWatch(id, video){
  if (!watchSession || watchSession.id !== id || playId !== id) return;
  if (video && watchSession.video !== video){
    watchSession.video = video;
    watchSession.token = playToken;
  }
  if (watchSession.started) return;
  watchSession.started = true;
  if (video && personalAccount && personalReady){
    const position = personalData.progress?.[id]?.position;
    if (Number.isFinite(position) && position >= 3 && position < video.duration - 1) video.currentTime = position;
    watchSession.position = Math.floor(video.currentTime);
  }
  recordRecent(id);
}
function saveWatchProgress(force, ended = false){
  const watch = watchSession;
  if (!personalAccount || !watch?.video || watch.id !== playId || watch.token !== playToken) return;
  const {video, id} = watch;
  if (!Number.isFinite(video.duration) || !Number.isFinite(video.currentTime) || video.seeking) return;
  const position = ended || video.currentTime >= video.duration - 1 ? 0 : Math.floor(video.currentTime);
  const last = watch.position ?? 0;
  if (force ? last === position && !ended : Math.abs(position - last) < 5) return;
  watch.position = position;
  const duration = video.duration;
  changePersonalField('progress', current => {
    const progress = {...current};
    if (position >= 3) progress[id] = {position, duration};
    else delete progress[id];
    return progress;
  });
}
function openPlay(id, fullscreen = false){
  const d = itemOf(id); if (!d) return;
  const opening = !playBox.classList.contains('on');
  if (opening){
    playReturnFocus = document.activeElement;
    const card = playReturnFocus && playReturnFocus.closest('#grid .card');
    playReturnCard = card ? {id:card.dataset.id, action:playReturnFocus.dataset.action} : null;
    playReturnView = fullscreen ? {
      tab, key: viewKey(), batch: ST[tab].batch, y: window.scrollY,
      width: window.innerWidth, height: window.innerHeight,
      anchor: card ? {id: card.dataset.id, top: card.getBoundingClientRect().top} : captureAnchor(),
      focus: card?.dataset.id || id
    } : null;
  }
  saveWatchProgress(true);
  watchSession = {id};
  closeClipPicker(!opening);
  tOpen = (typeof performance !== 'undefined' ? performance.now() : Date.now());  // 打点起点
  playId = id; ST[tab].focus = id;
  playRot = rotMap.has(id) ? rotMap.get(id) : rotKeepFor(id);   // 只看这一条自己的记录
  paintRotKeep();      // 换条就得重画：别让上一条的「已记住」留在按钮上
  if (playMode === 'roam') roamMark(id);   // 漫游：记下路径，← 才能回到刚才那条
  playBox.classList.add('on');
  document.body.classList.add('playon');
  if (opening){
    dockPlayerNotices(playerViewport);
    setPlayerMore(false);
    setPlayerHud(false);
    focusPlayer();
    // Request before any resolver or media promise loses the library gesture.
    if (fullscreen) enterPlayerFullscreen();
  }
  playMedia(id, d);                // 直链优先（一点就播），拿不到才退回官方 iframe
  document.getElementById('pltag').textContent = organizeQueue ? organizeQueue.title : LABEL[tab];
  document.getElementById('plexc').hidden = (tab !== 'hot') || !!authorMode || !!organizeQueue;   // 作者模式只读，不露移出
  // 文案和标签拆开两块（视觉分层 + 方便复制/查找）：正文可点复制整段，
  // 标签是 lavender chip（点单个 chip 复制，行尾 ⧉ 复制全部）
  setSideText(document.getElementById('ptext'), document.getElementById('ptags'), d.desc);
  const title = document.getElementById('playerTitle');
  const author = document.getElementById('playerAuthor');
  if (title) {
    title.textContent = splitDesc(d.desc).text || d.desc || '无标题';
    title.title = title.textContent;
  }
  if (author) author.textContent = d.author ? '@' + d.author : '';
  paintAuthorRow(d);
  // 分类页的时间窗是按**发布月**算的（重看池按发布排序更顺），所以这一行写清楚"发布于"，
  // 别让人以为这条是 10-24 才被收藏进来的。
  document.getElementById('plwin').textContent = organizeQueue ? (d.publish || '发布时间未知') : LABEL[tab] + ' ' +
    (tab === 'hot' && d.time_window ? '发布 ' + d.time_window + (d.sources ? ' · 原' + d.sources : '')
                                    : (d.window || '时间未知'));
  document.getElementById('plpub').textContent = (d.publish || '—');
  document.getElementById('plexc').onclick = () => {
  if (tab !== 'hot' || authorMode || !playId) return;
  const id = playId;
  closePlay();
  excCard(id);
};
document.getElementById('plopen').onclick = () => openDouyin(id);
  // 复制链接：和右栏文案 / 标签一个手感（点了闪一下「✓ 已复制」）
  const lk = document.getElementById('pllink');
  lk.onclick = () => copyText(d.url || ('https://www.douyin.com/video/' + id)).then(ok => {
    lk.textContent = ok ? '✓ 已复制' : '复制失败';
    setTimeout(() => { lk.textContent = '复制链接'; }, 900);
  });
  // 网格里的高亮跟着走（关掉时一眼看见看到哪条了）—— 只改 class：
  // 顺序 / 漫游播放时每换一条都会走到这儿，684 张那批整块重建一次就是 20ms
  paintFocus();
  document.dispatchEvent(new CustomEvent('bridge:playchange', {detail:{id:String(id)}}));
}
function closePlay(nativeFullscreenExit = false){
  saveWatchProgress(true);
  watchSession = null;
  playSpaceDown = false;
  dropAuthorMode();                 // 关播放层 = 也离开作者模式（只还原状态，不重开那条）
  playToken++;                     // 关闭后晚到的解析响应不得重建画面
  playId = null;
  document.dispatchEvent(new CustomEvent('bridge:playclose'));
  closeClipPicker();
  setPlayerMore(false);
  setPlayerHud(false);
  dockPlayerNotices(document.body);
  // 全屏子树外的网格暂时不可聚焦，等浏览器真正退出全屏再归还焦点。
  const exiting = playBox.contains(document.fullscreenElement) ? exitPlayerFullscreen() :
    nativeFullscreenExit === true ? Promise.resolve() : null;
  cancelWatchdog();
  playBox.classList.remove('on');
  document.body.classList.remove('playon');
  clearScreen();                    // 停播：iframe / <video> / 图集 <img> 一起拆（不留后台声音）
  clearPreload();                   // 预载也跟着停：别在后台接着缓冲
  imgState = null;
  const returnFocus = playReturnFocus, returnCard = playReturnCard, view = playReturnView;
  playReturnFocus = null; playReturnCard = null; playReturnView = null;
  const token = playToken;
  const restore = () => {
    if (token !== playToken || playId) return;
    let focusedCard;
    if (view && tab === view.tab && viewKey() === view.key){
      if (ST[tab].batch !== view.batch) setBatch(view.batch, false);
      ST[tab].focus = view.focus;
      focusedCard = paintFocus();
      if (!restoreAnchor(view.anchor)) window.scrollTo({top: view.y, behavior:'instant'});
    }
    let back = returnFocus?.isConnected ? returnFocus : null;
    if (!back && returnCard){
      const card = document.querySelector('#grid .card[data-id="' + CSS.escape(returnCard.id) + '"]');
      if (card){
        showFeedCard(card);
        back = card.querySelector('[data-action="' + returnCard.action + '"]') || card.querySelector('.shot-play');
      }
    }
    if (view && focusedCard && !returnCard) back = focusedCard.querySelector('.shot-play') || back;
    if (!back && returnCard) back = document.querySelector('#grid .card .shot-play') || document.getElementById('search');
    back?.focus({preventScroll:true});
  };
  if (exiting && view){
    // DOM fullscreen exits before WebView2 restores the native window's size.
    exiting.then(() => {
      const deadline = performance.now() + 500;
      const restoreWhenResized = () => {
        if (token !== playToken) return;
        if ((window.innerWidth === view.width && window.innerHeight === view.height) || performance.now() >= deadline){
          restore();
          return;
        }
        requestAnimationFrame(restoreWhenResized);
      };
      requestAnimationFrame(restoreWhenResized);
    });
  } else if (exiting) exiting.then(restore);
  else restore();
}
function stepPlay(delta){                 // 手动换条也走同一套：批边界自动跨，只有库头/库尾才灰
  gotoPlay(delta > 0 ? nextForPlay(playId) : prevForPlay(playId));
}
function enterPlayerFullscreen(){
  if (!document.fullscreenElement && playBox.requestFullscreen){
    playBox.requestFullscreen({navigationUI:'hide'}).catch(() => {});
  }
}
let fullscreenPlayerElement = null;
let keepPlayingOnFullscreenExit = false;
function exitPlayerFullscreen(keepPlaying = false){
  if (!document.fullscreenElement) return;
  keepPlayingOnFullscreenExit = keepPlaying;
  return document.exitFullscreen().catch(() => { keepPlayingOnFullscreenExit = false; });
}
function toggleBig(){
  if (document.fullscreenElement) exitPlayerFullscreen(true);
  else enterPlayerFullscreen();
}
document.addEventListener('fullscreenchange', () => {
  const element = document.fullscreenElement;
  const on = playBox.contains(element);
  const previous = fullscreenPlayerElement;
  const keepPlaying = keepPlayingOnFullscreenExit;
  fullscreenPlayerElement = on ? element : null;
  keepPlayingOnFullscreenExit = false;
  if (on && !playBox.classList.contains('on')) { exitPlayerFullscreen(); return; }

  const b = document.getElementById('plbig');
  b.dataset.state = on ? 'exit' : 'full';
  b.title = on ? '退出全屏（F）' : '全屏（F）';
  b.setAttribute('aria-label', b.title);
  // WebView2 can consume physical Escape before the page receives keydown.
  if (!on && previous?.isConnected && !keepPlaying && playBox.classList.contains('on')){
    closePlay(true);
    return;
  }
  stillBox();
  paintBackdrop();
});
const curVideo = () => screenBox().querySelector('video.vp:not(.vplive)');
// 倍速与音量一样在本次浏览中保留，视频、实况与配乐使用同一个速度。
const PLAYBACK_RATES = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
let playbackRate = 1;
function applyPlaybackRate(el){
  if (!el) return;
  el.defaultPlaybackRate = playbackRate;
  el.playbackRate = playbackRate;
  el.preservesPitch = true;
}
function setPlaybackRate(value){
  const rate = Number(value);
  if (!PLAYBACK_RATES.includes(rate)) return;
  playbackRate = rate;
  const scr = screenBox();
  if (scr) scr.querySelectorAll('video, audio').forEach(applyPlaybackRate);
  document.getElementById('plspeed').value = String(rate);
}
function setSpeedEnabled(on){
  const select = document.getElementById('plspeed');
  select.disabled = !on;
  select.title = on ? '播放倍速（换条沿用）' : '官方播放器不支持调倍速';
}
// ---- 音量（2026-10-28）：侧栏一行滑块 + 百分比 + 静音；↑/↓ 或拖动改，M 静音。
// 作用对象：画面里的直链 <video>（.vplive 是实况动图，故意静音）与图集配乐 audio.imgmusic。
// iframe 兜底（官方播放器跨域）控不了，整行置灰见 setVolEnabled。
// 音量和静音随个人数据保留。官方播放器的音量控件置灰。
const VOL_KEY = 'bridge.vol';
function loadVol(){
  let v = 1, m = false;
  try {
    const r = JSON.parse(readPersonalSetting(VOL_KEY) || 'null');
    if (r && typeof r.v === 'number' && isFinite(r.v)) v = Math.min(1, Math.max(0, r.v));
    if (r && typeof r.m === 'boolean') m = r.m;
  } catch (e) {}
  return { v: v, m: m };
}
const _volInit = loadVol();
let volLevel = _volInit.v;
let volMuted = _volInit.m;
function saveVol(){
  try { writePersonalSetting(VOL_KEY, JSON.stringify({ v: volLevel, m: volMuted })); }
  catch (e) { toast('音量偏好未保存。'); }
}
function volTargets(){
  const s = screenBox(); if (!s) return [];
  return Array.from(s.querySelectorAll('video.vp:not(.vplive), audio.imgmusic'));
}
function paintVol(){
  const t = document.getElementById('vtrack');
  const pct = Math.round(volLevel * 100);
  if (t){
    if (t instanceof HTMLInputElement) t.value = pct;
    (t.querySelector('i') || t).style.setProperty('--p', pct + '%');
  }
  const n = document.getElementById('vval');
  if (n) n.textContent = volMuted ? '静音' : pct + '%';
  const b = document.getElementById('plmute');
  if (b) {
    b.dataset.state = (volMuted || volLevel === 0) ? 'mute' : 'vol';
    b.title = volMuted ? '取消静音（Shift+M）' : '静音（Shift+M）';
    b.setAttribute('aria-label', b.title);
    b.setAttribute('aria-pressed', volMuted ? 'true' : 'false');
  }
}
function applyVolume(){
  for (const el of volTargets()) { el.volume = volLevel; el.muted = volMuted; }
  paintVol();
}
function setVolume(p){
  if (!personalEditAllowed()) { paintVol(); return; }
  volLevel = Math.min(1, Math.max(0, p));
  if (volLevel > 0) volMuted = false;   // 往上调 = 取消静音
  applyVolume();
  saveVol();                            // 用户调音量（拖条 / ↑↓）：记住，下次开就是这里
  clearMuteHint();
}
function toggleMute(){ if (personalEditAllowed()) { volMuted = !volMuted; applyVolume(); saveVol(); clearMuteHint(); } }
// 用户自己动了音量：把「已静音播放 · 按 Shift+M 开声音」这条临时提示收回去，状态行回到正常内容。
// 只在声音真的恢复（不是静音）时恢复；保持静音时那条提示仍然有用。
function clearMuteHint(){
  if (volMuted) return;
  const el = document.getElementById('plstat');
  if (el && el.textContent.indexOf('已静音播放') >= 0) setStat(roamTag() + statPreloaded());
}
function setVolEnabled(on){
  setSpeedEnabled(on);
  const row = document.getElementById('plvol'); if (!row) return;
  if (on) { delete row.dataset.off; row.removeAttribute('title'); }
  else { row.dataset.off = '1'; row.title = '官方播放器不支持调音量'; }
  row.querySelectorAll('button,input').forEach(el => { el.disabled = !on; });
}
function startVolSeek(e){
  const t = document.getElementById('vtrack'); if (!t) return;
  e.preventDefault();
  const setPct = cx => {
    const r = t.getBoundingClientRect();
    if (!r.width) return;
    setVolume((cx - r.left) / r.width);
  };
  setPct(e.clientX);
  const move = ev => setPct(ev.clientX);
  const up = () => { window.removeEventListener('mousemove', move);
    window.removeEventListener('mouseup', up); };
  window.addEventListener('mousemove', move); window.addEventListener('mouseup', up);
}
// ---- 起播的统一入口（2026-10-28）----
// 自动换条（播完接续 / 漫游跳条）时没有用户手势，带声 play() 会被浏览器的自动播放策略拒掉
// （NotAllowedError）。以前 .catch(()=>{}) 一吞，画面就停在那儿不动 —— 漫游最容易遇上。
// 兜底：被拒就**静音重播一次**（静音自动播放几乎不会被拦），画面先动起来，状态行提示按 Shift+M 开声音。
// 只在被拒时触发，用户手动暂停 / 正常起播都不受影响。
function startPlay(v, id){
  if (!v) return;
  applyPlaybackRate(v);
  const p = v.play();
  if (!p || !p.catch) return;
  p.catch(err => {
    if (!err || err.name !== 'NotAllowedError') return;
    v.muted = true;
    volMuted = true;
    applyVolume();
    const q = v.play(); if (q && q.catch) q.catch(() => {});
    setStat('已静音播放 · 按 Shift+M 开声音');
    _plog('mute_fallback', { id: id, mode: 'direct' });
  });
}
let ctlSeeking = false;
function ctl(){
  const t = {};
  t.pbtn = document.getElementById('cplay');
  t.track = document.getElementById('ctrack');
  t.fill = t.track ? t.track.querySelector('i') || t.track : null;
  t.tt = document.getElementById('ctt');
  t.box = document.getElementById('plctl');
  return t;
}
function fmt2(sec){ const s = Math.max(0, Math.round(sec || 0)); return Math.floor(s/60) + ':' + String(s%60).padStart(2,'0'); }
function ctlTime(){
  const c = ctl(), v = curVideo();
  if (!v || !c.tt) return;
  const d = v.duration;
  if (d && isFinite(d)) {
    c.tt.querySelector('b').textContent = fmt2(v.currentTime);
    c.tt.querySelector('span').textContent = fmt2(d);
    if (c.track instanceof HTMLInputElement){
      c.track.disabled = false;
      c.track.value = Math.round(v.currentTime / d * Number(c.track.max));
      c.track.setAttribute('aria-valuetext', fmt2(v.currentTime) + ' / ' + fmt2(d));
    }
    if (c.fill && !ctlSeeking) c.fill.style.setProperty('--p', (v.currentTime / d * 100) + '%');
  }
}
function setCtlMode(v){
  const c = ctl(); if (!c.pbtn || !v) return;
  c.pbtn.disabled = false;
  const on = () => { c.pbtn.dataset.state = v.paused ? 'paused' : 'playing'; };
  v.onplay = on;
  v.onpause = personalAccount ? () => { on(); if (curVideo() === v) saveWatchProgress(true); } : on;
  on();
  v.ontimeupdate = personalAccount ? () => { ctlTime(); if (curVideo() === v) saveWatchProgress(false); } : ctlTime;
  v.ondurationchange = ctlTime;
}
function showCtlBar(){
  playBox.dataset.media = 'video';
  setCtlMode(curVideo());
  ctlTime();
}
function hideCtlBar(){
  delete playBox.dataset.media;
  const b = imgBar(); if (b) b.style.display = 'none';
  const c = ctl();
  c.pbtn.dataset.state = 'paused';
  c.pbtn.disabled = true;
  if (c.track instanceof HTMLInputElement) {
    c.track.disabled = true;
    c.track.value = 0;
    c.track.removeAttribute('aria-valuetext');
    c.fill.style.setProperty('--p', '0%');
    c.tt.querySelector('b').textContent = '0:00';
    c.tt.querySelector('span').textContent = '0:00';
  }
}
function startCtlSeek(e){
  const c = ctl(), v = curVideo(); if (!c.track || !v) return;
  e.preventDefault();
  ctlSeeking = true;
  const setPct = clientX => {
    const r = c.track.getBoundingClientRect();
    const p = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    if (c.fill) c.fill.style.setProperty('--p', p * 100 + '%');
    if (isFinite(v.duration) && v.duration) v.currentTime = p * v.duration;
  };
  setPct(e.clientX);
  const move = ev => setPct(ev.clientX);
  const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up);
    setTimeout(() => { ctlSeeking = false; }, 60); };
  window.addEventListener('mousemove', move); window.addEventListener('mouseup', up);
}
function openVideo(id){
  // 回收站里的都是**已经确认放不出来**的（解析服务判的 gone，才会被记进去）——再走页内播放
  // 只会空转一次再跳到下一条，反而干扰。那一栏点卡片直接去抖音原页，让你自己确认还在不在。
  if (tab === 'bin') { openDouyin(id); return; }
  if ((IDX[viewKey()] || {})[id] && IDX[viewKey()][id].dead) return;   // 失效条目：放不出来，别白试
  openPlay(id, true);
}
// 把「哪张卡带焦点」这件事单独画出来：**只改两张卡的 class**，不重建网格。
// 为什么必须这么做：J/K 连按是这一页最热的操作，而 render() 会把整批卡片的 innerHTML 重写一遍
// —— 684 张那批实测 20 连按 404ms（20ms/次，肉眼可见的顿）。落点和高亮跟原来完全一致（有断言对比）。
function paintFocus(from){
  const now = ST[tab].focus;
  if (from && from !== now){
    const prev = document.querySelector('#grid [data-id="' + from + '"]');
    if (prev) prev.classList.remove('focus');
  }
  document.querySelectorAll('#grid .card.focus').forEach(el => {
    if (el.dataset.id !== now) el.classList.remove('focus');
  });
  const el = document.querySelector('#grid [data-id="' + now + '"]');
  if (el){ showFeedCard(el); el.classList.add('focus'); }
  return el;
}
function move(delta){
  flushSearchRender();
  // 全局快排 / 贯通视图：在"已挂进 DOM 的卡片"里前后移（不重建整表；还没挂到的段随滚动自然补上）
  if (stackActive() || feedActive()){
    const cards = mountedCards();
    if (!cards.length) return;
    let i = cards.findIndex(c => c.dataset.id === ST[tab].focus);
    i = i < 0 ? 0 : Math.min(cards.length-1, Math.max(0, i + delta));
    const from = ST[tab].focus, next = cards[i].dataset.id;
    ST[tab].focus = next;
    if (next !== from){
      const el = paintFocus(from);
      if (el){
        const active = document.activeElement;
        if (active && active.closest('#grid .card')){
          const action = active.dataset.action;
          const equivalent = action && el.querySelector('[data-action="' + action + '"]');
          (equivalent || el.querySelector('.shot-play')).focus({preventScroll:true});
        }
        el.scrollIntoView({block:'center'});
      }
    } else {
      cards[i].scrollIntoView({block:'center'});
    }
    return;
  }
  const list = visible(); if(!list.length) return;
  let i = list.findIndex(d => d.aweme_id === ST[tab].focus);
  i = i < 0 ? 0 : Math.min(list.length-1, Math.max(0, i + delta));
  const from = ST[tab].focus, next = list[i].aweme_id;
  if (next === from){                       // 已经在头/尾：不白刷，只保持居中（和原来一样）
    const el = document.querySelector('#grid [data-id="' + next + '"]');
    if (el) el.scrollIntoView({block:'center'});
    return;
  }
  ST[tab].focus = next;
  // 目标卡不在 DOM 里（比如刚换过列表还没重建）→ 退回整块重建，行为不变
  if (!document.querySelector('#grid [data-id="' + next + '"]')) { render(); return; }
  const el = paintFocus(from);
  if (el){
    const active = document.activeElement;
    if (active && active.closest('#grid .card')){
      const action = active.dataset.action;
      const equivalent = action && el.querySelector('[data-action="' + action + '"]');
      (equivalent || el.querySelector('.shot-play')).focus({preventScroll:true});
    }
    el.scrollIntoView({block:'center'});
  }
}
function focusFirst(){
  // 全局快排 / 贯通视图：焦点落到当前已挂卡片里的第一条（不重建整表）；搜索态走原 visible()。
  if (stackActive() || feedActive()){
    const c = document.querySelector('#grid .card');
    ST[tab].focus = c ? c.dataset.id : null;
    return;
  }
  const first = visible()[0];
  ST[tab].focus = first ? first.aweme_id : null;
}
function catState(k){
  if (!CAT_ST[k]) CAT_ST[k] = {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0, sort:null};
  return CAT_ST[k];
}
function saveScrollState(name, st){
  if (!st) return;
  st.sy = window.scrollY;
  if (name === 'like' || name === 'fav' || name === 'hot')
    st.feedAnchor = st.sy && feedActive() ? captureAnchor() : null;
}
function alignBatchToAnchor(name, st, key){
  if (!st || !st.feedAnchor) return;
  const id = st.feedAnchor.id, list = BATCHES[key || name] || [];
  const has = b => !!(b && b.items.some(d => d.aweme_id === id));
  if (!has(list[st.batch])){
    const batch = list.findIndex(has);
    if (batch >= 0) st.batch = batch;
  }
}
function syncSearchInput(){
  document.getElementById('search').value = ST[tab].q;
  const c = document.getElementById('sclr'); if (c) c.hidden = !ST[tab].q;
}
function syncFocusForView(){
  const list = visible();
  if (!list.some(d => d.aweme_id === ST[tab].focus))
    ST[tab].focus = list.length ? list[0].aweme_id : null;
}
function setTab(t, scroll=true){
  if (!DATA[t]) return;
  if (t === tab){
    // 点当前标签：旧行为（先渲染再回顶）保持不变
    flushSearchRender();
    if (scroll) window.scrollTo({top:0});
    return;
  }
  // 换了标签：目标页自己只做一次提交；旧的「先重绘旧页」会白做一遍网格
  beginNavFromSearch();
  // 走之前把分类子标签的滚动位置记进它自己那套状态
  if (tab === 'hot') ST.hot = catState(catKey);
  saveScrollState(tab, ST[tab]);
  tab = t;
  // 回到分类 tab：把 ST.hot 换回当前子分类那套状态
  if (t === 'hot') ST.hot = catState(catKey);
  // 收藏夹 tab：在夹子里时 ST.clips 就是那个夹子的状态（同 ST.hot ↔ CAT_ST 的套路）
  if (t === 'clips') ST.clips = ST[CLIP_ID] || ST.clips;
  // 每个标签一套搜索词：切回来还在（原来切标签会把新标签的词清掉，来回切就丢了）
  // 最近播放 / 收藏夹是本地派生数据：进去前按当前库重建一次（O(条目数)）
  if (t === 'recent') rebuildRecent();
  if (t === 'clips') rebuildClips();
  syncSearchInput();
  const restoreFeed = scroll && (t === 'fav' || t === 'like' || t === 'hot') && feedActive();
  if (restoreFeed) alignBatchToAnchor(t, ST[t], viewKey());
  syncFocusForView();
  render(restoreFeed);
  if (scroll && !restoreFeed) window.scrollTo({top: ST[tab].sy || 0});
}
function setBatch(i, scroll=true){
  if (tab === 'recent' || searching()) return;
  const vk = viewKey();
  if (!vk) return;   // 收藏夹总览没有批次
  if (feedActive()){ feedGoTo(i, scroll); return; }
  cancelSearchRender();
  const n = BATCHES[viewKey()].length; if(!n) return;
  ST[tab].batch = Math.min(n-1, Math.max(0, i));
  ST[tab].q = ''; ST[tab].spage = 0; document.getElementById('search').value = '';
  const c = document.getElementById('sclr'); if (c) c.hidden = true;
  focusFirst();
  render();
  const chip = document.querySelector('.chip.on');
  if (chip) chip.scrollIntoView({block:'nearest', inline:'center'});
  if (scroll) window.scrollTo({top:0});
}
function jump(delta){ setBatch(ST[tab].batch + delta); }

// ---- 分类二级子标签（2026-11-08）：categories.json 里多个分类，在「分类」tab 下横排小标签 ----
// 每个子分类 key 对应 Python 侧一份 DATA[key]/BATCH_META[key]；切子标签 = 切 key，
// 各自的批次/焦点/搜索词存在 CAT_ST[key]（切回来不丢，跟顶栏标签同一套路）。
// 2026-11-14：这一行右侧加了「＋ 标签 / 规则」—— 标签能加能删，规则在面板里改（见 openCatRule）。
function catIsBuiltin(k){ return !!(CAT_META[k] && CAT_META[k].builtin); }
// 侧栏「分类」区（下半段）：跟顶栏 #catTabs 同一份 CAT_KEYS，各报各的数、各自高亮。
// 点分类 = 进入筛选视图(tab=hot) 且切到那个子分类。功能不减，只是把入口从顶栏挪到侧栏。
function gotoCat(k){
  if (CAT_KEYS.indexOf(k) < 0) return;
  if (tab === 'hot' && catKey === k){
    const pending = searchRenderTimer !== null || !!navFromSearch;
    beginNavFromSearch();
    if (pending && !gridPointerActive) render();
    const cur = catState(catKey);
    cur.sy = 0; cur.feedAnchor = null;
    window.scrollTo({top: 0});
    return;
  }
  // 从别的标签或别的分类直接切到目标分类：只提交一次目标视图
  switchCatKey(k);
}
let renderCatSidebarKey = null;   // 判重：tab + catKey + 分类清单 任一变化才重建
let catMetaVer = 0;               // 分类元数据版本号：增/删/改名 时 +1，供侧栏与顶栏判重
function bumpCatMetaVer(){ catMetaVer++; renderCategoryKey = ''; renderCatSidebarKey = null; }
function paintCatSidebar(){
  const box = document.getElementById('sidebarCatsInner');
  if (!box) return;
  const key = tab + '|' + catKey + '|' + CAT_KEYS.join(',') + '|' + catMetaVer;
  if (key === renderCatSidebarKey) return;
  renderCatSidebarKey = key;
  box.innerHTML = '';
  const n = t => (DATA[t] || []).length;
  for (const k of CAT_KEYS){
    const m = CAT_META[k] || {};
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'cat-nav' + ((tab === 'hot' && k === catKey) ? ' on' : '');
    b.dataset.catKey = k;
    b.title = m.hint || ('分类规则：在顶栏「规则」里查看 / 修改');
    b.innerHTML = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4v16M4.5 9h15M4.5 15h15"/></svg>' +
      '<span class="cat-nav-label">' + esc(m.label || k) + '</span>' +
      '<span class="cat-nav-n">' + n(k) + '</span>';
    b.onclick = () => gotoCat(k);
    box.appendChild(b);
  }
}
function paintCatTabs(){
  const box = document.getElementById('catTabsInner');
  if (!box) return;
  box.innerHTML = '';
  for (const k of CAT_KEYS){
    const m = CAT_META[k] || {};
    const wrap = document.createElement('span');
    wrap.className = 'cat-tab-wrap';
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'cat-tab' + (k === catKey ? ' on' : '');
    el.dataset.key = k;
    el.title = m.hint || ('分类规则：点右侧「规则」查看 / 修改');
    el.innerHTML = esc(m.label || k) + '<span>' + (DATA[k] || []).length + '</span>';
    el.onclick = () => switchCatKey(k);
    wrap.appendChild(el);
    // 内置分类（hot）不给删：删了也会被合并回来，它是「分类」这一栏的本体
    if (!catIsBuiltin(k)){
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'cat-x';
      del.dataset.del = k;
      del.title = '删除「' + (m.label || k) + '」这个标签（写入 categories.json 并重建）';
      del.setAttribute('aria-label', '删除标签 ' + (m.label || k));
      del.textContent = '×';
      del.onclick = e => { e.stopPropagation(); askDeleteCat(k); };
      wrap.appendChild(del);
    }
    box.appendChild(wrap);
  }
}
function switchCatKey(k){
  if (CAT_KEYS.indexOf(k) < 0) return;
  if (tab === 'hot'){
    if (k === catKey) return;
    // 换了子分类：目标页只做一次提交；旧的「先重绘旧页」是白做一遍网格
    beginNavFromSearch();
    // 走之前把当前子分类的滚动位置和锚点记进它自己那套状态
    const cur = catState(catKey);
    saveScrollState('hot', cur);
    catKey = k;
    // 把 ST.hot 整组换成新 key 那套（批次/焦点/搜索词各记各的，切回来不丢）
    ST.hot = catState(k);
    syncSearchInput();
    const restoreFeed = feedActive();
    if (restoreFeed) alignBatchToAnchor('hot', ST.hot, k);
    syncFocusForView();
    render(restoreFeed);
    if (!restoreFeed) window.scrollTo({top: ST.hot.sy || 0});
    return;
  }
  // 程序化从别的标签切分类：同样直接进入目标分类，别把旧标签的搜索框改坏
  beginNavFromSearch();
  saveScrollState(tab, ST[tab]);
  catKey = k;
  ST.hot = catState(k);
  tab = 'hot';
  syncSearchInput();
  const restoreFeed = feedActive();
  if (restoreFeed) alignBatchToAnchor('hot', ST.hot, k);
  syncFocusForView();
  render(restoreFeed);
  if (!restoreFeed) window.scrollTo({top: ST.hot.sy || 0});
}

// ════════════ 分类规则面板（2026-11-14）════════════
// 用户：「就在该标签的同一行右侧，添加规则按钮，点开就能看见当前分类规则，可以重新修改规则。
//        而且同一行还可以添加/删除标签」。
// 页面还是 file://、一个文件都不写：读规则 GET /cats、写规则 POST /cats、删标签 POST /cats/delete，
// 落盘与重建都在本地解析服务那边（bridge_categories.py → categories.json → douyin_lib.py --no-covers）。
const catRuleBox = document.getElementById('catrule');
let crKey = null;          // 正在编辑的分类 key；null = 正在新建
let crCreating = false;
let crCat = null;          // 这条分类当前的完整规则（/cats 回来那份）
let crSaving = false;

function crEl(id){ return document.getElementById(id); }
function crWords(v){ return (v || []).join('，'); }
function crList(s){
  return String(s || '').split(/[,，、\n\r\t]+/).map(t => t.trim()).filter(Boolean);
}
function crReadNums(){
  const out = {};
  for (const [f, id] of [['w_tag','crwtag'],['w_kw','crwkw'],['w_dance','crwdance'],
                         ['w_fit','crwfit'],['min','crmin'],['author_score','crauthor'],['cap','crcap']]){
    const n = parseInt(crEl(id).value, 10);
    out[f] = isNaN(n) ? 0 : n;
  }
  return out;
}
function crStat(msg, bad){
  const el = crEl('crstat');
  if (!el) return;
  el.textContent = msg || '';
  el.classList.toggle('bad', !!bad);
}
function crSetBusy(on){
  crSaving = on;
  crEl('crsave').disabled = on;
  crEl('crdelete').disabled = on;
  crEl('crreset').disabled = on;
}
// 规则 / 标签写盘一律走解析服务（页面自己不能写文件）。服务空闲会自退，先 ping 一次再拉起来。
function catsApi(path, body){
  const opt = body === undefined
    ? {cache: 'no-store'}
    : {method: 'POST', cache: 'no-store', headers: {'Content-Type': 'application/json'},
       body: JSON.stringify(body)};
  const url = RESOLVER + path + (body === undefined ? '?t=' + Date.now() : '');
  return bridgeFetch(url, opt).then(r => r.json());
}
function ensureCats(){ return pingResolver(1200).then(up => up || waitResolver(12)); }
function waitResolver(n){
  if (n <= 0) return Promise.resolve(false);
  if (!startResolver()) return Promise.resolve(false);
  return new Promise(res => setTimeout(res, 500))
    .then(() => pingResolver(800))
    .then(up => up || waitResolver(n - 1));
}

function openCatRule(k){
  crKey = k || null;
  crCreating = !k;
  crCat = null;
  crSetBusy(false);
  crStat('');
  crEl('crtitle').textContent = crCreating ? '新建分类标签' : '分类规则 · ' + ((CAT_META[k] && CAT_META[k].label) || k);
  crEl('crsub').textContent = crCreating
    ? '新标签会写进 categories.json，然后按这里的规则从收藏 + 喜欢里挑内容。保存后立刻重建这一页。'
    : ('当前挑到 ' + ((CAT_META[k] && CAT_META[k].count) || 0) + ' 条 · 规则存在 categories.json 里'
       + (catIsBuiltin(k) ? '（内置分类，默认表在 douyin_lib.py）' : '')
       + '。改完点「保存并重建」，几秒后这一页自己刷新。');
  crEl('cridrow').hidden = !crCreating;
  crEl('crdelete').hidden = true;     // 等 /cats 回来再决定：内置分类不给删，自定义分类才有
  crEl('crreset').hidden = true;
  crEl('crlabel').value = crCreating ? '' : ((CAT_META[k] && CAT_META[k].label) || k);
  crEl('crhint').value = crCreating ? '' : ((CAT_META[k] && CAT_META[k].hint) || '');
  crEl('crid').value = crCreating ? ('cat_' + Math.random().toString(36).slice(2, 8)) : (k || '');
  for (const id of ['crtags','crkw','crdance','crfit','crneg']) crEl(id).value = '';
  for (const [id, v] of [['crwtag',''],['crwkw',''],['crwdance',''],['crwfit',''],
                         ['crmin',''],['crauthor',''],['crcap','']]) crEl(id).value = v;
  catRuleBox.classList.add('on');
  crEl('crlabel').focus();
  if (!crCreating) loadCatRule(k);
}
function loadCatRule(k){
  crStat('正在读规则…');
  ensureCats().then(up => {
    if (!up) throw new Error('offline');
    return catsApi('/cats');
  }).then(j => {
    if (!j || !j.ok) throw new Error((j && j.err) || 'bad');
    const e = (j.cats || []).find(c => c.id === k);
    if (!e) throw new Error('missing');
    if (crKey !== k || !catRuleBox.classList.contains('on')) return;
    crCat = e;
    crEl('crlabel').value = e.label || k;
    crEl('crhint').value = e.hint || '';
    for (const f of ['tags','kw','dance','fit','neg']) crEl('cr' + f).value = crWords(e[f]);
    crEl('crwtag').value = e.w_tag; crEl('crwkw').value = e.w_kw;
    crEl('crwdance').value = e.w_dance; crEl('crwfit').value = e.w_fit;
    crEl('crmin').value = e.min; crEl('crauthor').value = e.author_score;
    crEl('crcap').value = e.cap;
    crEl('crdelete').hidden = !!e.builtin;
    crEl('crreset').hidden = !(e.builtin && e.overridden);
    crStat((e.builtin ? '内置分类' : '自定义分类') + ' · ' + (e.tags || []).length + ' 个标签词 · '
           + (e.kw || []).length + ' 个文案词 · ' + (e.neg || []).length + ' 个排除词');
  }).catch(() => {
    crStat('规则读不到（解析服务没起来）—— 随便播一条视频把它拉起来，再点一次「规则」。', true);
  });
}
function closeCatRule(){
  catRuleBox.classList.remove('on');
  crKey = null; crCreating = false; crCat = null;
}
function crPayload(){
  const nums = crReadNums();
  return Object.assign({
    id: crCreating ? crEl('crid').value.trim().toLowerCase() : crKey,
    label: crEl('crlabel').value.trim(),
    hint: crEl('crhint').value.trim(),
    tags: crList(crEl('crtags').value),
    kw: crList(crEl('crkw').value),
    dance: crList(crEl('crdance').value),
    fit: crList(crEl('crfit').value),
    neg: crList(crEl('crneg').value)
  }, nums);
}
function saveCatRule(){
  if (crSaving) return;
  const body = crPayload();
  if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(body.id || '')){
    crStat('key 只能用小写字母 / 数字 / 下划线 / 短横（1-32 位）。', true);
    crEl('crid').focus();
    return;
  }
  if (!body.label){ crStat('先给这个标签起个显示名。', true); crEl('crlabel').focus(); return; }
  if (!body.tags.length && !body.kw.length){
    crStat('tags 和 kw 至少写一个词 —— 否则这条规则挑不到任何内容。', true);
    crEl('crtags').focus();
    return;
  }
  const dup = CAT_KEYS.indexOf(body.id) >= 0 && body.id !== crKey;
  if (dup){ crStat('这个 key 已经有一个标签用了，换一个。', true); crEl('crid').focus(); return; }
  crSetBusy(true);
  crStat('正在保存…');
  ensureCats().then(up => {
    if (!up) throw new Error('offline');
    return catsApi('/cats', body);
  }).then(j => {
    if (!j || !j.ok) throw new Error((j && j.err) || 'bad');
    const e = j.cat || body;
    if (crCreating) addCatLocal(e); else touchCatLocal(e);
    closeCatRule();
    toast('已保存「' + (e.label || e.id) + '」规则，重建后自动刷新。', {ms: 3500});
    render();
  }).catch(err => {
    crSetBusy(false);
    crStat(String(err && err.message) === 'offline'
      ? '服务未连接，请先播放一条视频，再保存。'
      : ('保存失败：' + ((err && err.message) || '未知错误')), true);
  });
}
function askDeleteCat(k, restore){
  const m = CAT_META[k] || {};
  if (restore){
    ask3('恢复「' + (m.label || k) + '」的内置规则？',
         '将覆盖当前自定义规则并重建本地库。<b>此操作不可撤销。</b>',
         '恢复', () => deleteCat(k, true));
    return;
  }
  ask3('删除「' + (m.label || k) + '」这个标签？',
       '将删除此分类规则并重建本地库。<b>收藏与喜欢不受影响。</b>',
       '删除', () => deleteCat(k, false));
}
function deleteCat(k, restore){
  ensureCats().then(up => {
    if (!up) throw new Error('offline');
    return catsApi('/cats/delete', {id: k});
  }).then(j => {
    if (!j || !j.ok) throw new Error((j && j.err) || 'bad');
    if (restore) touchCatLocal(j.cat || {id: k, label: (CAT_META[k] && CAT_META[k].label) || k});
    else removeCatLocal(k);
    if (crKey === k) closeCatRule();
    toast((restore ? '已恢复内置规则：' : '标签已删除：') +
          ((CAT_META[k] && CAT_META[k].label) || k), {ms: 3500});
  }).catch(err => toast(String(err && err.message) === 'offline'
    ? '服务未连接，请先播放一条视频再重试。'
    : ('操作失败：' + ((err && err.message) || '未知错误')), {}));
}
// 新标签 / 改了名：先在页面内存里补上，不用等重建刷新就能看见（数据为空，重建后才有内容）
function addCatLocal(e){
  const k = e.id;
  if (CAT_KEYS.indexOf(k) >= 0){ touchCatLocal(e); return; }
  CAT_META[k] = {label: e.label || k, hint: e.hint || '', count: 0, builtin: false};
  CAT_KEYS.push(k);
  DATA[k] = DATA[k] || [];
  IDX[k] = IDX[k] || {};
  BATCHES[k] = BATCHES[k] || [];
  CAT_ST[k] = CAT_ST[k] || {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0};
  if (!ST.hot) ST.hot = CAT_ST[k];
  bumpCatMetaVer();
  render(); paintCounts();
}
function touchCatLocal(e){
  const k = e.id;
  if (CAT_META[k]){ CAT_META[k].label = e.label || k; CAT_META[k].hint = e.hint || ''; }
  else CAT_META[k] = {label: e.label || k, hint: e.hint || '', count: 0, builtin: false};
  bumpCatMetaVer();
  render(); paintCounts();
}
function removeCatLocal(k){
  const i = CAT_KEYS.indexOf(k);
  if (i < 0) return;
  CAT_KEYS.splice(i, 1);
  delete CAT_META[k]; delete DATA[k]; delete IDX[k]; delete BATCHES[k]; delete CAT_ST[k];
  if (catKey === k){
    catKey = CAT_KEYS[0] || 'hot';
    ST.hot = CAT_ST[catKey] || {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0};
    document.getElementById('search').value = ST.hot.q;
  }
  bumpCatMetaVer();
  render(); paintCounts();
}
document.getElementById('catRule').onclick = () => openCatRule(catKey);
document.getElementById('catAdd').onclick = () => openCatRule(null);
document.getElementById('crclose').onclick = closeCatRule;
document.getElementById('crcancel').onclick = closeCatRule;
document.getElementById('crsave').onclick = saveCatRule;
document.getElementById('crdelete').onclick = () => { if (crKey) askDeleteCat(crKey, false); };
document.getElementById('crreset').onclick = () => { if (crKey) askDeleteCat(crKey, true); };
catRuleBox.addEventListener('click', e => { if (e.target === catRuleBox) closeCatRule(); });

// ---- 时间导航：年份 -> 季度 -> 该季的批次（三级都按"新 -> 老"）----
// 为什么不再是一条扁平的 chip 长龙：喜欢有 138 批，全平铺时每屏只看得见 8 个、
// 每个都背着"季度 + 分片 + 条数"，读一个要解码一次，也看不出自己在时间轴哪儿。
function qParts(q){
  // "2026Q3" -> {y:'2026', qq:'Q3'}；"时间未知" 之类 -> {y:原文, qq:''}（纯切片，零正则）
  const s = q || '';
  if (s.length === 6 && !isNaN(Number(s.slice(0, 4)))) return {y: s.slice(0, 4), qq: s.slice(4)};
  return {y: s || '未知', qq: ''};
}
function navIndex(t){
  // 年份 -> {total, first, qs: 季度 -> {total, first}}；first = 该年 / 该季最新一批的下标
  const map = new Map();
  (BATCHES[t] || []).forEach((b, i) => {
    const p = qParts(b.q);
    if (!map.has(p.y)) map.set(p.y, {total: 0, first: i, qs: new Map()});
    const Y = map.get(p.y);
    const count = b.items.length;
    Y.total += count;
    if (!Y.qs.has(p.qq)) Y.qs.set(p.qq, {total: 0, first: i});
    Y.qs.get(p.qq).total += count;
  });
  return map;
}

function buildNav(){
  const vk = viewKey();
  const map = navIndex(vk);
  const cur = qParts((BATCHES[vk][ST[tab].batch] || {}).q || '');
  const yBox = document.getElementById('sYears'); yBox.innerHTML = '';
  for (const [y, Y] of map){
    const el = document.createElement('button');
    el.className = 'schip' + (y === cur.y ? ' on' : '');
    el.title = '跳到 ' + y + ' 最新的一批';
    el.innerHTML = esc(y) + '<span>' + Y.total + '</span>';
    el.onclick = () => setBatch(Y.first);
    yBox.appendChild(el);
  }
  const qBox = document.getElementById('sQuarters'); qBox.innerHTML = '';
  const Y = map.get(cur.y);
  if (Y) for (const [qq, Q] of Y.qs){
    const el = document.createElement('button');
    el.className = 'schip' + (qq === cur.qq ? ' on' : '');
    el.title = '跳到 ' + (qq || '这些') + ' 最新的一批';
    el.innerHTML = (qq ? esc(qq) : '全部') + '<span>' + Q.total + '</span>';
    el.onclick = () => setBatch(Q.first);
    qBox.appendChild(el);
  }
}
function buildStrip(){
  // 只画**当前季度**的批 —— 年份/季度在上面两行选，这里不再重复季度名。
  // 编号 1/n 表示"本季最新的一片"，往右越来越老（和整页的时间方向一致）。
  const st = document.getElementById('strip'); st.innerHTML = '';
  const curB = BATCHES[viewKey()][ST[tab].batch];
  const curQ = curB ? curB.q : null;
  let list = BATCHES[viewKey()].map((b, i) => ({b, i}))
                     .filter(x => curQ === null || x.b.q === curQ);
  if (!list.length) list = BATCHES[viewKey()].map((b, i) => ({b, i}));
  list.forEach(({b, i}) => {
    const el = document.createElement('button');
    el.className = 'chip' + (i === ST[tab].batch ? ' on' : '');
    el.innerHTML = (b.parts > 1 ? esc(String(b.part)) + '/' + b.parts + ' · ' : '') +
                   '<span>' + b.items.length + '</span>';
    el.onclick = () => setBatch(i);
    st.appendChild(el);
  });
  // 本季只有一批（收藏页几乎都是）→ 这行没有可选的，整段收起来（连分隔线一起），
  // 别摆一个孤零零的"5 条"；年份 / 季度 / 批次在同一排，收起来后那排更短。
  const show = list.length > 1;
  st.style.display = show ? '' : 'none';
}
function jumpQuarter(dir){
  // { } 键：跳到相邻季度的**第一批**（新 -> 老方向上的相邻季）
  const meta = BATCH_META[viewKey()] || [];
  if (!meta.length) return;
  const curQ = meta[ST[tab].batch].q;
  let i = ST[tab].batch;
  if (dir > 0) {
    while (i < meta.length && meta[i].q === curQ) i++;      // 下一季的第一批
  } else {
    if (i === 0) return;                                    // 已经是最新一季的第一批
    while (i > 0 && meta[i].q === curQ) i--;                // 先退到上一季的最后一批
    if (meta[i].q === curQ) return;
    const prev = meta[i].q;                                 // 再退到那一季的第一批
    while (i > 0 && meta[i - 1].q === prev) i--;
  }
  if (i >= 0 && i < meta.length && i !== ST[tab].batch) setBatch(i);
}
let renderNavKey = '';
// ═══ 右侧季度时间轴：一列短横线，年 → 季两级（不做月），与顶部胶囊/键盘共用 ST[tab].batch ═══
// 高亮只靠 paintWhere → paintTimeline；不另起 getBoundingClientRect 判定（BR-0040）。
let tlKey = '';
function paintTimeline(){
  const aside = document.getElementById('tlAxis');
  if (!aside) return;
  const vk = viewKey();
  const batches = (vk && BATCHES[vk]) || [];
  if (!vk || !batches.length){ aside.hidden = true; return; }
  aside.hidden = false;
  const cur = qParts((batches[ST[tab].batch] || {}).q || '');
  const map = navIndex(vk);
  const key = JSON.stringify([vk, cur.y, cur.qq, [...map.keys()].join(',')]);
  const changed = key !== tlKey;
  if (changed){
    tlKey = key;
    aside.innerHTML = '';
    for (const [y, Y] of map){
      const yn = document.createElement('div');
      yn.className = 'tl-y';
      const yb = document.createElement('button');
      yb.type = 'button'; yb.className = 'tl-year'; yb.dataset.year = y;
      yb.title = '展开 ' + y + ' 的季度横线';
      yb.innerHTML = '<i></i><span>' + esc(y) + '</span>';
      const qd = document.createElement('div');
      qd.className = 'tl-qs';
      for (const [qq, Q] of Y.qs){
        const qb = document.createElement('button');
        qb.type = 'button'; qb.className = 'tl-q';
        qb.dataset.year = y; qb.dataset.qq = qq;
        qb.title = (qq ? y + ' ' + qq : y + ' 全部') + ' 第一批（' + Q.total + ' 条）';
        qb.innerHTML = '<i></i><span>' + (qq || '全部') + '</span>';
        qb.addEventListener('click', () => setBatch(Q.first));   // 节点随 key 重建，不会重复绑定到旧节点
        qd.append(qb);
      }
      yn.append(yb, qd);
      aside.append(yn);
    }
  }
  // 高亮：只标当前年 + 当前季，不自动展开（默认收起；用户按「展开后显示季度」）
  // 判重 key 未变时只改 class，零重建。
  aside.querySelectorAll('.tl-year.on, .tl-q.on').forEach(b => b.classList.remove('on'));
  const yb = aside.querySelector('.tl-year[data-year="' + cur.y + '"]');
  if (yb) yb.classList.add('on');
  const qb = cur.qq ? aside.querySelector('.tl-q[data-year="' + cur.y + '"][data-qq="' + cur.qq + '"]') : null;
  if (qb) qb.classList.add('on');
}
// 建元素 + 一个常驻点击委托（点年 = 展开/收起；季横线各自跳批）。热换不重绑。
(function initTimeline(){
  const aside = document.createElement('aside');
  aside.id = 'tlAxis';
  aside.className = 'nav-timeline';
  aside.setAttribute('aria-label', '季度时间轴');
  document.body.appendChild(aside);
  aside.addEventListener('click', e => {
    const yb = e.target.closest('.tl-year');
    if (yb) yb.closest('.tl-y').classList.toggle('open');
  });
})();
let renderCategoryKey = '';
function render(restoreFeed=false){
  cancelSearchRender();
  document.body.dataset.tab = tab;
  document.getElementById('viewTitle').textContent = ({fav:'收藏',hot:'筛选',like:'喜欢',bin:'回收',follow:'关注',recent:'观看历史',clips:'收藏夹'})[tab] || LABEL[tab];
  paintRecentControls();
  document.querySelectorAll('#librarySidebar .tab').forEach(b => {
    const on = b.dataset.tab === tab;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', String(on));
  });
  // 分类 tab：二级子标签行（每个 catKey 一个）+ 行右侧的「＋ 标签 / 规则」。
  // 2026-11-14：不再按 CAT_KEYS.length <= 1 收起 —— 只有一个分类时也要能改规则 / 加标签。
  const catBar = document.getElementById('catTabs');
  if (catBar) catBar.hidden = (tab !== 'hot');
  const categoryKey = JSON.stringify([catKey, CAT_KEYS.map(k => [k, (DATA[k] || []).length])]);
  if (tab === 'hot' && renderCategoryKey !== categoryKey){
    paintCatTabs(); renderCategoryKey = categoryKey;
  }
  // 侧栏「分类」区：跟顶栏分类行同一份 CAT_KEYS，切 tab/切分类时同步高亮（自带判重，未变化零成本）
  paintCatSidebar();
  paintClipFolderHead(tab === 'clips' ? clipFolder() : null);
  const duration = ST[tab].duration || 'all';
  librarySearchMenu?.paint();
  document.getElementById('durationClear').hidden = duration === 'all';
  document.querySelectorAll('#durationFilter button').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.duration === duration));
  });
  // 四档快排（opt-in）：点了档且非搜索/作者态 → 走跨季度堆叠/全局平铺，跳过下面所有"单批"逻辑。
  // sort=null（默认）时这段完全不跑 → 单批快路 + reconcileCards 原样，回归闸全绿。
  if (ST[tab].sort && !searching() && !authorMode){
    feedLeave(document.getElementById('grid'));
    renderStacked(ST[tab].sort);
    paintSortbar();
    return;
  }
  paintSortbar();
  const g = document.getElementById('grid');
  // 默认贯通视图：按批次分段、下滑续挂；搜索 / 作者模式 / 空库仍走下面的原路径。
  if (feedActive()){
    renderFeed(restoreFeed);
    return;
  }
  feedLeave(g);
  const b = BATCHES[viewKey()][ST[tab].batch];
  const filtering = searching();
  const q = ST[tab].q.trim(), matches = filtering ? hitAll(q) : null;
  const hits = visible(matches);
  if (filtering && ST[tab].focus && !hits.some(d => d.aweme_id === ST[tab].focus)) ST[tab].focus = hits[0]?.aweme_id || null;
  const total = matches ? matches.length : 0;
  document.getElementById('where').innerHTML = filtering
    ? (total ? '筛选命中 <b>' + total + '</b> 条 · 第 <b>' + (ST[tab].spage+1) + ' / ' + Math.max(1, Math.ceil(total/SEARCH_CAP)) + '</b> 页（<i>' + esc(LABEL[tab]) + '</i> 全部批次）'
             : '没有匹配结果（<i>' + esc(LABEL[tab]) + '</i> 全部批次）')
    : (b ? '第 <b>' + (ST[tab].batch+1) + '</b> / ' + BATCHES[viewKey()].length + ' 批 · <i>' + esc(b.name) + '</i> · ' + b.items.length + ' 条'
         : '<i>' + esc(LABEL[tab]) + '</i> 还没有数据');
  // 搜索态：批导航**禁用**（不是「点了顺手把搜索清掉」—— 那会无声毁掉你刚输的词）。
  // 命中结果是跨批次的，换批对搜索结果没有意义；想换批先 Esc 清搜索。
  const sBusy = filtering;
  const nb = document.getElementById('newer'), ob = document.getElementById('older');
  nb.disabled = sBusy || (ST[tab].batch === 0);
  ob.disabled = sBusy || (ST[tab].batch >= BATCHES[viewKey()].length-1);
  nb.title = sBusy ? '清除搜索和时长筛选后可换批' : '更新的一批（[）';
  ob.title = sBusy ? '清除搜索和时长筛选后可换批' : '更早的一批（]）';
  document.getElementById('spager').style.display = filtering ? 'flex' : 'none';
  document.getElementById('posBtn').disabled = sBusy;
  document.getElementById('sprev').disabled = (!total || ST[tab].spage === 0);
  document.getElementById('snext').disabled = (!filtering || ST[tab].spage * SEARCH_CAP + SEARCH_CAP >= total);
  document.getElementById('swhere').textContent = filtering ? ('第 ' + (ST[tab].spage+1) + ' / ' + Math.max(1, Math.ceil(total/SEARCH_CAP)) + ' 页') : '';
  // Search changes do not affect the year/quarter/batch controls.
  const navKey = JSON.stringify([viewKey(), ST[tab].batch, BATCHES[viewKey()].map(b => [b.q,b.part,b.parts,b.items.length])]);
  if (renderNavKey !== navKey){
    buildNav(); buildStrip(); renderNavKey = navKey;
  }
  document.querySelectorAll('#posPop button').forEach(button => { button.disabled = filtering; });
  if (filtering) closePos();

  g.classList.remove('masonry');
  // 走默认/单批路径时，确保没有残留的全局快排视图（搜索、换标签、点"还原"都会回到这里）。
  // 清掉 .stack + 懒挂哨兵，避免搜索/换批结果被套进 stack 布局。
  if (g.classList.contains('stack')){
    g.classList.remove('stack');
    if (stkObs){ stkObs.disconnect(); stkObs = null; }
  }
  g.setAttribute('role', 'region');
  const summary = filtering
    ? LABEL[tab] + ' · 筛选命中 ' + total + ' 条 · 时长' + DURATION_RANGES[duration] + ' · 第 ' + (ST[tab].spage + 1) + ' 页'
    : LABEL[tab] + ' · ' + (tab === 'recent' ? (recentDay || '暂无记录') : '第 ' + (ST[tab].batch + 1) + ' 批') + ' · ' + hits.length + ' 条';
  if (g.getAttribute('aria-label') !== summary) g.setAttribute('aria-label', summary);
  const status = document.getElementById('searchStatus');
  if (status.textContent !== summary) status.textContent = summary;
  if (!hits.length){
    const message = filtering ? '没有匹配结果' +
        '<em class="esub">试试其他关键词，或打开「筛选」调整条件。</em>' +
        (q ? '<button class="ghost" id="eclr">清空搜索</button>' : '')
      : (BATCHES[viewKey()].length ? '此批次暂无作品'
         : (tab === 'bin' ? '回收站为空<em class="esub">播放时确认已删除或转私密的作品，会自动归档到这里。</em>'
            : (tab === 'hot' ? esc(CatLabel) + '暂无作品<em class="esub">点「规则」调整筛选条件，保存后自动重建。</em>'
               : (tab === 'recent' ? (personalAccount && !personalReady ? '个人数据尚未载入' : '暂无观看记录')
                  : (tab === 'clips' ? '一条收藏夹还是空的<em class="esub">在别的标签里右键卡片，或播放器底下那颗收藏按钮，一下就收进来。</em>'
                     : '暂无' + esc(LABEL[tab]) + '作品<em class="esub">点侧栏「更新库」同步作品。</em>')))));
    const emptyMessage = tab === 'follow' && !filtering && !DATA.follow.length
      ? (following.size ? '已关注作者暂时没有本地作品' : '还没有关注作者') +
        '<em class="esub">打开作品，在播放侧栏点「＋ 关注」即可添加。仅汇集本地收藏和喜欢，不获取新作品，也不同步抖音关注。</em>'
      : message;
    if (g.dataset.empty !== emptyMessage){
      g.innerHTML = '<div class="empty">' + emptyMessage + '</div>';
      g.dataset.empty = emptyMessage;
    }
    return;
  }
  delete g.dataset.empty;
  reconcileCards(g, hits, q);
}

// Keep existing cards, decoded covers and focused controls when their data is unchanged.
// Only the current grid is retained, so switching through the library cannot grow a DOM cache.
const cardState = new WeakMap();
function cardSignature(d){
  const s = [!!d.dead, d.desc,d.author,d.author_uid,d.cover,d.tag,d.q,d.dur,d.publish,d.digg,
             d.window,d.sources,following.has(authKey(d))];
  const hit = d.hit;
  if (Array.isArray(hit)) hit.forEach(t => s.push(t));
  return s.join('\u241f');
}
function reconcileCards(g, hits, q){
  const active = g.contains(document.activeElement) ? document.activeElement : null;
  const activeCard = active && active.closest('.card');
  const activeIndex = activeCard ? Array.from(g.children).indexOf(activeCard) : -1;
  const previous = new Map(Array.from(g.children).filter(el => el.classList.contains('card')).map(el => [el.dataset.id, el]));
  const wanted = new Set(hits.map(d => d.aweme_id));
  // Per-render field snapshot of each item (covers in-place field edits and the
  // array-valued hit list without stringifying the whole card on every render).
  const snap = new Map(hits.map(d => [d, cardSignature(d)]));
  const isReusable = d => {
    const node = previous.get(d.aweme_id);
    const state = node && cardState.get(node);
    return !!(state && state.item === d && state.signature === snap.get(d) && state.q === q && state.tab === tab);
  };
  const reusedCount = hits.reduce((n, d) => n + (isReusable(d) ? 1 : 0), 0);
  for (const child of Array.from(g.children)) if (!wanted.has(child.dataset.id)) child.remove();
  let frag = null, fragNodes = [];
  const createNew = d => {
    if (!frag) frag = document.createDocumentFragment();
    const t = document.createElement('template');
    t.innerHTML = cardHTML(d, q);
    const fresh = t.content.firstElementChild;
    cardState.set(fresh, {item:d, signature:snap.get(d), q, tab});
    frag.append(fresh); fragNodes.push(fresh);
    return fresh;
  };
  if (reusedCount === 0){
    // Fast path: nothing survives -> parse all cards in one detached template pass
    // and commit the whole grid in a single DOM write instead of per-card
    // create/replace/insert round trips.
    hits.forEach(createNew);
    g.replaceChildren(frag);
  } else {
    // Keyed diff: keep surviving nodes in place, parse + insert only the new ones.
    let cursor = g.firstElementChild;
    for (const d of hits){
      let node;
      if (isReusable(d)){
        node = previous.get(d.aweme_id);
        if (node !== cursor) g.insertBefore(node, cursor);
      } else {
        const prevNode = previous.get(d.aweme_id);
        node = createNew(d);
        if (prevNode && prevNode.parentNode === g){
          if (cursor === prevNode) cursor = node;
          prevNode.replaceWith(node);
        }
        if (node !== cursor) g.insertBefore(node, cursor);
      }
      cursor = node.nextElementSibling;
    }
  }
  for (let i = 0; i < hits.length; i++){
    const d = hits[i];
    const node = g.children[i];
    if (!node) continue;
    const focused = d.aweme_id === ST[tab].focus;
    if (node.classList.contains('focus') !== focused) node.classList.toggle('focus', focused);
  }
  if (active && !active.isConnected){
    const next = previous.get(activeCard.dataset.id);
    const target = next && next.isConnected ? next : g.children[Math.min(Math.max(0, activeIndex), g.children.length - 1)];
    const equivalent = target && active.dataset.action && target.querySelector('[data-action="' + active.dataset.action + '"]');
    const control = equivalent || (target && target.querySelector('.shot-play'));
    if (control) control.focus({preventScroll:true});
  }
}
// ═══════ 四档快排 · 跨季度堆叠（opt-in：ST[tab].sort；默认 null 时本段完全不跑，默认模型零变化）═══════
// 最新/最早 = 全部季度按「新季/老季在上」堆叠，下滑用一条淡横线切进下一季度（section 间懒挂载）；
// 最热/最长 = 跨全部季度全局平铺排序。content-visibility 让屏外 section 几乎零重排成本。
// 触发条件严格：仅 非搜索 && 非作者模式 && 点了档 才进这里；否则 render() 走原来的单批快路（回归闸全绿）。
const STK_CHUNK = 500;          // 一次挂一段的卡片数（首段≈当前一批密度；其余滚动到位再挂）
let stkObs = null;             // 底部哨兵 IntersectionObserver（只挂"下滑进下一段"）
function stackActive(){ return !!(ST[tab].sort) && !searching() && !authorMode; }
function stackList(mode){
  const vk = viewKey(), base = DATA[vk] || [];
  if (mode === 'hot')  return base.slice().sort((a,b)=>(b.digg||0)-(a.digg||0));
  if (mode === 'long') return base.slice().sort((a,b)=>(b.dur||0)-(a.dur||0));
  // new/old：按季度标签分块（同宽 "YYYYQN" 直接字典序比，2026Q3>2026Q2>…，与批次表顺序无关）。
  // 组内保持 DATA 原序（稳定排序：同季返回 0 不乱序）。未知季度一律垫底。
  const desc = (mode !== 'old');   // 最新=新季在上(标签大者前置)；最早=老季在上(标签小者前置)
  return base.slice().sort((a,b)=>{
    const qa = String(a.q || ''), qb = String(b.q || '');
    if (!qa && !qb) return 0;
    if (!qa) return 1;                 // 未知季度垫底
    if (!qb) return -1;
    if (qa === qb) return 0;           // 同季保持原序（稳定）
    return desc ? (qa < qb ? 1 : -1) : (qa < qb ? -1 : 1);
  });
}
function stkSection(list, start, qmode){
  // 建一段：季度切换处插一条"不太起眼的淡横线+季度标题"，其余都是 .card（复用 cardHTML）
  const sec = document.createElement('div');
  sec.className = 'qsec';
  const frag = document.createDocumentFragment();
  let prevQ = start > 0 ? (list[start-1].q || '未知') : null;
  const end = Math.min(start + STK_CHUNK, list.length);
  for (let i = start; i < end; i++){
    const d = list[i], qq = d.q || '未知';
    if (qmode && (prevQ === null || qq !== prevQ)){
      const head = document.createElement('div');
      head.className = 'qsec-head';
      head.innerHTML = '<span class="qsec-ttl">' + esc(qq) + '</span><span class="qsec-bar" aria-hidden="true"></span>';
      frag.appendChild(head);
    }
    const t = document.createElement('template');
    t.innerHTML = cardHTML(d, '');
    frag.appendChild(t.content.firstElementChild);
    prevQ = qq;
  }
  sec.appendChild(frag);
  return sec;
}
function renderStacked(mode){
  const g = document.getElementById('grid');
  const qmode = (mode === 'new' || mode === 'old');
  const list = stackList(mode);
  const total = list.length;
  // 顶栏：全局视图下换批无意义（命中跨季，同搜索态逻辑）—— 批导航禁用
  document.getElementById('where').innerHTML =
    '<i>' + esc(LABEL[tab]) + '</i> · ' + SORT_LABEL[mode] + ' · 全部 <b>' + total + '</b> 条' +
    (qmode ? ' · 下滑进下一季' : '');
  const nb = document.getElementById('newer'), ob = document.getElementById('older');
  nb.disabled = ob.disabled = true; nb.title = ob.title = '全局排序中，点「还原」可换批';
  document.getElementById('posBtn').disabled = true;
  if (document.getElementById('spager')) document.getElementById('spager').style.display = 'none';
  g.classList.add('stack');
  g.innerHTML = '';
  if (!total){
    g.innerHTML = '<div class="empty">' + esc(LABEL[tab]) + ' 暂无作品<em class="esub">点侧栏「更新库」同步作品。</em></div>';
    g.dataset.empty = 1;
    return;
  }
  const first = stkSection(list, 0, qmode);
  first.classList.add('first');      // 首段冷启动不播"下滑淡入"，避免开屏闪一下
  g.appendChild(first);
  let mounted = Math.min(STK_CHUNK, total);
  if (stkObs){ stkObs.disconnect(); stkObs = null; }
  if (total > STK_CHUNK){
    const sent = document.createElement('div'); sent.className = 'qsec-sentinel';
    g.appendChild(sent);
    stkObs = new IntersectionObserver(es => {
      for (const e of es){ if (!e.isIntersecting) continue;
        const sec = stkSection(list, mounted, qmode);
        sec.classList.add('in');
        g.insertBefore(sec, sent);
        mounted += STK_CHUNK;
        if (mounted >= total){ stkObs && stkObs.disconnect(); stkObs = null; }
        break;
      }
    }, { rootMargin: '1400px 0px' });
    stkObs.observe(sent);
  }
}
// ═══════ 默认贯通视图：按批次分段，一直往下滑 ═══════
// 每批一段（.bsec），段头一条下划线 + 「第 N / M 批 · 季度 · 条数」；季度换季时那条线加重。
// 往下滚到接近底部就挂下一批，往回滚就补上一批；离视口很远的段卸掉并补回滚动位置，
// 所以 DOM 不会随着一路下滑无限增长（性能计划 ④：不缓存所有批次的 DOM）。
// 只在 非搜索 && 非作者模式 && 没点排序档 时启用；搜索/作者/快排仍走原来的路径。
let feedKey = null;                 // 当前贯通视图的 viewKey；变了就整块重建
let feedSecs = new Map();           // 批次下标 -> 段元素（没挂的不在表里）
let feedItems = new WeakMap();      // 段元素 -> 填充时用的 items 数组（身份变了才重填）
let feedRaf = 0;
function feedActive(){
  return tab !== 'recent' && !searching() && !authorMode && !ST[tab].sort
    && (BATCHES[viewKey()] || []).some(b => b.items.length > 0);
}
// 离开贯通视图（搜索 / 作者模式 / 快排 / 空态）：摘掉类名和段表，下次进来整块重建。
function feedLeave(g){
  if (g) g.classList.remove('feed');
  feedKey = null; feedSecs = new Map(); feedItems = new WeakMap();
  const where = document.getElementById('where');
  if (where) delete where.dataset.feed;
}
// 焦点 / J K 用：当前真正挂进 DOM 的卡片（贯通视图下跨段，不重建整表）
function mountedCards(){ return Array.from(document.querySelectorAll('#grid .card')); }
function feedLabel(k, b){
  const n = BATCHES[viewKey()].length;
  return '第 <b>' + (k + 1) + '</b> / ' + n + ' 批 · <i>' + esc(b.name || '') + '</i> · ' + b.items.length + ' 条';
}
// 段内按作品 ID 复用卡片节点：只换掉内容变了的那些，没变的卡和已解码的封面原地保留。
function fillCards(host, hits, q, head){
  const active = document.activeElement;
  const activeCard = host.contains(active) && active.closest('.card');
  const activeIndex = activeCard ? Array.from(host.children).indexOf(activeCard) : -1;
  const previous = new Map(Array.from(host.querySelectorAll(':scope > .card')).map(el => [el.dataset.id, el]));
  const wanted = new Set(hits.map(d => d.aweme_id));
  const snap = new Map(hits.map(d => [d, cardSignature(d)]));
  const reusable = d => {
    const node = previous.get(d.aweme_id), state = node && cardState.get(node);
    return !!(state && state.item === d && state.signature === snap.get(d) && state.q === q && state.tab === tab);
  };
  for (const child of Array.from(host.children)){
    if (child !== head && child.classList.contains('card') && !wanted.has(child.dataset.id)) child.remove();
  }
  let cursor = head ? head.nextElementSibling : host.firstElementChild;
  for (const d of hits){
    let node;
    if (reusable(d)) node = previous.get(d.aweme_id);
    else {
      const t = document.createElement('template');
      t.innerHTML = cardHTML(d, q);
      node = t.content.firstElementChild;
      cardState.set(node, {item:d, signature:snap.get(d), q, tab});
      const stale = previous.get(d.aweme_id);
      if (stale && stale.parentNode === host){
        if (cursor === stale) cursor = node;      // 顶替掉游标所在节点，别拿已脱离的节点当参考
        stale.replaceWith(node);
      }
    }
    if (node !== cursor) host.insertBefore(node, cursor);
    cursor = node.nextElementSibling;
  }
  // 焦点所在的卡被换掉 / 移除时，落到相邻的卡上（和单批路径同一套回退）
  if (activeCard && !active.isConnected){
    const next = host.children[Math.min(activeIndex, host.children.length - 1)];
    const target = next?.querySelector('.shot-play');
    if (target) target.focus({preventScroll:true});
  }
}
// 收藏、喜欢和分类一批可达数百条。保留轻量卡位供定位、锚点和键盘使用，只有视口附近
// 的行创建按钮、文字和封面。行高由 CSS Grid 的等高行决定，不依赖固定像素。
const feedWindows = new WeakMap();
function showFeedCard(node){
  if (!node || node.firstElementChild) return;
  const state = cardState.get(node);
  if (!state || state.tab !== tab) return;
  node.innerHTML = cardHTML(state.item, '', true);
  state.signature = cardSignature(state.item);
  feedWindows.get(node.parentElement)?.live.add(node);
}
function fillFeedSlots(sec, items, head){
  const active = document.activeElement;
  const activeCard = sec.contains(active) && active.closest('.card');
  const oldCards = Array.from(sec.children).filter(el => el.classList.contains('card'));
  const activeIndex = activeCard ? oldCards.indexOf(activeCard) : -1;
  const activeAction = activeCard ? active.dataset.action : '';
  const old = new Map(Array.from(sec.children, el => [el.dataset.id, el]));
  old.delete(undefined);
  const live = new Set();
  feedWindows.set(sec, {live});
  let cursor = head.nextElementSibling;
  for (const d of items){
    const id = d.aweme_id;
    let node = old.get(id);
    old.delete(id);
    if (!node){
      node = document.createElement('div');
      node.className = 'card';
      node.dataset.id = id;
    }
    if (node !== cursor) sec.insertBefore(node, cursor);
    cursor = node.nextElementSibling;
    const prior = cardState.get(node);
    const filled = node.firstElementChild;
    if (filled && (!prior || prior.item !== d || prior.signature !== cardSignature(d))) node.replaceChildren();
    if (!prior || prior.item !== d) cardState.set(node, {item:d, tab, q:''});
    if (node.firstElementChild) live.add(node);
    else if (filled || id === ST[tab].focus) showFeedCard(node);
  }
  for (const node of old.values()) node.remove();
  // 被移出/替换的卡片带走了焦点：落到同位置的保留卡槽，保持键盘可继续操作。
  if (activeCard && !active.isConnected){
    const cards = Array.from(sec.children).filter(el => el.classList.contains('card'));
    const same = activeCard.dataset.id ? cards.find(el => el.dataset.id === activeCard.dataset.id) : null;
    const target = same || cards[Math.min(Math.max(0, activeIndex), cards.length - 1)];
    if (target){
      showFeedCard(target);
      const equivalent = activeAction && target.querySelector('[data-action="' + activeAction + '"]');
      const control = equivalent || target.querySelector('.shot-play');
      if (control) control.focus({preventScroll:true});
    }
  }
  // 始终保留一个真实样本供网格测高，包括滚到远处、改变列数时。
  showFeedCard(head.nextElementSibling);
}
function updateFeedWindow(sec){
  const win = feedWindows.get(sec);
  if (!win || !sec.isConnected) return;
  const slots = sec.children, first = slots[1];
  const columns = Number(getComputedStyle(sec).getPropertyValue('--cols')) || 1;
  const top = first.getBoundingClientRect().top;
  const pitch = slots[1 + columns].getBoundingClientRect().top - top;
  if (pitch <= 0) return;
  const count = slots.length - 1;
  const lo = Math.max(0, Math.floor(-top / pitch) - 2) * columns;
  const hi = Math.min(count, (Math.ceil((innerHeight - top) / pitch) + 2) * columns);
  if (lo === win.lo && hi === win.hi) return;
  win.lo = lo; win.hi = hi;
  const keep = new Set([first]);
  for (let i = lo; i < hi; i++){
    const node = slots[i + 1];
    keep.add(node);
    showFeedCard(node);
  }
  for (const node of win.live){
    if (keep.has(node) || node.contains(document.activeElement) || node.dataset.id === ST[tab].focus) continue;
    node.replaceChildren();
    win.live.delete(node);
  }
}
function feedFill(sec, k){
  const batches = BATCHES[viewKey()];
  const b = batches[k];
  const head = sec.querySelector('.bsec-head');
  head.innerHTML = '<span class="bsec-ttl">' + feedLabel(k, b) + '</span>';
  // 换季标记跟着当前批次表走（不能只在挂载时算一次：批次表的季度可能后改）
  const qstart = k > 0 && b.q !== batches[k - 1].q;
  sec.classList.toggle('qstart', qstart);
  feedItems.set(sec, b.items);
  const windowed = (tab === 'like' || tab === 'fav' || tab === 'hot') && b.items.length > 24;
  sec.classList.toggle('windowed', windowed);
  if (windowed){
    fillFeedSlots(sec, b.items, head);
  } else {
    feedWindows.delete(sec);
    fillCards(sec, b.items, '', head);
  }
}
// force：整页 render() 时对**已挂的段**也重跑一遍卡片比对。
// 段内是按签名做 keyed diff 的，没变的卡和已解码封面原地保留；
// 但原地改字段（author_uid、desc…）不会换掉 items 数组，不强制就刷不出来。
function feedMount(g, lo, hi, force){
  const batches = BATCHES[viewKey()];
  // 批次表变短了（关注池重建、移出）：多余的段直接摘掉
  for (const [k, sec] of [...feedSecs]) if (k >= batches.length){ sec.remove(); feedSecs.delete(k); }
  for (let k = Math.max(0, lo); k <= Math.min(batches.length - 1, hi); k++){
    if (feedSecs.has(k)) continue;
    const sec = document.createElement('section');
    sec.className = 'bsec' + (k > 0 && batches[k].q !== batches[k - 1].q ? ' qstart' : '');
    sec.dataset.b = k;
    const head = document.createElement('div');
    head.className = 'bsec-head';
    sec.append(head);
    let ref = null;
    for (const m of [...feedSecs.keys()].sort((a, b) => a - b)){ if (m > k){ ref = feedSecs.get(m); break; } }
    g.insertBefore(sec, ref);
    feedSecs.set(k, sec);
  }
  for (const [k, sec] of feedSecs){
    if (force || feedItems.get(sec) !== batches[k].items) feedFill(sec, k);
  }
}
// 卸掉离视口很远的段。用「锚点元素的位置差」补偿滚动，而不是用段高估算：
// content-visibility 让屏外段只有占位高度，按它算会把画面滚歪。
function feedUnmount(g){
  const drop = [];
  for (const [k, sec] of feedSecs){
    const rect = sec.getBoundingClientRect();
    if (rect.bottom < -1600 || rect.top > window.innerHeight + 1600) drop.push(k);
  }
  if (!drop.length) return;
  const lowest = Math.max(...drop);
  let anchor = null;
  for (const k of [...feedSecs.keys()].sort((a, b) => a - b)){ if (k > lowest){ anchor = feedSecs.get(k); break; } }
  const before = anchor ? anchor.getBoundingClientRect().top : null;
  for (const k of drop){ feedSecs.get(k).remove(); feedSecs.delete(k); }
  if (anchor){
    const after = anchor.getBoundingClientRect().top;
    if (after !== before) window.scrollTo({top: Math.max(0, window.scrollY + (after - before))});
  }
}
// 往视口上方补挂段：插入会改变上方高度，按锚点位置差把滚动位置补回去，画面不跳。
// 锚点取「原本最上面那段」：它一定在插入点之后，插完它只会整体下移，差值就是新增高度。
function feedMountAbove(g, lo, hi){
  const top = Math.min(...feedSecs.keys());
  const anchor = feedSecs.get(top);
  const before = anchor.getBoundingClientRect().top;
  feedMount(g, lo, hi);
  if (!anchor.isConnected) return;
  const after = anchor.getBoundingClientRect().top;
  if (after !== before) window.scrollTo({top: Math.max(0, window.scrollY + (after - before))});
}
function paintWhere(){
  const batches = BATCHES[viewKey()] || [];
  const where = document.getElementById('where');
  // 时间轴 scroll-spy 只挂这一个汇聚点（render/feedSync/setBatch 都走 paintWhere，见 BR-0040）
  paintTimeline();
  if (!where || !batches.length) return;
  const k = Math.min(batches.length - 1, Math.max(0, ST[tab].batch | 0));
  const html = feedLabel(k, batches[k]);
  if (where.dataset.feed !== html){ where.innerHTML = html; where.dataset.feed = html; }
  // 位置弹层里的年 / 季 / 批高亮跟着当前段走
  const navKey = JSON.stringify([viewKey(), k, batches.map(b => [b.q, b.part, b.parts, b.items.length])]);
  if (renderNavKey !== navKey){ buildNav(); buildStrip(); renderNavKey = navKey; }
  document.querySelectorAll('#posPop button').forEach(button => { button.disabled = false; });
  const nb = document.getElementById('newer'), ob = document.getElementById('older');
  nb.disabled = k === 0; ob.disabled = k >= batches.length - 1;
  nb.title = '更新的一批（[）'; ob.title = '更早的一批（]）';
  document.getElementById('posBtn').disabled = false;
  const sp = document.getElementById('spager'); if (sp) sp.style.display = 'none';
}
// 按距离补挂 / 卸载段（不改「当前批」状态）。冻结期和正常同步都走这里。
function feedKeep(g, batches, vh){
  // 往上补：最上面那段还在视口下方时，说明上面有空缺（被卸掉过），补回去
  for (let guard = 0; guard < 8; guard++){
    const lo = Math.min(...feedSecs.keys());
    if (lo === 0 || feedSecs.get(lo).getBoundingClientRect().top <= 0) break;
    feedMountAbove(g, lo - 1, lo - 1);
  }
  // 往下补：最后那段还没到视口下方足够远，就续挂下一批
  for (let guard = 0; guard < 8; guard++){
    const hi = Math.max(...feedSecs.keys());
    if (hi >= batches.length - 1 || feedSecs.get(hi).getBoundingClientRect().bottom > vh + 1600) break;
    feedMount(g, hi + 1, hi + 1);
  }
  feedUnmount(g);
  for (const sec of feedSecs.values()) updateFeedWindow(sec);
}
let feedPass = 0;
let feedLock = 0;   // 跳转动画期间不挂载 / 卸载，避免和平滑滚动互相打架
let feedHold = 0;   // 跳转后短暂冻结「当前批」判定，状态以跳转意图为准
function feedSync(){
  feedRaf = 0;
  if (!feedActive()){ feedPass = 0; return; }
  const g = document.getElementById('grid');
  const batches = BATCHES[viewKey()];
  const vh = window.innerHeight;
  if (Date.now() < feedLock){ paintWhere(); return; }
  if (!feedSecs.size){ feedMount(g, ST[tab].batch, ST[tab].batch); return; }
  // 跳转后的头几帧不重算「当前批」：挂载 / 卸载会让上方高度变化，
  // 拿过渡中的几何去判段会把状态覆盖回隔壁批（实测 setBatch(2) 落到 1）。
  // 但挂载 / 卸载照常做（否则滚回顶部时上面是空的），按钮状态也要跟着当前段刷新。
  if (Date.now() < feedHold){ feedKeep(g, batches, vh); paintWhere(); return; }
  // 当前批 = 视口里第一条**可见**的段（段头已进入视口或段身占住视口上沿）。
  // 不能只按「视口上沿落在哪一段」：批与批之间有间隙，滚到交界时上沿可能还在上一段的尾部。
  // 阈值取吸顶栏下沿：段身越过顶栏才算"当前"
  const barH = (document.getElementById('bar') || {getBoundingClientRect: () => ({height: 0})}).getBoundingClientRect().height;
  const currentAt = () => {
    for (const k of [...feedSecs.keys()].sort((a, b) => a - b)){
      const rect = feedSecs.get(k).getBoundingClientRect();
      if (rect.bottom > barH + 8) return k;
    }
    return ST[tab].batch;
  };
  feedKeep(g, batches, vh);
  const cur = currentAt();
  if (cur !== ST[tab].batch){ ST[tab].batch = cur; paintWhere(); }
  // 挂载 / 卸载会改布局：再补一帧，让位置胶囊和滚动补偿读到稳定后的几何（有界，最多连跑 3 次）
  if (feedPass < 3 && Date.now() >= feedLock){ feedPass++; feedRaf = requestAnimationFrame(feedSync); }
}
function feedOnScroll(){ if (feedRaf || !feedActive()) return; feedPass = 0; feedRaf = requestAnimationFrame(feedSync); }
// 跳转目标批：先算出落点、一次性滚到位，再让同步逻辑接手。
// 不用 smooth —— 平滑滚动要跨多帧，期间每帧的几何都在变，"当前是第几批"会算成中间那一批
// （实测点 ‹ › 会落到隔壁批）。
// 落点校准：卡片带 content-visibility，离屏时按占位高度算；滚过去后上方卡片的真实高度才生效，
// 文档高度变了，落点就偏（实测点 ‹ › 偏了 504px）。有界重测几帧，直到目标段头稳定在吸顶栏下方。
function feedSettle(sec, k, sticky){
  let frames = 0;
  const step = () => {
    if (frames++ > 8 || ST[tab].batch !== k || !sec.isConnected) return;
    const head = sec.querySelector('.bsec-head');
    if (!head) return;
    const want = Math.max(0, head.getBoundingClientRect().top + window.scrollY - sticky - 4);
    if (Math.abs(want - window.scrollY) < 8) return;
    window.scrollTo({top: want, behavior: 'auto'});
    feedHold = Date.now() + 250;
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function feedGoTo(i, scroll=true){
  const batches = BATCHES[viewKey()];
  if (!batches.length) return;
  const k = Math.min(batches.length - 1, Math.max(0, i));
  cancelSearchRender();
  feedLock = 0;
  const g = document.getElementById('grid');
  feedMount(g, Math.max(0, k - 1), Math.min(batches.length - 1, k + 2));
  const sec = feedSecs.get(k);
  if (!sec) return;
  feedHold = Date.now() + 250;
  // 状态必须先落定：feedSettle 用 ST[tab].batch 校验"跳转是否还成立"，晚一步就会被当成过期
  ST[tab].batch = k;
  if (scroll){
    // 落点 = 段头贴在吸顶栏正下方（段头要**看得见**，否则"第一条可见段"会算成上一批）。
    const bar = document.getElementById('bar');
    const sticky = bar ? bar.getBoundingClientRect().height : 0;
    const head = sec.querySelector('.bsec-head');
    void sec.offsetHeight;
    const anchor = head.getBoundingClientRect().height > 0 ? head : (sec.querySelector('.card') || sec);
    window.scrollTo({top: Math.max(0, anchor.getBoundingClientRect().top + window.scrollY - sticky - 4), behavior: 'auto'});
    feedSettle(sec, k, sticky);
  }
  const first = sec.querySelector('.card');
  if (first){ ST[tab].focus = first.dataset.id; paintFocus(); }
  paintWhere();
  // 过渡效果：目标段从下方轻轻滑入 + 闪一下底色（纯 CSS，不影响几何）
  if (scroll){
    sec.classList.remove('flash', 'arrive');
    void sec.offsetWidth;
    sec.classList.add('flash', 'arrive');
  }
  if (!feedRaf) feedRaf = requestAnimationFrame(feedSync);
}
function renderFeed(restoreFeed=false){
  const g = document.getElementById('grid');
  const batches = BATCHES[viewKey()];
  // 从搜索/快排/空态回来：网格里没有段 → 整块重置
  const rebuild = feedKey !== viewKey() || !g.querySelector(':scope > .bsec');
  if (rebuild){
    g.replaceChildren(); feedSecs = new Map(); feedItems = new WeakMap(); feedKey = viewKey();
  }
  g.classList.remove('masonry', 'stack');
  g.classList.add('feed');
  if (stkObs){ stkObs.disconnect(); stkObs = null; }
  g.setAttribute('role', 'region');
  delete g.dataset.empty;
  const k = Math.min(batches.length - 1, Math.max(0, ST[tab].batch | 0));
  ST[tab].batch = k;
  feedMount(g, k, k, true);
  // 从搜索/快排回来：段头对齐到吸顶栏下方，停在离开前那一批（否则回到顶批）
  if (rebuild && restoreFeed){
    // 标签返回只定位一次。feedSettle 专用于跳批，不能再把阅读位置推回段头。
    const a = ST[tab].feedAnchor;
    const sec = feedSecs.get(k);
    if (a && sec.querySelector('[data-id="' + CSS.escape(a.id) + '"]')){
      restoreAnchor(a);
    } else if (window.scrollY || ST[tab].sy){
      window.scrollTo({top:ST[tab].sy || 0, behavior:'instant'});
    }
    feedHold = 0;
  } else if (rebuild){
    const sec = feedSecs.get(k);
    const bar = document.getElementById('bar');
    if (sec){
      const sticky = bar ? bar.getBoundingClientRect().height : 0;
      void sec.offsetHeight;
      const head = sec.querySelector('.bsec-head');
      const anchor = head && head.getBoundingClientRect().height > 0 ? head : (sec.querySelector('.card') || sec);
      window.scrollTo({top: Math.max(0, anchor.getBoundingClientRect().top + window.scrollY - sticky - 4), behavior: 'auto'});
      feedSettle(sec, k, sticky);
    }
    feedHold = Date.now() + 250;
  }
  const summary = LABEL[tab] + ' · 第 ' + (k + 1) + ' / ' + batches.length + ' 批 · 下滑看下一批';
  if (g.getAttribute('aria-label') !== summary) g.setAttribute('aria-label', summary);
  const status = document.getElementById('searchStatus');
  if (status.textContent !== summary) status.textContent = summary;
  paintWhere();
  paintFocus();
  for (const sec of feedSecs.values()) updateFeedWindow(sec);
  if (!feedRaf) feedRaf = requestAnimationFrame(feedSync);
}
window.addEventListener('scroll', feedOnScroll, {passive:true});
window.addEventListener('resize', feedOnScroll, {passive:true});
new ResizeObserver(feedOnScroll).observe(document.getElementById('grid'));
function paintSortbar(){
  const bar = document.getElementById('sortBar'); if (!bar) return;
  const m = ST[tab].sort;
  const off = searching() || !!authorMode;
  bar.classList.toggle('off', off);
  bar.querySelectorAll('.sortbtn[data-sort]').forEach(b => {
    const v = b.dataset.sort;
    b.classList.toggle('on', (v === m) || (v === '__reset' && m === null && !off));
  });
  const r = document.getElementById('sortReset'); if (r) r.hidden = off || m === null;
}
function setSort(m){
  if (tab === 'recent' || searching() || authorMode) return;
  ST[tab].sort = m;
  if (m){
    // 进全局排序：清掉时长/搜索词（排序的是全库），回到顶
    if (ST[tab].duration !== 'all'){ ST[tab].duration='all'; ST[tab].spage=0; }
    document.getElementById('search').value = '';
    const c = document.getElementById('sclr'); if (c) c.hidden = true;
    window.scrollTo({top:0});
  }
  render();
  focusFirst();        // 进/出全局排序后，焦点落到对应视图的第一张卡（stack 走已挂卡片、默认走原 visible()）
}
(function initSortBar(){
  // 旧生成页的 HTML shell 没有 #sortBar（refresh 只迁 JS/CSS、保留旧壳）→ 缺失就自建插入，
  // 与侧栏分类区同一套路（动态建 DOM，不依赖 HTML 壳）。新壳已有则直接复用。
  let bar = document.getElementById('sortBar');
  if (!bar){
    bar = document.createElement('div');
    bar.className = 'sortbar'; bar.id = 'sortBar';
    bar.setAttribute('role','group'); bar.setAttribute('aria-label','快速排序');
    bar.innerHTML = '<span class="sortbar-lbl">排序</span>'
      + '<button class="sortbtn" type="button" data-sort="new"  title="全部季度，新季在上，下滑进老季">最新</button>'
      + '<button class="sortbtn" type="button" data-sort="old"  title="全部季度，老季在上，下滑进新季">最早</button>'
      + '<button class="sortbtn" type="button" data-sort="hot"  title="跨全部季度按点赞热度从高到低">最热</button>'
      + '<button class="sortbtn" type="button" data-sort="long" title="跨全部季度按时长从长到短">最长</button>'
      + '<button class="sortbtn" type="button" data-sort="__reset" id="sortReset" title="回到默认（只看当前这批的原分类浏览）" hidden>还原</button>';
    const anchor = document.querySelector('.duration-bar') || document.querySelector('nav.sub');
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(bar, anchor);
    else document.body.appendChild(bar);
  }
  placeWhere();
  bar.addEventListener('click', e => {
    const b = e.target.closest('.sortbtn'); if (!b) return;
    setSort(b.dataset.sort === '__reset' ? null : b.dataset.sort);
  });
})();
function cardHTML(d, q, contentsOnly=false){
  const id = esc(d.aweme_id), title = splitDesc(d.desc).text || '（无标题）';
  // 失效条目（库已无 / 被回收）：灰卡占位 + 单条删除，不静默清理（用户已拍板）
  if (d.dead){
    const rm = tab === 'recent'
      ? '<button type="button" class="ghost" data-action="recent-del" data-id="' + id + '" title="从观看历史删除">删除</button>'
      : (tab === 'clips' ? '<button type="button" class="ghost" data-action="clip-item-del" data-vid="' + id + '" data-clip="' + esc(viewKey() || '') + '" title="从这个夹子移除">从夹子移除</button>' : '');
    return '<div class="card dead" data-id="' + id + '">' +
      '<div class="shot deadshot" aria-hidden="true"><span>已失效</span></div>' +
      '<div class="body"><div class="desc dead-desc">已失效</div>' +
      '<div class="meta dead-ops">' + rm + '</div></div></div>';
  }
  const historyDelete = tab === 'recent'
    ? '<button type="button" class="ghost recent-delete" data-action="recent-del" data-id="' + id + '" aria-label="从观看历史删除：' + esc(title) + '">删除</button>' : '';
  const action = tab === 'bin' ? '去原页 ↗' : '播放';
  const img = '<img loading="lazy" decoding="async" referrerpolicy="no-referrer" alt="" src="./covers/' + id + '.jpg">';
  return (contentsOnly ? '' : '<div class="card" data-id="' + id + '">') +
    '<div class="shot"><button type="button" class="shot-play" data-action="play" aria-label="' + esc(action + '：' + title) + '">' +
    img + '<span class="play-hint" aria-hidden="true">' + (tab === 'bin' ? action : '▶ 播放') + '</span></button>' +
    '<div class="cover-badges"><span class="q">' + esc(d.tag || d.q || '时间未知') + '</span>' +
    '<span class="dur">' + (d.dur > 0 ? fmtDur(d.dur) : '图文') + '</span></div>' +
    (tab === 'hot' ? '<button type="button" class="exc" data-action="exclude" title="移出分类（X）" aria-label="移出这条作品">移出 ✕</button>' +
      '<button type="button" class="manage-author" data-action="exclude-author" title="把这位作者的作品移出当前分类">移出作者</button>' : '') +
    '</div><div class="body">' +
    '<button type="button" class="desc" data-action="play" title="' + esc(title) + '">' + hi(title, q) + '</button>' +
    '<div class="meta auth"><button type="button" class="au" data-action="author" data-author="' + esc(d.author || '') +
      '" data-author-uid="' + esc(authKey(d)) + '" title="看 TA 在库里的所有作品" aria-label="' + esc('浏览作者：' + (d.author || '未知作者')) + '">' + '<span class="author-at" aria-hidden="true">@</span>' + (hi((d.author || '').replace(/^@+\s*/, ''), q) || '未知作者') + '</button>' +
    '<span class="pub">' + esc((d.publish || '').slice(0,10)) + '</span>' +
    '<span class="likes">♥ ' + esc(String(d.digg ?? '-')) + '</span></div>' +
    (tab === 'hot' ? '<div class="hitrow">' + (d.hit || []).map(t => '<button type="button" data-q="' + esc(t) + '" title="只搜「' + esc(t) + '」">#' + esc(t) + '</button>').join('') + '</div>' : '') +
    '<div class="meta win" title="' + esc(LABEL[tab] + ' ' + (d.window || '') + (d.sources ? ' · 原' + d.sources : '')) + '">' +
      esc(LABEL[tab]) + ' ' + esc(d.window) + (d.sources ? ' · 原' + esc(d.sources) : '') + '</div>' + historyDelete + (contentsOnly ? '</div>' : '</div></div>');
}
const gridEl = document.getElementById('grid');
let gridPointerActive = false;
// Hold pending search DOM changes until a complete pointer click has been dispatched.
// Otherwise input blur (or the timer between pointerdown/up) can replace its target.
gridEl.addEventListener('pointerdown', () => { gridPointerActive = true; }, true);
function releaseGridPointer(){
  if (!gridPointerActive) return;
  setTimeout(() => { gridPointerActive = false; flushSearchRender(); }, 0);
}
document.addEventListener('pointerup', releaseGridPointer, true);
document.addEventListener('pointercancel', releaseGridPointer, true);
window.addEventListener('blur', releaseGridPointer);
gridEl.addEventListener('error', e => {
  const img = e.target;
  if (img.tagName !== 'IMG') return;
  const card = img.closest('.card');
  const d = card && (IDX[viewKey()] || {})[card.dataset.id];
  if (d && d.cover && !img.dataset.f){ img.dataset.f = '1'; img.src = d.cover; return; }
  const fallback = document.createElement('span');
  fallback.className = 'thumbfail'; fallback.textContent = '封面缺失';
  img.replaceWith(fallback);
}, true);
gridEl.addEventListener('click', e => {
  const control = e.target.closest('button');
  if (!control || !gridEl.contains(control)) return;
  if (control.id === 'eclr'){ clearSearch(); render(); document.getElementById('search').focus(); return; }
  if (control.hasAttribute('data-q')){
    const box = document.getElementById('search');
    openSearchLine(); box.value = control.dataset.q;
    searchInput.oninput({target:box, isComposing:false}); flushSearchRender();
    window.scrollTo({top:0}); return;
  }
  const card = control.closest('.card');
  if (!card) return;
  const id = card.dataset.id;
  if (control.dataset.action === 'play') openVideo(id);
  else if (control.dataset.action === 'author'){
    openPlay(id);
    setPlayerHud(true); setPlayerMore(true);
    openAuthorMode();
  }
  else if (control.dataset.action === 'follow') toggleFollowing(control.dataset.uid);
  else if (control.dataset.action === 'exclude') excCard(id);
  else if (control.dataset.action === 'exclude-author'){
    const d = (IDX[viewKey()] || {})[id];
    if (tab === 'hot' && d) askExcludeAuthor(d.author, authKey(d));
  }
  else if (control.dataset.action === 'recent-del') removeRecentEntry(id);
  else if (control.dataset.action === 'clip-item-del') removeClipItem(control.dataset.vid, control.dataset.clip);
});
// 卡片右键：一下把这条放进／拿出「一条收藏夹」；失效卡片没有这个入口
gridSafeContext();
function gridSafeContext(){
  const g = document.getElementById('grid');
  g.addEventListener('contextmenu', e => {
    const card = e.target.closest('#grid .card');
    if (!card || card.classList.contains('dead') || card.classList.contains('clip-row')) return;
    const vid = card.dataset.id;
    if (!vid || !resolveRow(vid)) return;
    e.preventDefault();
    clipToggle(vid);
  });
}
gridEl.addEventListener('focusin', e => {
  const card = e.target.closest('.card');
  if (card){ const old = ST[tab].focus; ST[tab].focus = card.dataset.id; paintFocus(old); }
});

// Space belongs to active playback, even when a toolbar button has focus.
// Capture both halves before button/native-video defaults: keyup can click a
// focused button even if focus moved during an asynchronous video change.
let playSpaceDown = false;
function playbackSpace(e){
  if (e.key !== ' ' && e.code !== 'Space') return;
  const held = playSpaceDown;
  if (e.type === 'keyup') playSpaceDown = false;
  if (!playBox.classList.contains('on')) return;
  if (!held && (e.isComposing || e.keyCode === 229 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey)) return;
  const path = e.composedPath();
  if (!held && path.some(el => el instanceof Element &&
      (el.isContentEditable || el.matches('input:not(#vtrack,#ctrack),textarea,select,[role="textbox"],[role="slider"]:not(#vtrack,#ctrack),#plcomments,#commentsToggle,.clip-pick') ||
       el.matches('#playerMore button:not(#plclose,#plrot,#pllink),.player-rail button,#plhide,#imgbar button')))) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (e.type === 'keyup' || held || e.repeat) return;
  playSpaceDown = true;
  if (imgState) { imgToggleLive(); return; }
  const v = curVideo();
  if (v) { if (v.paused) startPlay(v, playId); else v.pause(); }
}
window.addEventListener('keydown', playbackSpace, true);
window.addEventListener('keyup', playbackSpace, true);
window.addEventListener('blur', () => { playSpaceDown = false; });

// Direction keys are reserved for playback in the play layer; in browse mode they
// drive batch / quarter navigation. Text editing and system/IME combinations retain
// their native behavior.
let navArrowLast = 0;   // 长按节流：两次动作最小间隔 120ms（setBatch 幂等兑底）
window.addEventListener('keydown', e => {
  if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)) return;
  if (e.target instanceof Element && e.target.closest('dialog[open]')) return;
  if (e.isComposing || e.keyCode === 229 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
  if (e.composedPath().some(el => el instanceof Element &&
      (el.isContentEditable || el.matches('select,textarea,[role="textbox"],input:not([type="range"]):not([type="checkbox"]):not([type="radio"]):not([type="button"]):not([type="submit"]):not([type="reset"])')))) return;
  if (['modal3','modal2','modal','catrule','set'].some(id => document.getElementById(id)?.classList.contains('on'))) return;
  if (playBox.classList.contains('on') && e.target instanceof Element &&
      e.target.closest('input,select,[role="slider"],#commentsToggle,#plcomments,.clip-pick,#playerMore')) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  if (!playBox.classList.contains('on')){
    // 浏览态：↑/↓ 换批，←/→ 换季（粒度只到季度）；到端不循环（setBatch 钳位 / jumpQuarter 端部 return）
    if (searching()) return;
    if (document.getElementById('posPop')?.classList.contains('on')) return;   // 位置弹层开着：交给它
    const now = performance.now();
    if (navArrowLast && now - navArrowLast < 120) return;
    navArrowLast = now;
    if (e.key === 'ArrowUp') jump(-1);
    else if (e.key === 'ArrowDown') jump(1);
    else if (e.key === 'ArrowLeft') jumpQuarter(-1);
    else jumpQuarter(1);
    return;
  }
  if (e.key === 'ArrowLeft') stepPlay(-1);
  else if (e.key === 'ArrowRight') stepPlay(1);
  else setVolume(volLevel + (e.key === 'ArrowUp' ? .05 : -.05));
}, true);

// Keep native Tab navigation inside whichever dialog is currently open.
document.addEventListener('keydown', e => {
  if (e.key !== 'Tab') return;
  const dialog = ['modal3','modal2','modal','catrule','set','play'].map(id => document.getElementById(id)).find(el => el.classList.contains('on'));
  if (!dialog) return;
  const wakingHud = dialog === playBox && playerHud && !playerHudVisible();
  if (wakingHud) setPlayerHud(true);
  const tabScope = dialog === playBox && playerHud ? playerHud : dialog;
  const controls = Array.from(tabScope.querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]'))
    // tabindex="-1" 是「可点但不算停靠点」（比如提示胶囊的关闭键），别让它抢 Tab
    .filter(el => el.tabIndex >= 0 && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
  if (!controls.length) return;
  const first = controls[0], last = controls[controls.length - 1], active = document.activeElement;
  if (wakingHud || !tabScope.contains(active) || active === playerViewport || (e.shiftKey ? active === first : active === last)){
    (e.shiftKey ? last : first).focus(); e.preventDefault();
  } else if (tabScope === playerHud && !e.shiftKey && active.id === 'plmute') {
    const volume = document.getElementById('vtrack');
    if (controls.includes(volume)) { volume.focus(); e.preventDefault(); }
  }
});
document.addEventListener('keydown', e => {
  if (e.isComposing || e.keyCode === 229) return;   // 输入法候选期间，按键只交给输入法
  if (e.ctrlKey || e.metaKey || e.altKey) return;               // 浏览器和系统组合键不触发页面单键操作
  // F9：现场自诊（任何界面都能按）—— 黑屏时按一下，把这一刻的状态摊在屏幕上，顺便写进 play_log
  if (e.key === 'F9') { toggleDiag(); e.preventDefault(); return; }
  if (playBox.classList.contains('on')) {
    const pk = e.key.toLowerCase();
    const target = e.target;
    if (!(target instanceof Element)) return;
    if (e.key === 'Escape') {
      if (e.repeat) { e.preventDefault(); return; }
      if (playBox.contains(document.fullscreenElement)) closePlay();
      else if (clipPickEl && playBox.contains(clipPickEl)) closeClipPicker(true);
      else if (authorMode) exitAuthorMode();
      else closePlay();
      e.preventDefault();
      return;
    }
    if (topDialogOpen()) return;
    if (target.isContentEditable || target.closest('input:not([type="range"]),textarea,select,[role="textbox"]')) return;
    if (e.key === 'Enter' && target.closest('button,a[href]')) return;
    if (pk === 'm' || pk === 'f'){
      e.preventDefault();
      if (e.repeat) return;
      if (pk === 'f' && !e.shiftKey) toggleBig();
      if (pk === 'm'){
        if (e.shiftKey || !playerHud) toggleMute();
        else togglePlayerControls();
      }
      return;
    }
    if (target.closest('#commentsToggle,#plcomments,.clip-pick')) return;
    if (imgState && (pk === 'a' || pk === 'd') && !e.shiftKey && !e.defaultPrevented &&
        !target.closest('dialog[open]')) {
      imgStep(pk === 'a' ? -1 : 1);
      e.preventDefault();
      return;
    }
    if (imgState && pk === 's' && !e.shiftKey && !e.defaultPrevented) {
      toggleImageSpread();
      e.preventDefault();
      return;
    }
    if (pk === 'o' && e.shiftKey) { openDouyin(playId); e.preventDefault(); }
    else if (pk === 'l') { cycleMode(); e.preventDefault(); }
    else if (pk === 'r') { cycleRot(); e.preventDefault(); }
    else if (pk === 'j') { stepPlay(1); e.preventDefault(); }
    else if (pk === 'k') { stepPlay(-1); e.preventDefault(); }
    return;
  }
  if (document.getElementById('modal').classList.contains('on') ||
      document.getElementById('modal2').classList.contains('on') ||
      document.getElementById('modal3').classList.contains('on') ||
      document.getElementById('set').classList.contains('on')) {         // 确认框 / 设置开着时不响应快捷键
    if (e.key === 'Escape') { closeModal(); closeModal2(); if (typeof closeAsk3 === 'function') closeAsk3(); closeSet(); }
    return;
  }
  // 分类规则面板：跟设置同一档 —— 开着时别的键不响应，Esc 关掉它（输入框里的 Esc 也走这条，
  // 别让「改了个字按 Esc」变成清空搜索）
  if (catRuleBox.classList.contains('on')) {
    if (e.key === 'Escape') { closeCatRule(); e.preventDefault(); }
    return;
  }
  if (posPopEl.classList.contains('on') && e.key === 'Escape') { closePos(); return; }
  // 2026-11-14 修「点击搜索以后 Esc 关不掉」：原来只在 e.target 是 INPUT 时处理 Esc。
  // 可是点过卡片 / 滚过页面之后焦点已经离开输入框，Esc 就落到下面的通用键处理里、什么都不做 ——
  // 搜索行明明还开着却关不掉。现在只要搜索行在，Esc 一律「清词 + 收起搜索行」。
  if (e.key === 'Escape' && barEl.classList.contains('searching')) {
    escSearch();
    e.preventDefault();
    return;
  }
  if (e.target.closest?.('#librarySearchPanel')) return;
  if (e.target.tagName === 'INPUT') {
    if (e.key === 'Escape') escSearch();
    return;
  }
  const k = e.key.toLowerCase();
  if (k === 'j') { move(1); e.preventDefault(); }
  else if (k === 'k') { move(-1); e.preventDefault(); }
  // O 走 openVideo：**回收站里要跳去抖音原页**（那边已经确认放不出来了），其余标签才是页内播放
  else if (k === 'o') { if (ST[tab].focus) { if (e.shiftKey) openDouyin(ST[tab].focus); else openVideo(ST[tab].focus); } }
  // X = 把焦点卡从分类里移出（只有分类页有这条；收藏/喜欢是账号真实状态，这页不改）
  else if (k === 'x' && tab === 'hot') { if (ST[tab].focus) { excCard(ST[tab].focus); e.preventDefault(); } }
  // 搜索态下批导航一律不响应（按钮也禁用了，见 render）：命中结果跨批次，换批只会把搜索清掉
  else if (k === '[' && !searching()) { jump(-1); }
  else if (k === ']' && !searching()) { jump(1); }
  else if (e.key === '{' && !searching()) { jumpQuarter(-1); }
  else if (e.key === '}' && !searching()) { jumpQuarter(1); }
  else if (k === '1') { setTab('fav'); }
  else if (k === '2') { setTab('hot'); }      // 分类（2026-10-25，插在收藏和喜欢中间）
  else if (k === '3') { setTab('like'); }
  else if (k === '4') { setTab('bin'); }
  else if (k === '5') { setTab('follow'); }
  else if (k === '6') { setTab('recent'); }
  else if (k === '7') { setTab('clips'); }
  else if (k === ',' || k === '?') { openSet(); e.preventDefault(); }   // , 或 ? = 设置（快捷键 + 操作说明）
  else if (k === '/') { openSearchLine(); e.preventDefault(); }
  else if (e.key === 'PageUp' && searching()) {
    if (ST[tab].spage > 0) { ST[tab].spage--; focusFirst(); render(); window.scrollTo({top:0}); }
    e.preventDefault(); }
  else if (e.key === 'PageDown' && searching()) {
    if (ST[tab].spage * SEARCH_CAP + SEARCH_CAP < hitAll(ST[tab].q).length) { ST[tab].spage++; focusFirst(); render(); window.scrollTo({top:0}); }
    e.preventDefault(); }
});

document.querySelectorAll('.tab').forEach(el => el.onclick = () => setTab(el.dataset.tab));

/* 顶部搜索行与位置弹层（bridge-ui 版） */
const barEl = document.getElementById('bar');
function openSearchLine(){
  barEl.classList.add('searching');
  const b = document.getElementById('search');
  b.focus(); b.select();
}
function closeSearchLine(){
  barEl.classList.remove('searching');
  document.getElementById('search').blur();
}
// Esc = 清掉当前标签的搜索词 + 收起搜索行。**焦点不在输入框里也要有效**：
// 点过卡片 / 滚过页面之后焦点就离开 input 了，这正是「搜完按 Esc 没反应」的原因。
function escSearch(){
  const b = document.getElementById('search');
  if (ST[tab].q || (b && b.value)){ clearSearch(); render(); }
  closeSearchLine();
}
document.getElementById('searchBtn').onclick = openSearchLine;
document.getElementById('search').addEventListener('focus', () => barEl.classList.add('searching'));

const posPopEl = document.getElementById('posPop');
const posBtnEl = document.getElementById('posBtn');
function openPos(){
  if (searching()) return;
  posPopEl.classList.add('on');
  posBtnEl.setAttribute('aria-expanded', 'true');
  const r = posBtnEl.getBoundingClientRect();
  const w = posPopEl.offsetWidth;
  posPopEl.style.top = Math.round(r.bottom + 6) + 'px';
  posPopEl.style.left = Math.round(Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w))) + 'px';
}
function closePos(){
  posPopEl.classList.remove('on');
  posBtnEl.setAttribute('aria-expanded', 'false');
}
posBtnEl.onclick = e => {
  e.stopPropagation();
  posPopEl.classList.contains('on') ? closePos() : openPos();
};
posPopEl.addEventListener('click', e => { if (e.target.closest('button')) closePos(); });
document.addEventListener('click', e => {
  if (!e.target.closest('#posPop') && !e.target.closest('#posBtn')) closePos();
});
document.getElementById('sprev').onclick = () => { if (ST[tab].spage > 0) { ST[tab].spage--; focusFirst(); render(); window.scrollTo({top:0}); } };
document.getElementById('snext').onclick = () => { if (ST[tab].spage * SEARCH_CAP + SEARCH_CAP < hitAll(ST[tab].q).length) { ST[tab].spage++; focusFirst(); render(); window.scrollTo({top:0}); } };
document.querySelectorAll('#durationFilter button').forEach(button => {
  button.onclick = () => setDuration(button.dataset.duration);
});
document.getElementById('durationClear').onclick = () => setDuration('all');
document.addEventListener('click', e => {
  const menu = document.getElementById('durationMenu');
  if (!menu.contains(e.target)) menu.open = false;
});
document.addEventListener('keydown', e => {
  const menu = document.getElementById('durationMenu');
  if (e.key === 'Escape' && !e.isComposing && e.keyCode !== 229 && menu.open){
    e.preventDefault(); e.stopImmediatePropagation(); menu.open = false;
    menu.querySelector('summary').focus({preventScroll:true});
  }
}, true);
const searchInput = document.getElementById('search');
let librarySearchMenu;
let searchHistoryPending = false;
function rememberSearch(){
  if (!searchHistoryPending) return;
  searchHistoryPending = false;
  librarySearchMenu?.remember(ST[tab].q);
}
document.addEventListener('DOMContentLoaded', () => {
  librarySearchMenu = LibrarySearch.mount({
    menu: document.getElementById('durationMenu'),
    current: () => ({state:ST[tab], rows:DATA[viewKey()] || [],
      durationLabel:ST[tab].duration !== 'all' ? DURATION_RANGES[ST[tab].duration] : ''}),
    apply: setAdvancedSearch,
    replay: value => {
      openSearchLine();
      searchInput.value = value;
      searchInput.oninput({target:searchInput, isComposing:false});
      searchHistoryPending = true; rememberSearch(); flushSearchRender();
    },
    historyKey: () => acctPref() + 'bridge.librarySearchHistory'
  });
  librarySearchMenu.paint();
}, {once:true});
let searchRenderTimer = null;
let searchComposing = false;
// A tab/cat/batch switch triggered from the search box will flush + render the
// target view itself; rendering the leaving page first (the old blur behaviour)
// is a second, throwaway DOM commit. Detect that intent on blur, let the switch
// consume it, and fall back to a bounded timer for cancelled/empty-target cases.
let navFromSearch = null;
// When the user types in search and then clicks a tab / sub-cat button, the
// blur event fires BEFORE the click handler. The old code flushed + rendered
// the leaving page first (a second, throwaway DOM commit). Instead: detect
// that focus is moving into #tabs / #catTabs, suspend the pending timer, and
// let setTab / switchCatKey consume it. A 500 ms fallback re-arms if the
// switch didn't actually happen (pointer cancelled, Tab key focus, etc.).
function maybeDeferNavFromSearch(related){
  if (searchRenderTimer === null) return false;
  const control = related && related.closest
    ? related.closest('button,input,select,textarea,a,summary,[role="button"]') : null;
  if (control && control.closest('#tabs, #catTabs, #sidebarCatsInner')){
    // Kill the 100 ms timer so it cannot paint the leaving page.
    clearTimeout(searchRenderTimer);
    searchRenderTimer = null;
    // If the switch handler never runs (cancelled pointer, Tab focus, empty
    // relatedTarget), a bounded fallback re-arms the pending render.
    navFromSearch = {
      from: viewKey(),
      timer: setTimeout(function(){
        const snap = navFromSearch; navFromSearch = null;
        if (snap && snap.from === viewKey()) scheduleSearchRender();
      }, 500)
    };
    return true;
  }
  return false;
}
function beginNavFromSearch(){
  rememberSearch();
  if (navFromSearch){
    navFromSearch.consumed = true;
    clearTimeout(navFromSearch.timer);
    navFromSearch = null;
  }
  cancelSearchRender();
}
function cancelSearchRender(){
  if (searchRenderTimer !== null) clearTimeout(searchRenderTimer);
  searchRenderTimer = null;
  document.getElementById('grid').setAttribute('aria-busy', 'false');
}
function flushSearchRender(){
  if (searchRenderTimer === null || gridPointerActive) return;
  cancelSearchRender(); render();
}
function scheduleSearchRender(){
  searchRenderTimer = setTimeout(() => {
    if (gridPointerActive){ scheduleSearchRender(); return; }
    searchRenderTimer = null; render();
  }, 100);
}
searchInput.addEventListener('compositionstart', () => { searchComposing = true; cancelSearchRender(); });
searchInput.addEventListener('compositionend', () => {
  searchComposing = false;
  searchInput.oninput({target: searchInput, isComposing: false}); render();
});
searchInput.oninput = e => {
  if (e.isComposing || searchComposing) return;
  if (ST[tab].q === e.target.value && ST[tab].spage === 0) return;
  ST[tab].q = e.target.value; ST[tab].spage = 0; ST[tab].focus = null;
  searchHistoryPending = true;
  invalidateFilterPlayback();
  document.getElementById('sclr').hidden = !e.target.value;
  cancelSearchRender();
  document.getElementById('grid').setAttribute('aria-busy', 'true');
  scheduleSearchRender();
};
searchInput.addEventListener('blur', e => {
  if (!searchComposing) rememberSearch();
  if (maybeDeferNavFromSearch(e.relatedTarget)) return; // switch will consume the pending render
  flushSearchRender();
});
searchInput.addEventListener('keydown', e => {
  if (e.key !== 'Enter' || e.isComposing || searchComposing) return;
  rememberSearch();
  flushSearchRender();
});
// 搜索框里的 ✕：一键清空（语义同 Esc），清完把焦点还给输入框
document.getElementById('sclr').onclick = () => {
  const b = document.getElementById('search');
  b.value = ''; clearSearch(); render(); b.focus();
};
// ---------------- 更新库：自己画的确认框 + 进度 ----------------
// 进度从哪来：脚本把「阶段 + 已处理条数」写进 douyin_data/progress.png 的宽高
// （stage*20000 + value），这里每 2 秒读一次尺寸 —— file:// 页面对本地文件 fetch 会被
// CORS 拒，但 <img> 能加载、naturalWidth/Height 读得到，跟 stamp.png 同一招。
// 抓取是增量的（没有"总共多少条"），所以不假装有百分比：流动条 + 已处理计数就够。
const STAGE = {
  1: {t:'正在验证抖音登录态',     s:''},
  2: {t:'正在抓取收藏',           s:' 条'},
  3: {t:'正在抓取喜欢',           s:' 条'},
  4: {t:'正在补封面 · 重建页面',  s:'%'},
  5: {t:'更新出错',               s:'', bad:true},
  6: {t:'被抖音限流，正在等恢复', s:''},
};
const modal  = document.getElementById('modal');
const modal2 = document.getElementById('modal2');
const updBtn = document.getElementById('upd');
const updFullBtn = document.getElementById('updfull');
const updBox = document.getElementById('updbox');
const updLbl = document.getElementById('updlbl');
const updT   = document.getElementById('updt');
let updRunning = false, updStage = 0, started = 0, lastProbe = 0, updFull = false, updErrorShown = false;

// 跑更新时两个按钮一起禁掉（防连点由 update.ps1 那边兜底，这里只是别让手多点）
function setSyncStatus(state, text){
  const dot = document.getElementById('syncStatus'), toggle = document.getElementById('syncToggle');
  if (!dot || !toggle) return;
  dot.dataset.state = state; toggle.title = text; toggle.setAttribute('aria-label', '同步：' + text);
}
function setBusy(on){
  updBtn.disabled = on; updFullBtn.disabled = on;
  if (!(window.BRIDGE_ACCOUNT && window.BRIDGE_ACCOUNT.managed))
    setSyncStatus(on ? 'warning' : 'ready', on ? '正在同步' : '就绪');
}

function clock(ms){
  const s = Math.max(0, Math.round(ms / 1000));
  return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}
function showUpd(){ updBox.classList.add('on'); }
function hideUpd(ms){ setTimeout(() => { if (!updRunning) updBox.classList.remove('on'); }, ms); }

function openModal(){ modal.classList.add('on'); document.getElementById('mgo').focus(); }
function closeModal(){ modal.classList.remove('on'); }
function openModal2(){ modal2.classList.add('on'); document.getElementById('f2go').focus(); }
function closeModal2(){ modal2.classList.remove('on'); }
updBtn.onclick = () => { if (!updRunning) openModal(); };
updFullBtn.onclick = () => { if (!updRunning) openModal2(); };
document.getElementById('mcancel').onclick = closeModal;
document.getElementById('mgo').onclick = () => { closeModal(); startUpdate(PROTOCOL, false); };
document.getElementById('f2cancel').onclick = closeModal2;
document.getElementById('f2go').onclick = () => { closeModal2(); startUpdate(PROTOCOL_FULL, true); };
modal.onclick = e => { if (e.target === modal) closeModal(); };
modal2.onclick = e => { if (e.target === modal2) closeModal2(); };
// 设置弹层（快捷键 + 操作说明）：顶栏「设置」、底栏「设置与说明」、逗号键三个入口；
// Esc / ✕ / 点遮罩关闭。它和两个确认框共用同一个快捷键守卫（开着时别的键一律不响应）。
const setBox = document.getElementById('set');
// 外观主题：dark / light / auto（跟随系统）。
const THEME_KEY = 'bridge.theme';
const themeSeg = document.getElementById('themeseg');
const sysDark = () => { try { return matchMedia('(prefers-color-scheme: dark)').matches; } catch (e) { return true; } };
function readTheme(){
  try { const v = readPersonalSetting(THEME_KEY); return v === 'light' || v === 'dark' || v === 'auto' ? v : 'dark'; }
  catch (e) { return 'dark'; }
}
function applyTheme(choice, save){
  if (save && !personalEditAllowed()) return;
  const mode = choice || 'auto';
  const dark = mode === 'auto' ? sysDark() : mode === 'dark';
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  if (themeSeg) themeSeg.querySelectorAll('button').forEach(b => {
    const on = (b.dataset.theme || 'auto') === mode;
    b.classList.toggle('on', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  if (save) {
    try { writePersonalSetting(THEME_KEY, mode); } catch (e) { toast('主题偏好未保存。'); }
  }
}
if (themeSeg) themeSeg.querySelectorAll('button').forEach(b => b.onclick = () => applyTheme(b.dataset.theme, true));
try { applyTheme(readTheme(), false); } catch (e) {}
try {
  const mq = matchMedia('(prefers-color-scheme: dark)');
  if (mq.addEventListener) mq.addEventListener('change', () => { if (readTheme() === 'auto') applyTheme('auto', false); });
} catch (e) {}
// 顶栏日/夜快切按钮：dark↔light 直接切；若当前是 auto，先按系统当前态落到具体再切，避免"点了没反应"。
(function initThemeToggle(){
  const btn = document.getElementById('themeToggle');
  if (!btn) return;
  function syncIcon(){
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    btn.title = dark ? '切换到日模式' : '切换到夜模式';
  }
  btn.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme');      // 实际生效态（dark/light）
    applyTheme(cur === 'dark' ? 'light' : 'dark', true);
    syncIcon();
  });
  syncIcon();
  // applyTheme 由主题跟随/手动改动后也要同步 title；图标显隐交给 CSS 的 html[data-theme]
  try {
    const ob = new MutationObserver(syncIcon);
    ob.observe(document.documentElement, {attributes:true, attributeFilter:['data-theme']});
  } catch (e) {}
})();
// Existing generated pages retain their shell; migrate settings before indexing panes.
(function simplifySettings(){
  setBox.querySelectorAll('.snav [data-pane="browse"], .snav [data-pane="play"], .snav [data-pane="lib"], .pane[data-pane="browse"], .pane[data-pane="play"], .pane[data-pane="lib"]').forEach(node => node.remove());
  const display = setBox.querySelector('.snav [data-pane="display"]');
  if (display) display.textContent = '显示';
  const misc = setBox.querySelector('.pane[data-pane="misc"]');
  if (misc) {
    const excluded = misc.querySelector('#exclist');
    const section = excluded && excluded.closest('.sec');
    if (section) {
      misc.querySelectorAll(':scope > .sec').forEach(node => { if (node !== section) node.remove(); });
      section.classList.add('first');
    }
  }
  setBox.querySelectorAll('.snav .sgroup').forEach(node => node.remove());
})();
function paintPersonalStatus(){
  const status = document.getElementById('personalStatus');
  if (!status) return;
  status.textContent = personalError || personalActionLabel[personalAction] || (personalLoading ? '正在载入个人数据…' : '') ||
    (personalDirty() ? '尚有更改待保存。' : '') || personalResult ||
    (personalReady ? '' : '请从 Local Box 桌面入口使用备份和恢复。');
  status.dataset.error = String(!!personalError);
  const busy = !personalReady || !!personalAction || personalLoading || !personalOwner();
  document.getElementById('personalBackup').disabled = busy;
  const path = document.getElementById('personalPath');
  path.disabled = busy;
  document.getElementById('personalRestore').disabled = busy || !path.value.trim();
  document.getElementById('personalRetry').hidden = !personalError || (!personalDirty() && personalReady);
  document.getElementById('personalRetry').disabled = personalLoading || !!personalAction;
}
async function retryPersonal(){
  if (personalLoading || personalAction) return;
  if ((!personalReady || personalConflict) && !await loadPersonal()) return;
  await flushPersonal();
}
async function runPersonalAction(action, path){
  if (!personalEditAllowed()) return;
  const restoring = action === 'restore';
  if (restoring) saveWatchProgress(true);
  personalError = '';
  personalResult = '';
  personalAction = action;
  paintPersonalStatus();
  try {
    if (!await flushPersonal()) {
      if (!personalError) personalFailure('请先保存更改', new Error('可在设置中点「重试」。'));
      return;
    }
    if (restoring) personalCanMigrate = false;
    const result = await personalRequest(action, restoring ? {path} : {});
    if (restoring) {
      if (!await loadPersonal()) return;
      personalResult = '已恢复。' + (result.rebuildRequired ? ' 资料库文件有变化，重建后可查看。' : '') +
        (result.backupPath ? '\n恢复前的备份：' + result.backupPath : '');
    } else {
      if (typeof result.path !== 'string' || !result.path) throw new Error('服务未返回备份路径。');
      personalResult = '备份已保存：' + result.path;
    }
  } catch (error) {
    // 请求中断时服务端可能已经开始恢复。下次写入前重新确认服务端状态。
    const rejected = ['backup_not_found', 'invalid_backup_path', 'invalid_backup', 'backup_account_mismatch'].includes(error.code);
    if (restoring && !rejected) personalReady = false;
    personalFailure(restoring ? (rejected ? '恢复失败' : '无法确认恢复结果') : '备份失败', error);
  } finally {
    personalAction = '';
    paintPersonalStatus();
  }
}
function initPersonalSettings(){
  if (!personalAccount) return;
  const section = document.createElement('section');
  section.className = 'sec';
  section.innerHTML = '<h3>个人数据</h3><div class="personal-tools">' +
    '<button type="button" id="personalBackup" class="ghost">创建备份</button>' +
    '<input id="personalPath" type="text" placeholder="备份文件路径" aria-label="备份文件路径" spellcheck="false">' +
    '<button type="button" id="personalRestore" class="ghost">恢复备份</button></div>' +
    '<p id="personalStatus" role="status"></p><button type="button" id="personalRetry" class="ghost" hidden>重试</button>';
  const pane = setBox.querySelector('.pane[data-pane="misc"]') || document.getElementById('account-panel');
  pane.append(section);
  const path = document.getElementById('personalPath');
  path.oninput = paintPersonalStatus;
  document.getElementById('personalBackup').onclick = () => runPersonalAction('backup');
  document.getElementById('personalRestore').onclick = () => {
    const value = path.value.trim().replace(/^"(.*)"$/, '$1');
    if (!value) return;
    ask3('恢复备份？', '此操作会用备份替换本账号的数据。', '恢复备份', () => runPersonalAction('restore', value));
  };
  document.getElementById('personalRetry').onclick = retryPersonal;
  paintPersonalStatus();
}
initPersonalSettings();
// 分区导航：一次只显示一页（.pane），打开设置时回到「显示」
const setNav   = [...setBox.querySelectorAll('.snav [data-pane]')];
const setPanes = [...setBox.querySelectorAll('.pane[data-pane]')];
function showPane(name){
  setNav.forEach(b => {
    const on = b.dataset.pane === name;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  setPanes.forEach(p => {
    const on = p.dataset.pane === name;
    p.classList.toggle('on', on);
    if (on) p.scrollTop = 0;
  });
}
setNav.forEach(b => b.onclick = () => showPane(b.dataset.pane));
// 展开 / 收起：偏好随个人数据保留。
const setSheet = setBox.querySelector('.sheet');
const setExpand = document.getElementById('setexpand');
const EXPAND_KEY = 'bridge.setwide';
function setWide(on, save){
  if (save && !personalEditAllowed()) return;
  setSheet.classList.toggle('wide', !!on);
  if (setExpand) {
    setExpand.setAttribute('aria-pressed', on ? 'true' : 'false');
    setExpand.classList.toggle('on', !!on);
  }
  if (save) {
    try { writePersonalSetting(EXPAND_KEY, on ? '1' : null); }
    catch (e) { toast('设置窗口偏好未保存。'); }
  }
}
if (setExpand) setExpand.onclick = () => setWide(!setSheet.classList.contains('wide'), true);
try { setWide(readPersonalSetting(EXPAND_KEY) === '1', false); } catch (e) {}
// 搜索设置：只过滤左栏（命中唯一一项时自动切过去），跟参考图的行为一致
const setSearch = document.getElementById('setsearch');
const setNone = document.getElementById('setnone');
const setGroups = [...setBox.querySelectorAll('.snav .sgroup')];
function filterSetNav(){
  const q = (setSearch ? setSearch.value : '').trim().toLowerCase();
  let shown = 0;
  setNav.forEach(b => {
    const aliases = personalAccount && b.dataset.pane === 'misc' ? ' 个人数据 创建备份 恢复备份 迁移' : '';
    const hit = !q || ((b.textContent || '') + aliases).toLowerCase().includes(q);
    b.hidden = !hit;
    if (hit) shown++;
  });
  setGroups.forEach(g => {
    let any = false;
    let node = g.nextElementSibling;
    while (node && !node.classList.contains('sgroup')) {
      if (node.classList.contains('snavitem') && !node.hidden) any = true;
      node = node.nextElementSibling;
    }
    g.hidden = !any;
  });
  if (setNone) setNone.hidden = shown > 0;
  if (q && shown === 1) {
    const only = setNav.find(b => !b.hidden);
    if (only) showPane(only.dataset.pane);
  }
}
if (setSearch) {
  setSearch.addEventListener('input', filterSetNav);
  setSearch.addEventListener('keydown', e => {
    if (e.key === 'Escape') { e.stopPropagation(); setSearch.value = ''; filterSetNav(); setSearch.blur(); }
  });
}
function openSet(){
  setBox.classList.add('on'); showPane('display');
  if (setSearch) { setSearch.value = ''; filterSetNav(); }
  document.getElementById('setclose').focus(); paintExcluded();
}
function closeSet(){ setBox.classList.remove('on'); }
document.getElementById('setopen').onclick  = openSet;
document.getElementById('setopen2').onclick = openSet;
document.getElementById('setclose').onclick = e => { e.currentTarget.blur(); closeSet(); };
setBox.onclick = e => { if (e.target === setBox) closeSet(); };
// 每行几个视频（设置 → 显示）：写 body[data-cols]，CSS 用它在断点之后覆盖 --cols。
// 「默认」摘掉属性，回到按窗口宽度自适应。
const COLS_KEY = 'bridge.cols';
const COLS_OK = [4, 5, 6, 8];
const colSeg = document.getElementById('colseg');
function readCols(){
  try {
    const n = parseInt(readPersonalSetting(COLS_KEY) || '', 10);
    return COLS_OK.indexOf(n) >= 0 ? n : 0;
  } catch (e) { return 0; }
}
function setCols(n, save){
  if (save && !personalEditAllowed()) return;
  if (n) document.body.dataset.cols = String(n);
  else delete document.body.dataset.cols;
  if (colSeg) colSeg.querySelectorAll('button').forEach(b =>
    b.classList.toggle('on', (parseInt(b.dataset.cols, 10) || 0) === n));
  if (save) {
    try { writePersonalSetting(COLS_KEY, n ? String(n) : null); }
    catch (e) { toast('列数偏好未保存。'); }
  }
}
if (colSeg) colSeg.querySelectorAll('button').forEach(b =>
  b.onclick = () => setCols(parseInt(b.dataset.cols, 10) || 0, true));
// 开局就把上次选的列数贴上，不用等打开设置。整段包 try：这段要是抛错，
// 后面的 render() 就不会跑，页面会一张卡都没有 —— 宁可列数回到默认，也不能白屏。
try { setCols(readCols(), false); } catch (e) {}
// 播放层：按钮 + 点遮罩关闭（点舞台里面不关）
document.getElementById('plbig').onclick = toggleBig;
document.querySelectorAll('#iMode button').forEach(b => {
  b.title = '播完怎么办：' + MODE_TIP[b.dataset.mode];
  b.onclick = () => setMode(b.dataset.mode);
});
document.getElementById('plclose').onclick = closePlay;
if (playerHud){
  document.getElementById('plhide').onclick = () => setPlayerHud(false);
  playerMoreBtn.onclick = () => setPlayerMore(playerMore.hidden, true);
  const favBtn = document.getElementById('plfavorite');
  favBtn.onclick = () => {
    if (!playId) return;
    clipToggle(playId);
    favBtn.classList.remove('fav-pop');
    void favBtn.offsetWidth;
    favBtn.classList.add('fav-pop');
  };
  favBtn.addEventListener('animationend', () => favBtn.classList.remove('fav-pop'));
  const media = screenBox();
  playBox.addEventListener('pointermove', () => {
    if (!playerOperationMode) return;
    if (!playerHudVisible()) showPlayerHud();
    scheduleHudFade();
  });
  playBox.addEventListener('pointerdown', e => {
    playerHud.removeAttribute('data-keyboard');
    if (e.button === 0 && e.isPrimary && e.target.matches('#ctrack,#vtrack')) {
      hudDrag = {pointerId:e.pointerId, target:e.target};
      e.target.closest('#plvol')?.setAttribute('data-dragging', '');
    }
    scheduleHudFade();
  }, true);
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    window.addEventListener(type, clearHudDrag, true);
  }
  window.addEventListener('blur', () => clearHudDrag());
  window.addEventListener('keydown', () => {
    if (!playBox.classList.contains('on')) return;
    playerHud.setAttribute('data-keyboard', '');
    scheduleHudFade();
  }, true);
  for (const type of ['focusin', 'focusout', 'pointerover', 'pointerout', 'click', 'change']) {
    playerHud.addEventListener(type, () => queueMicrotask(scheduleHudFade));
  }
  for (const type of ['play', 'pause', 'ended', 'emptied']) {
    media.addEventListener(type, scheduleHudFade, true);
  }
  const commentsToggle = document.getElementById('commentsToggle');
  const panelObserver = new MutationObserver(scheduleHudFade);
  panelObserver.observe(playerMoreBtn, {attributes:true, attributeFilter:['aria-expanded']});
  if (commentsToggle) panelObserver.observe(commentsToggle, {attributes:true, attributeFilter:['aria-expanded']});
  document.addEventListener('bridge:playchange', () => {
    clearHudDrag();
    if (playerOperationMode && !playerHudVisible()) hidePlayerHud(false);
    scheduleHudFade();
  });
  media.addEventListener('pointerdown', () => {
    if (!playerMore.hidden) setPlayerMore(false);
    const comments = document.getElementById('commentsToggle');
    if (comments?.getAttribute('aria-expanded') === 'true') comments.click();
    focusPlayer();
  });
}
// 播放面板里的「加入／移出 一条收藏夹」：和卡片右键同一个动作
document.getElementById('plclips').onclick = () => { if (playId) clipToggle(playId); };
// 图集翻页按钮：翻到头再点就换条；键盘 ←/→ 始终换条
document.getElementById('imgprev').onclick = () => { if (!(imgState && imgStep(-1))) stepPlay(-1); };
document.getElementById('imgnext').onclick = () => { if (!(imgState && imgStep(1))) stepPlay(1); };
document.getElementById('cplay').onclick = () => {
  if (imgState) { imgToggleLive(); return; }
  const v = curVideo(); if (v){ if (v.paused) startPlay(v, playId); else v.pause(); }
};
const playSeek = document.getElementById('ctrack');
if (playSeek instanceof HTMLInputElement){
  playSeek.oninput = () => {
    const v = curVideo();
    if (v && Number.isFinite(v.duration)) v.currentTime = Number(playSeek.value) / Number(playSeek.max) * v.duration;
  };
} else playSeek.onmousedown = startCtlSeek;
document.getElementById('plmute').onclick = toggleMute;
document.getElementById('plspeed').onchange = e => setPlaybackRate(e.target.value);
document.getElementById('plprev').onclick = () => stepPlay(-1);
document.getElementById('plnext').onclick = () => stepPlay(1);
const playVolume = document.getElementById('vtrack');
if (playVolume instanceof HTMLInputElement) playVolume.oninput = () => setVolume(Number(playVolume.value) / 100);
else playVolume.onmousedown = startVolSeek;
paintVol();
playBox.onclick = e => { if (e.target === playBox) closePlay(); };

function startUpdate(uri, full){
  updRunning = true; updStage = 0; started = Date.now(); updFull = !!full; updErrorShown = false;
  setBusy(true);
  updLbl.className = 'lbl';
  updLbl.textContent = full ? '正在启动全量重扫…' : '正在启动更新…';
  updT.textContent = '0:00';
  showUpd();
  launchBridge(uri || PROTOCOL);   // 自定义协议：让 Windows 替页面起进程（file:// 页面不能起）
  lastProbe = 0;                     // 立刻开始看进度（定时器那边会马上读一次）
}

let progressProbe = 0;
function lookProgress(){
  const probe = ++progressProbe;
  const img = new Image();
  img.onload = () => {
    if (probe !== progressProbe) return;
    const n = (img.naturalWidth - 100) + (img.naturalHeight - 100) * 400;
    const stage = Math.floor(n / 20000), value = n % 20000;
    if (stage === 0) {                       // 0 = 空闲/收工
      updErrorShown = false;
      // 刚点下去那几秒，隐藏进程还没写下第一条进度（wscript+pwsh 起腿要 1 秒上下），
      // 这时读到 0 不能当成「收工」—— 否则会闪一下「更新完成 · 没有新条目」、按钮还解禁。
      if (updRunning && (updStage > 0 || Date.now() - started > 4000)) finishUpdate();
      else if (!updRunning && !document.getElementById('syncToggle').title && !(window.BRIDGE_ACCOUNT && window.BRIDGE_ACCOUNT.managed)) setSyncStatus('ready', '就绪');
      return;
    }
    if (stage === 5) {                      // 出错是终态：只结算一次，不能把页面永远卡在“更新中”
      if (!updRunning && updErrorShown) return;
      updErrorShown = true;
      if (!updRunning) started = Date.now();
      updRunning = true; updStage = 5;
      showUpd();
      finishUpdate();
      return;
    }
    updErrorShown = false;
    if (!updRunning) {                       // 更新是从 cmd / 计划任务起的：页面也照样显示进度
      updRunning = true; started = Date.now();
      setBusy(true); showUpd();
    }
    updStage = stage;
    const s = STAGE[stage] || {t:'正在更新', s:''};
    updLbl.className = 'lbl' + (s.bad ? ' bad' : '');
    updLbl.innerHTML = esc((updFull ? '全量 · ' : '') + s.t) +
                      (value ? ' · 已 <b>' + value + '</b>' + esc(s.s || '') : '');
    updT.textContent = clock(Date.now() - started);
  };
  img.onerror = () => {
    if (probe !== progressProbe) return;
    // 读不到 progress.png = 还没人写进度（没起来，或者已经收工）
    if (updRunning && updStage === 0 && Date.now() - started > 12000){
      updLbl.className = 'lbl bad';
      updLbl.textContent = '没等到进度 · 看 douyin_data/update.log';
      if (!(window.BRIDGE_ACCOUNT && window.BRIDGE_ACCOUNT.managed)) setSyncStatus('error', '未收到同步进度');
    }
  };
  img.src = './progress.png?t=' + Date.now();
}

function finishUpdate(){
  const failed = (updStage === 5);
  updRunning = false; updStage = 0;
  updLbl.removeAttribute('title');
  const roundStart = started;
  setBusy(false);
  updLbl.className = 'lbl' + (failed ? ' bad' : '');
  updLbl.textContent = failed ? '更新出错（看 douyin_data/update.log）' : '更新完成';
  updT.textContent = clock(Date.now() - started);
  if (!(window.BRIDGE_ACCOUNT && window.BRIDGE_ACCOUNT.managed)) setSyncStatus(failed ? 'error' : 'ready', failed ? '同步失败' : '同步完成');
  if (failed) { hideUpd(9000); return; }
  // stamp 变了 = 真出新数据 → 不用等常规那 20 秒；但也不再把页面从脚下抽掉
  const img = new Image();
  img.onload = () => {
    const v = (img.naturalWidth - 100) + (img.naturalHeight - 100) * 400;
    if (updRunning || started !== roundStart) return;
    if (v > dataBuild) { requestRefresh(v); hideUpd(0); return; }
    updLbl.textContent = '更新完成 · 没有新条目';
    hideUpd(6000);
  };
  img.onerror = () => hideUpd(4000);
  img.src = './stamp.png?t=' + Date.now();
}

// 进度轮询：**只由一个定时器驱动**。曾经写成"递归 setTimeout 链 + 6 秒慢查"，
// 结果页面加载那一瞬间链会因为 updRunning 还是 false 而断掉（两个 img 请求都还没回调），
// 之后没人再启动它 —— 页面就永远卡在第一次读到的阶段上。别再改回递归链。
setInterval(() => {
  const gap = updRunning ? 2000 : 6000;      // 更新在跑：每 2 秒看一眼；空闲：每 6 秒瞄一下
  if (Date.now() - lastProbe < gap) return;
  lastProbe = Date.now();
  lookProgress();
}, 500);
setInterval(() => { if (updRunning) updT.textContent = clock(Date.now() - started); }, 1000);
lookProgress();                                    // 打开页面时可能正在跑更新（比如从 cmd 起的）

// ---------------- 分类「移出」（2026-10-25）----------------
// 规则表（CATEGORIES）挑得再准也会有男的混进来。这里给一刀人工：点卡片左上角「移出」或按 X，
// 这张卡立刻从分类里消失；同时把 id 交给本地解析服务写进 douyin_data/exclude.json，
// 下次重建（更新库，或提示条上的「重建」）就从数据里彻底剔除 —— 计数、批次跟着一起变。
// 页面依旧一个文件都不写：落盘在 play_resolve.py 那边，跟回收站 recycle.json 同一套路。
// 收藏 / 喜欢两栏**没有**这个功能：那是账号里的真实状态，删不删是抖音那边的事。
const EXC = new Set();            // 运行期已移出的 id（构建时就剔除的那些压根不在 DATA 里）
let toastTimer = 0;

function paintCounts(){
  const n = t => (DATA[t] || []).length;
  const setCount = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  // 顶栏「分类」的计数跟当前子分类走（每个子标签在 catTabs 行里各报各的数）
  // n-hot 在「筛选」移入侧栏分类区后不再作为库标签存在，统一走 setCount 容错
  setCount('n-fav', n('fav'));
  setCount('n-hot', n(catKey));
  setCount('n-like', n('like'));
  setCount('n-bin', n('bin'));
  setCount('n-follow', n('follow'));
  setCount('n-recent', recent.length);
  setCount('n-clips', n('clips'));
  document.getElementById('sub').innerHTML =
    '收藏 <b>' + n('fav') + '</b> 条 · ' + esc((CAT_META[catKey] && CAT_META[catKey].label) || CatLabel) +
    ' <b>' + n(catKey) + '</b> 条 · 喜欢 <b>' +
    n('like') + '</b> 条 · 回收站 <b>' + n('bin') + '</b> 条 · 快照 __SNAPSHOT__';
}
function hideToast(){
  clearTimeout(toastTimer);
  document.getElementById('toast').classList.remove('on');
}
function toast(msg, opt){
  opt = opt || {};
  document.getElementById('tmsg').textContent = msg;
  document.getElementById('tundo').style.display = opt.undo ? '' : 'none';
  document.getElementById('trebuild').style.display = opt.rebuild ? '' : 'none';
  const box = document.getElementById('toast');
  box.dataset.id = opt.id || (opt.ids && opt.ids.length === 1 ? opt.ids[0] : '') || '';
  box.dataset.ids = opt.ids ? JSON.stringify(opt.ids) : '';
  box.dataset.catKey = opt.catKey || ((tab === 'hot') ? catKey : 'hot');
  box.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, opt.ms || 9000);
}
// 真删，不只是藏起来：切批次、搜索、播放列表都不会再碰到它（移出后不该还能"下一条"播到）。
// **只动分类这一栏**：同一个 id 在「喜欢」/「收藏」里是另一份数据 —— 移出分类不该把喜欢也删了。
// 2026-10-25 踩到：这里当初顺手把 DATA[t] 全过滤了一遍，用户移出 17 张后喜欢页少了 17 条、
// 顶栏计数从 26540 掉到 26523，看着像"喜欢丢了"，其实是页面内存里被我们删的（数据文件没动）。
function dropRow(id){
  EXC.add(id);
  // 移出的是「当前子分类」这一份（catKey），不动别的子分类，更不动收藏/喜欢
  if (tab === 'hot'){
    const k = catKey;
    if (DATA[k]) DATA[k] = DATA[k].filter(d => d.aweme_id !== id);
    if (IDX[k]) delete IDX[k][id];
    if (BATCHES[k]) for (const b of BATCHES[k]) b.items = b.items.filter(d => d.aweme_id !== id);
    const st = CAT_ST[k] || ST.hot;
    if (st && st.focus === id) st.focus = null;
  }
}
// 写账本。解析服务空闲会自退（IDLE_EXIT），不在就用 tiktokbridge 协议把它拉起来再试三次
// （1.2s / 2s / 3.5s —— 拉起是 wscript → pythonw → 起服务，冷的时候两秒多才应门）。
// ids 可以是单条字符串，也可以是数组（点作者名一次移出 TA 的全部）。
function postExclude(ids, d, undo, originCatKey){
  const one = !Array.isArray(ids);
  // 移出写进「当前子分类」的账本（catKey），跟 Python 侧 build_categories 的分账本对齐
  const body = JSON.stringify({
    id: one ? ids : undefined,
    ids: one ? undefined : ids,
    tab: originCatKey || ((tab === 'hot') ? catKey : 'hot'),
    undo: !!undo,
    author: d ? (d.author || '') : '',
    desc: d ? (d.desc || '').slice(0, 80) : ''
  });
  const put = () => bridgeFetch(RESOLVER + '/exclude', {method: 'POST', cache: 'no-store',
      headers: {'Content-Type': 'application/json'}, body: body}).then(r => r.json());
  return put().catch(() => {
    startResolver();
    const waits = [1200, 2000, 3500];
    let i = 0;
    const again = () => new Promise(res => setTimeout(res, waits[i++])).then(put)
      .catch(() => i < waits.length ? again() : Promise.reject(new Error('no resolver')));
    return again();
  });
}
function excCard(id){
  if (tab !== 'hot' || authorMode || !id) return;
  const k = catKey;
  const d = (IDX[k] && IDX[k][id]) || ((DATA[k] || []).find(x => x.aweme_id === id));
  const who = (d && d.author) || id;
  dropRow(id);
  render();
  paintCounts();
  const fail = () => toast('移出未保存：' + who + '。仅本页生效，重建后可能恢复。',
                           {id: id, ms: 13000});
  postExclude(id, d, false, k).then(j => {
    if (j && j.ok) toast('已移出分类：' + who,
                         {id: id, catKey: k, undo: true, rebuild: true, ms: 13000});
    else fail();
  }, fail);
}
// 明确的「移出作者」管理入口 → 把 TA 在这栏里的所有卡一起移出（先弹确认，免得点错整批没了）
function askExcludeAuthor(author, authorUid){
  if (tab !== 'hot' || authorMode) return;
  const k = catKey;
  const uid = String(authorUid || '');
  const name = (author || '').trim();
  const hit = (DATA[k] || []).filter(d => uid ? authKey(d) === uid
    : !authKey(d) && (d.author || '').trim() === name);
  if ((!uid && !name) || !hit.length) { toast('缺少作者信息，请逐条移出（X）。', {}); return; }
  const ids = hit.map(d => d.aweme_id);
  ask3('移出「' + name + '」的全部作品？',
       '将移出当前分类中该作者的全部 <b>' + ids.length + '</b> 条作品。' +
       '<b>收藏与喜欢不受影响。</b>可在「设置 → 维护 → 已移出」恢复。',
       '全部移出', () => bulkExclude(ids, name));
}
function bulkExclude(ids, who){
  if (tab !== 'hot' || authorMode) return;
  const k = catKey;
  ids.forEach(id => dropRow(id));
  render();
  paintCounts();
  const fail = () => toast('移出未保存：' + ids.length + ' 条。仅本页生效，重建后可能恢复。',
                           {ids: ids, ms: 13000});
  // 带上作者名，账本里那 20 多条才看得出是谁（设置 → 已移出 列表要显示）
  postExclude(ids, {author: who || ''}, false, k).then(j => {
    if (j && j.ok) toast('已移出「' + who + '」的 ' + j.count + ' 条作品',
                         {ids: ids, catKey: k, undo: true, rebuild: true, ms: 13000});
    else fail();
  }, fail);
}
function undoExclude(){
  const box = document.getElementById('toast');
  const ids = box.dataset.ids ? JSON.parse(box.dataset.ids) : (box.dataset.id ? [box.dataset.id] : []);
  hideToast();
  if (!ids.length) return;
  const back = () => toast('撤销失败，移出记录可能仍保留。请稍后重试。', {});
  postExclude(ids, null, true, box.dataset.catKey).then(j => {
    if (j && j.ok) { fullReload(); return; }        // 撤销要重新取数据：走带淡入的重载
    back();
  }, back);
}
function askRebuild(){
  hideToast();
  launchBridge('tiktokbridge:rebuild');          // 交给 Windows：隐藏窗口跑 douyin_lib.py
  toast('已请求重建本地库。', {ms: 2500});
}
// 打开页面先问一次各分类的账本：构建之后又移出过、还没重建的，先把它们从页面上摘掉（刷新也不回来）
function syncExcluded(){
  const ks = (tab === 'hot') ? [catKey] : CAT_KEYS.slice();
  Promise.all(ks.map(k =>
    bridgeFetch(RESOLVER + '/excluded?tab=' + encodeURIComponent(k) + '&t=' + Date.now(), {cache: 'no-store'})
      .then(r => r.json()).catch(() => null)
  )).then(list => {
    for (const j of list){
      if (!j || !j.ok || !j.ids || !j.ids.length) continue;
      const k = j.tab;
      const before = (DATA[k] || []).length;
      for (const id of j.ids) if (IDX[k] && IDX[k][id]) dropRowIn(k, id);
      if ((DATA[k] || []).length !== before){ render(); paintCounts(); }
    }
  });
}
// 从指定子分类 key 的池子里摘掉一条（不动别的子分类 / 收藏 / 喜欢）
function dropRowIn(k, id){
  if (DATA[k]) DATA[k] = DATA[k].filter(d => d.aweme_id !== id);
  if (IDX[k]) delete IDX[k][id];
  if (BATCHES[k]) for (const b of BATCHES[k]) b.items = b.items.filter(d => d.aweme_id !== id);
}
document.getElementById('tundo').onclick = undoExclude;
document.getElementById('trebuild').onclick = askRebuild;
document.getElementById('tclose').onclick = hideToast;

// 通用确认框（#modal3）：批量移出这类"一点就动一批"的动作先问一句。
// 跟 modal/modal2 共用同一套视觉和快捷键守卫（开着时别的键不响应）。
let ask3cb = null;
function ask3(title, html, okLabel, cb){
  document.getElementById('m3title').textContent = title;
  document.getElementById('m3text').innerHTML = html;
  document.getElementById('m3go').textContent = okLabel || '确定';
  ask3cb = cb;
  document.getElementById('modal3').classList.add('on');
  document.getElementById('m3cancel').focus();
}
function closeAsk3(){ document.getElementById('modal3').classList.remove('on'); ask3cb = null; }
document.getElementById('m3cancel').onclick = closeAsk3;
document.getElementById('m3go').onclick = () => {
  const cb = ask3cb;
  closeAsk3();
  if (cb) cb();
};

// 「设置 → 已移出」：读**当前子分类**的账本列出来，每条给一个「放回」。服务没起时提示一句，不假装成功。
function paintExcluded(){
  const sum = document.getElementById('excsum'), box = document.getElementById('exclist');
  if (!sum || !box) return;
  const k = (tab === 'hot') ? catKey : 'hot';
  bridgeFetch(RESOLVER + '/excluded?tab=' + encodeURIComponent(k) + '&t=' + Date.now(), {cache: 'no-store'})
    .then(r => r.json())
    .then(j => {
      if (!j || !j.ok) throw new Error('bad');
      const items = j.items || [];
      sum.innerHTML = items.length
        ? ('账本里 <b>' + items.length + '</b> 条。重建后从分类数据里彻底剔除；点「放回」= 从账本删掉并重新载入。')
        : '还没有移出过任何一张。';
      box.innerHTML = items.map(e =>
        '<div class="it"><b>' + esc(e.author || '（无作者）') + '</b>' +
        '<span>' + esc((e.desc || '').slice(0, 34)) + '</span>' +
        '<span class="t">' + esc(e.at || '') + '</span>' +
        '<button class="ghost" data-id="' + esc(e.id) + '">放回</button></div>').join('');
      box.querySelectorAll('button[data-id]').forEach(b => b.onclick = () => {
        const back = () => toast('恢复未保存，请稍后重试。', {});
        postExclude([b.dataset.id], null, true, k).then(j2 => {
          if (j2 && j2.ok) { fullReload(); return; }
          back();
        }, back);
      });
    })
    .catch(() => {
      sum.textContent = '账本读不到（解析服务没起来 —— 先随便播一条视频把它拉起来，再打开这里）。';
      box.innerHTML = '';
    });
}

initRecentControls();
rebuildFollowing();
rebuildRecent();
rebuildClips();
paintCounts();
if (personalAccount) {
  loadPersonal().then(loaded => { if (loaded) flushPersonal(); });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') { saveWatchProgress(true); flushPersonal(); }
  });
  window.addEventListener('beforeunload', event => {
    if (!personalDirty() && (!personalAction || personalAction === 'switch')) return;
    event.preventDefault();
    event.returnValue = '';
  });
}
// 自动刷新：stamp.png 的宽高里藏着"库重建时刻"。更新库跑完之后这个文件会变，
// 页面（不管开在哪个浏览器里）最多 20 秒后自己 reload —— 不用手点刷新，也不用弹新窗口。
// 图片加载不受 file:// 的 CORS 限制，所以这是本地页面唯一能"读文件"的通道。
//
// 两点踩过的坑（2026-10-25）：
// 1) 以前这里是 `reloads < 3` 的计数上限 —— 一天重建几次之后页面就**再也不自动刷新了**，
//    用户那边一直看着旧的那一版（卡片参差、没有新功能），还以为是没修好。
//    现在改成"同一个 stamp 值只刷一次"：刷过还是旧页 = 浏览器缓存住了 Bridge.html，
//    那就明说让人 Ctrl+F5，而不是悄悄放弃。
// 2) 自动刷新会把"你正在看第 13 批、滚到一半"冲掉，所以刷之前把位置存进 sessionStorage，
//    回来还原（saveSpot / restoreSpot）。
const STAMP_TRY = 'bridge.stamp.try';     // 这次会话已经为哪个 stamp 值刷过
const SPOT = 'bridge.spot';               // 刷新前的位置 {tab,batch,sy}
let staleShown = false;
function saveSpot(){
  try {
    sessionStorage.setItem(SPOT, JSON.stringify({
      tab: tab, batch: ST[tab].batch, sy: window.scrollY,
      catKey: (tab === 'hot') ? catKey : null
    }));
  } catch(e){}
}
function restoreSpot(){
  let s = null;
  try { s = JSON.parse(sessionStorage.getItem(SPOT) || 'null'); sessionStorage.removeItem(SPOT); }
  catch(e){ return false; }
  if (!s || TABS.indexOf(s.tab) < 0) return false;
  const t = s.tab;
  if (t === 'hot' && s.catKey && CAT_KEYS.indexOf(s.catKey) >= 0) catKey = s.catKey;
  if (t === 'hot') ST.hot = CAT_ST[catKey] || {batch:0, focus:null, q:'', duration:'all', spage:0, sy:0};
  const batches = BATCHES[t === 'hot' ? catKey : t];
  if (!batches || !batches.length) return false;
  tab = t;
  ST[t].batch = Math.min(Math.max(0, s.batch | 0), batches.length - 1);
  const first = batches[ST[t].batch].items[0];
  ST[t].focus = first ? first.aweme_id : null;
  render();
  // 贯通视图：只挂当前批时页面比刷新前矮，先把前后批补上再还原滚动位置
  if (feedActive()){
    const g = document.getElementById('grid');
    feedMount(g, Math.max(0, ST[t].batch - 1), Math.min(batches.length - 1, ST[t].batch + 2));
  }
  if (s.sy) requestAnimationFrame(() => window.scrollTo(0, s.sy | 0));
  return true;
}
// ═════════ 库更新：原地换数据，不整页重载 ═════════
// 老做法是 stamp 一变就 location.reload()：整页重载要重新解析内嵌的十几 MB 数据、
// 重建索引、再补前后批次，中间白闪一下又跳回原位置 —— 看着就是"突然卡一下"。
// 现在构建时额外输出 Bridge-data.js（window.__BRIDGE_DATA）。stamp 变了只加载这个小脚本，
// 把 DATA/IDX/BATCHES 就地换掉，再用已有的 keyed-diff 渲染当前批，滚动按可视区第一张卡补偿。
// 只有页面代码（壳）本身变了才整页重载 —— 那种情况没办法，代码得重新执行。
const SHELL_VER = (typeof __SHELL__ === 'string') ? __SHELL__ : '';   // 老页面没替换这个占位符就是 ''
const DATA_JS_URL = './Bridge-data.js';
let dataBuild = BUILD;          // 当前页面里装的是哪一版数据
let pendingBuild = 0;           // 发现了但还没换上的新版本
const IDLE_MS = 3500;           // 停手多久算「空闲」，可以悄悄换数据
let lastAct = Date.now();
['pointerdown', 'keydown', 'wheel', 'touchstart'].forEach(ev => {
  window.addEventListener(ev, () => { lastAct = Date.now(); }, {passive: true, capture: true});
});
window.addEventListener('scroll', () => { lastAct = Date.now(); }, {passive: true, capture: true});

// 用户正在做事吗？在做事就不动他的画面，只在右下角小胶囊里提示。
function userBusy(){
  if (document.getElementById('organizeDialog')?.open) return true;
  if (playBox.classList.contains('on')) return true;        // 正在看视频
  if (setBox.classList.contains('on')) return true;         // 正在看设置
  if (updRunning) return true;                              // 更新还在跑
  if (document.visibilityState === 'hidden') return false;  // 页面在后台：静默换
  return Date.now() - lastAct < IDLE_MS;
}

let freshPill = null;
function showPill(v){
  if (!freshPill){
    freshPill = document.createElement('button');
    freshPill.type = 'button';
    freshPill.className = 'fresh-pill';
    freshPill.addEventListener('click', () => { hidePill(); applyPendingRefresh(); });
    (playBox.classList.contains('on') ? playerViewport : document.body).append(freshPill);
  }
  if (freshPill.dataset.build !== String(v)){
    freshPill.dataset.build = String(v);
    freshPill.innerHTML = '<i class="dot"></i>库已更新 · 点这里载入';
  }
  freshPill.classList.add('on');
}
function hidePill(){ if (freshPill) freshPill.classList.remove('on'); }

let applyTimer = 0;
function requestRefresh(v){
  if (!(v > dataBuild)) return;
  pendingBuild = Math.max(pendingBuild || 0, v);
  if (!userBusy()){ hidePill(); applyPendingRefresh(); return; }
  showPill(pendingBuild);
  clearTimeout(applyTimer);
  applyTimer = setTimeout(waitForIdle, 1200);
}
function waitForIdle(){
  if (!pendingBuild) return;
  if (userBusy()){ applyTimer = setTimeout(waitForIdle, 1500); return; }
  hidePill(); applyPendingRefresh();
}

let dataLoading = false;
function applyPendingRefresh(){
  const v = pendingBuild;
  if (!(v > dataBuild) || dataLoading) return;
  dataLoading = true;
  const s = document.createElement('script');
  s.src = DATA_JS_URL + '?v=' + v + '&t=' + Date.now();
  s.onload = () => {
    dataLoading = false;
    const p = window.__BRIDGE_DATA;
    try { s.remove(); } catch(e){}
    if (!p || !(p.build > dataBuild)) { fullReload(); return; }        // 没读到新的：多半被缓存住了
    if (SHELL_VER && p.shell && p.shell !== SHELL_VER) { fullReload(); return; }  // 页面代码也变了
    try { applyPayload(p); } catch(e){ console.error(e); fullReload(); }
  };
  s.onerror = () => { dataLoading = false; fullReload(); };            // 旧库没有这个文件
  document.head.appendChild(s);
}

async function fullReload(){
  if (personalAccount && (personalAction || !await flushPersonal())) {
    showPill(pendingBuild);
    return;
  }
  const v = pendingBuild;
  try {
    if (v && +(sessionStorage.getItem(STAMP_TRY) || 0) === v){ staleNotice(); return; }
    if (v) sessionStorage.setItem(STAMP_TRY, String(v));
  } catch(e){}
  saveSpot();
  document.documentElement.classList.add('booting');   // 回来时等位置还原完再淡入，别先看到顶部
  location.reload();
}

// 换数据前后，用「视口里第一张卡」当锚点，滚多少补多少。
// 注意要跑 querySelectorAll：默认贯通视图把卡包在 .bsec 段里，不是 #grid 的直接子节点。
function captureAnchor(){
  const g = document.getElementById('grid');
  if (!g) return null;
  for (const c of g.querySelectorAll('.card')){
    const r = c.getBoundingClientRect();
    if (r.bottom > 8) return {id: c.dataset.id, top: r.top};
  }
  return null;
}
function restoreAnchor(a){
  if (!a) return false;
  const g = document.getElementById('grid');
  const node = g?.querySelector('.card[data-id="' + CSS.escape(a.id) + '"]');
  if (!node) return false;
  const delta = node.getBoundingClientRect().top - a.top;
  if (Math.abs(delta) > 1) window.scrollBy({top: delta, behavior:'instant'});
  return true;
}

// 两条数据除了「同一个对象的引用」以外完全一样吗？（字段都是字符串/数字/null，
// 分类里的 hit 是字符串数组）
function sameRow(a, b){
  if (a === b) return true;
  const ak = Object.keys(a);
  if (ak.length !== Object.keys(b).length) return false;
  for (const k of ak){
    const x = a[k], y = b[k];
    if (x === y) continue;
    if (Array.isArray(x) && Array.isArray(y) && x.length === y.length){
      let same = true;
      for (let i = 0; i < x.length; i++) if (x[i] !== y[i]){ same = false; break; }
      if (same) continue;
    }
    return false;
  }
  return true;
}

// 把新载荷装进当前页面：数据、索引、批次、分类全部就地替换。
function applyPayload(p){
  const anchor = captureAnchor();
  const searchView = searching() ? viewKey() : null;
  const searchBatchIds = searchView ? pool().map(d => d.aweme_id) : [];
  const before = {fav: (DATA.fav || []).length, like: (DATA.like || []).length};
  // 没变的条目沿用旧对象：段内 keyed-diff 是拿对象身份判断「这张卡能不能留着」的，
  // 全都换成新对象等于整批重建，封面会重新解码，看着又要抖一下。
  const prevById = {};
  for (const k of Object.keys(DATA)) prevById[k] = new Map((DATA[k] || []).map(d => [d.aweme_id, d]));
  const nextData = p.data || {};
  for (const k of Object.keys(nextData)){
    const prev = prevById[k];
    if (!prev || !prev.size) continue;
    nextData[k] = (nextData[k] || []).map(d => {
      const old = prev.get(d.aweme_id);
      return (old && sameRow(old, d)) ? old : d;
    });
  }
  // 1) 分类元数据（内置分类的 builtin 标记也靠它）
  for (const k of Object.keys(CAT_META)) delete CAT_META[k];
  Object.assign(CAT_META, p.cats || {});
  CAT_KEYS.length = 0;
  for (const k of Object.keys(p.cats || {})) CAT_KEYS.push(k);
  if (CAT_KEYS.indexOf(catKey) < 0) catKey = CAT_KEYS[0] || 'hot';
  // 2) 数据本体
  for (const k of Object.keys(DATA)) delete DATA[k];
  Object.assign(DATA, p.data || {});
  DATA.follow = DATA.follow || [];
  // 3) 索引与批次：跟首屏那段同一套规则
  for (const t of Object.keys(IDX)) delete IDX[t];
  for (const t of Object.keys(BATCHES)) delete BATCHES[t];
  for (const t of Object.keys(ROAMB)) delete ROAMB[t];
  for (const t of Object.keys(ANYIDX)) delete ANYIDX[t];
  for (const t of TABS.concat(CAT_KEYS)){
    IDX[t] = {};
    for (const d of (DATA[t] || [])) IDX[t][d.aweme_id] = d;
    const meta = (p.batches && p.batches[t]) || [];
    BATCHES[t] = meta.map(b => ({
      name: b.name, q: b.q, part: b.part, parts: b.parts, count: b.count,
      items: b.ids.map(i => IDX[t][i]).filter(Boolean)
    }));
  }
  for (const t of ['like', 'fav']){
    for (const d of (DATA[t] || [])) if (!ANYIDX[d.aweme_id]) ANYIDX[d.aweme_id] = d;
  }
  // 4) 重新套用这个会话里「移出」过的 —— 不然它们会随新数据复活
  if (EXC.size){
    for (const k of Object.keys(DATA)){
      const rows = DATA[k];
      if (!rows || !rows.length) continue;
      let hit = false;
      const kept = rows.filter(d => { if (EXC.has(d.aweme_id)){ hit = true; return false; } return true; });
      if (!hit) continue;
      DATA[k] = kept;
      for (const id of EXC) if (IDX[k]) delete IDX[k][id];
      if (BATCHES[k]) for (const b of BATCHES[k]) b.items = b.items.filter(d => !EXC.has(d.aweme_id));
    }
  }
  // 5) 分类状态表
  for (const k of Object.keys(CAT_ST)) if (CAT_KEYS.indexOf(k) < 0) delete CAT_ST[k];
  for (const k of CAT_KEYS){
    if (!CAT_ST[k]) CAT_ST[k] = {batch: 0, focus: null, q: '', duration: 'all', spage: 0, sy: 0, sort: null};
  }
  if (CAT_ST[catKey]) ST.hot = CAT_ST[catKey];
  // 6) 贯通视图：段是按「批次下标」索引的。新库要是在最前面插了批次，下标会整体后移，
  //    所以先按段里第一张卡认人，再把它挂回这张卡所在的新下标 —— 否则眼前这一屏会被换成
  //    别的批次。段（和段内卡片）不重建，后面的 feedMount 只做段内 keyed-diff。
  if (feedSecs && feedSecs.size && BATCHES[viewKey()]){
    const list = BATCHES[viewKey()];
    const indexOfId = new Map();
    for (let i = 0; i < list.length; i++) for (const it of list[i].items) indexOfId.set(it.aweme_id, i);
    const remapped = new Map();
    let movedBatch = null;
    const oldBatch = ST[tab].batch | 0;
    for (const [k, sec] of [...feedSecs].sort((a, b) => a[0] - b[0])){
      const c = sec.querySelector('.card');
      const nk = c ? indexOfId.get(c.dataset.id) : undefined;
      if (nk === undefined || remapped.has(nk)){ sec.remove(); continue; }   // 这一批没了：段也摘掉
      remapped.set(nk, sec);
      sec.dataset.b = nk;
      if (k === oldBatch) movedBatch = nk;
    }
    feedSecs = remapped;
    const g = document.getElementById('grid');
    if (g){
      const ordered = [...remapped.keys()].sort((a, b) => a - b).map(k => remapped.get(k));
      const current = Array.from(g.children).filter(el => el.classList.contains('bsec'));
      if (ordered.some((sec, i) => current[i] !== sec)) for (const sec of ordered) g.append(sec);
    }
    if (movedBatch !== null) ST[tab].batch = movedBatch;
  }
  // 7) 每个标签的批次/焦点收进新范围（新库可能少了几批）
  for (const t of Object.keys(ST)){
    const key = (t === 'hot') ? catKey : t;
    const list = BATCHES[key] || [];
    const st = ST[t];
    st.batch = Math.min(Math.max(0, st.batch | 0), Math.max(0, list.length - 1));
    if (st.focus && !(IDX[key] && IDX[key][st.focus])) st.focus = null;
    if (!st.focus){
      const b = list[st.batch];
      const first = b && b.items[0];
      st.focus = first ? first.aweme_id : null;
    }
  }
  // 7) 缓存失效 + 重画（reconcileCards 会保住没变的卡和已解码的封面）
  dataBuild = p.build | 0;
  searchHitsCache = null;
  renderNavKey = ''; renderCategoryKey = '';
  feedItems = new WeakMap();   // 已挂的段重新比对一遍
  if (feedKey && !BATCHES[feedKey]){ feedKey = null; feedSecs = new Map(); }
  catMetaVer++;
  rebuildFollowing();
  rebuildRecent();
  rebuildClips();   // 用户自建数据按 id 重定位到新 IDX/ANYIDX，失效 vid 留灰卡（BR-0042）
  if (searchView && searchView === viewKey() && searching()){
    const priorBatch = new Set(searchBatchIds);
    const batch = (BATCHES[searchView] || []).findIndex(b => b.items.some(d => priorBatch.has(d.aweme_id)));
    if (batch >= 0) ST[tab].batch = batch;
    if (anchor){
      const index = hitAll(ST[tab].q).findIndex(d => d.aweme_id === anchor.id);
      if (index >= 0) ST[tab].spage = Math.floor(index / SEARCH_CAP);
    }
  }
  paintCounts();
  render();
  if (searching()) invalidateFilterPlayback();
  document.dispatchEvent(new Event('bridge:library-updated'));
  requestAnimationFrame(() => restoreAnchor(anchor));   // 等布局落定再补偿，避免先跳一下
  if (pendingBuild && !(pendingBuild > dataBuild)) pendingBuild = 0;
  hidePill();
  hideUpd(0);
  const added = ((DATA.fav || []).length - before.fav) + ((DATA.like || []).length - before.like);
  if (added > 0) toast('已载入 ' + added + ' 条新内容', {ms: 4000});
  else if (added < 0) toast('库已更新 · 少了 ' + (-added) + ' 条', {ms: 4000});
  else toast('库已更新', {ms: 3000});
  try { sessionStorage.removeItem(STAMP_TRY); } catch(e){}
}

function staleNotice(){
  if (staleShown) return;
  staleShown = true;
  toast('仍在显示旧版本，请按 Ctrl+F5 刷新。', {ms: 30000});
}
function checkFresh(){
  if (pendingBuild){ waitForIdle(); return; }       // 已经知道有新版，先处理它
  const img = new Image();
  img.onload = () => {
    const v = (img.naturalWidth - 100) + (img.naturalHeight - 100) * 400;
    if (!(v > dataBuild)) {                          // 已经是新的：把"刷过"的记号清掉
      try { sessionStorage.removeItem(STAMP_TRY); } catch(e){}
      return;
    }
    requestRefresh(v);                               // 忙就只提示，闲下来再换
  };
  img.src = './stamp.png?t=' + Date.now();
}
setInterval(checkFresh, 20000);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') checkFresh();
});

if (!restoreSpot()) { focusFirst(); render(); }   // 刚被"重建后自动刷新"顶掉的话，回到原来的批次/位置
// 换数据失败、只能整页重载时，页面会先戴一顶 booting 帽子（半透明），
// 等位置还原完再淡入 —— 不然会先看到顶部，再"啪"地跳到原来的批次。
requestAnimationFrame(() => document.documentElement.classList.remove('booting'));
syncExcluded();       // 问一次「移出」账本（服务在就顺手把构建后新移出的摘掉）
