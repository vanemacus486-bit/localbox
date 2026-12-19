// Account-scoped structured progress. The PNG channel remains the offline fallback.
(function bridgeOperations(){
  'use strict';
  const config = window.BRIDGE_ACCOUNT;
  if (!config || !config.managed || window.__bridgeReadOnlySmoke) return;
  let timer = null, stopped = false, busy = false, failures = 0, structuredAt = 0;
  let watched = false, lastTerminal = '';
  const noticeKey = 'bridge.notifications.' + String(config.id || 'legacy');
  let savedNotices = [];
  try { savedNotices = JSON.parse(localStorage.getItem(noticeKey) || '[]'); } catch (_) {}
  const seen = new Set(Array.isArray(savedNotices) ? savedNotices.slice(-200).map(String) : []);
  const legacyProgress = typeof lookProgress === 'function' ? lookProgress : null;
  if (legacyProgress) lookProgress = function(){
    if (Date.now() - structuredAt > 20000) return legacyProgress.apply(this, arguments);
  };
  async function request(path){
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 4500);
    try {
      const response = await fetch('http://127.0.0.1:' + (config.managerPort || 9022) + path, {
        headers:{'X-Bridge-Token':config.managerToken}, signal:controller.signal, cache:'no-store'
      });
      if (!response.ok) throw new Error('service');
      return await response.json();
    } finally { clearTimeout(timeout); }
  }
  function resetUpdateUi(){
    if (typeof updRunning !== 'undefined') updRunning = false;
    if (typeof updStage !== 'undefined') updStage = 0;
    if (typeof setBusy === 'function') setBusy(false);
    if (typeof hideUpd === 'function') hideUpd(0);
  }
  function paint(result){
    if (!result || result.ok === false) return;
    const task = result.task || {}, progress = result.progress || {};
    if ([result.account, task.account, progress.account].some(id => id && id !== config.id)) return;
    if (!task.kind){
      // 服务重启后可能只返回 idle。仅收掉由本轮账号任务开启的进度，保留独立构建的 PNG 通道。
      if (watched && task.state === 'idle'){
        watched = false;
        resetUpdateUi();
        checkFresh();
      }
      return;
    }
    // 文件中的阶段可晚于任务状态到达，任务管理器才知道进程是否已经退出。
    const state = Object.assign({}, task, progress, {state:task.state || progress.state});
    if (!state.state && !state.stage && !state.message) return;
    structuredAt = Date.now();
    // 忽略账号服务响应之前发起、之后才返回的旧 PNG 读取。
    if (typeof progressProbe !== 'undefined') progressProbe++;
    const active = ['running','pending','starting','cancelling'].includes(state.state);
    const failed = ['failed','error'].includes(state.state);
    const complete = state.state === 'complete';
    const syncLike = task.kind === 'sync' || task.kind === 'rebuild';
    const idKey = String(task.id || '') + '|' + task.kind;
    if (active) {
      lastTerminal = '';
      if (!syncLike) {
        const visible = typeof updBox !== 'undefined' && updBox.classList.contains('on');
        if (watched || visible || (typeof updRunning !== 'undefined' && updRunning)) resetUpdateUi();
        watched = false;
        return;
      }
      watched = true;
      if (typeof updRunning !== 'undefined' && !updRunning) {
        if (typeof started !== 'undefined') started = Date.now() - Math.max(0, Number(state.elapsed_seconds) || 0) * 1000;
        updRunning = true;
      }
      if (typeof updStage !== 'undefined') updStage = 0;
      if (typeof setBusy === 'function') setBusy(true);
      if (typeof showUpd === 'function') showUpd();
      const label = document.querySelector('#updbar .lbl') ||
        (typeof updLbl !== 'undefined' ? updLbl : null);
      const elapsed = typeof updT !== 'undefined' ? updT : null;
      if (label) {
        label.classList.toggle('bad', failed);
        const count = Number(state.count == null ? state.processed : state.count);
        const fallback = task.kind === 'rebuild' ? '正在生成本地库…' : '正在同步';
        label.textContent = String(state.message || state.stage_label || state.error || fallback).slice(0, 240)
          + (Number.isFinite(count) && count > 0 ? ' · 已处理 ' + count : '');
        label.title = String(state.error || state.message || '').slice(0, 480);
      }
      const seconds = Number(state.elapsed_seconds == null ? state.elapsed : state.elapsed_seconds);
      if (elapsed && Number.isFinite(seconds) && seconds >= 0) {
        elapsed.textContent = Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2,'0');
      }
      return;
    }
    const terminalKey = idKey + '|' + String(state.state || 'idle');
    if (terminalKey === lastTerminal && !watched && !updRunning) return;
    lastTerminal = terminalKey;
    const shouldFinish = watched || (typeof updRunning !== 'undefined' && updRunning);
    watched = false;
    if (syncLike && shouldFinish && (complete || failed)) {
      if (typeof updStage !== 'undefined') updStage = failed ? 5 : 0;
      if (failed && typeof updRunning !== 'undefined' && !updRunning) {
        if (typeof started !== 'undefined') started = Date.now();
        updRunning = true;
      }
      if (failed && typeof showUpd === 'function') showUpd();
      if (typeof finishUpdate === 'function') finishUpdate();
      else resetUpdateUi();
      return;
    }
    resetUpdateUi();
  }
  function notify(value){
    const items = Array.isArray(value) ? value : (value && (value.notifications || value.items)) || [];
    for (const item of items) {
      const id = String(item.id || '');
      if (!id || seen.has(id)) continue;
      seen.add(id);
      if (seen.size > 200) seen.delete(seen.values().next().value);
      try { localStorage.setItem(noticeKey, JSON.stringify([...seen])); } catch (_) {}
      const text = String(item.message || '本地库有新内容').slice(0,240);
      if (window.chrome && window.chrome.webview) {
        window.chrome.webview.postMessage({bridgeNotification:text});
      } else {
        const target = document.getElementById('account-status');
        if (target) target.textContent = text;
      }
    }
  }
  async function poll(){
    if (stopped || busy) return;
    busy = true;
    try {
      const result = await request('/progress?account=' + encodeURIComponent(config.id || 'legacy'));
      paint(result);
      try { notify(await request('/maintenance/notifications?account=' + encodeURIComponent(config.id || 'legacy'))); }
      catch (_) { /* Older manager can still provide structured progress. */ }
      failures = 0;
    } catch (_) { failures = Math.min(4, failures + 1); }
    finally {
      busy = false;
      const interval = watched && !failures ? 1200 : Math.min(60000, 6000 * Math.pow(2, failures));
      if (!stopped) timer = setTimeout(poll, document.hidden ? 30000 : interval);
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !busy && !stopped) { clearTimeout(timer); poll(); }
  });
  window.addEventListener('pagehide', () => { stopped = true; clearTimeout(timer); });
  timer = setTimeout(poll, 1800);
})();
