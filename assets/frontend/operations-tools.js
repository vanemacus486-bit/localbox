// Account-scoped structured progress. The PNG channel remains the offline fallback.
(function bridgeOperations(){
  'use strict';
  const config = window.BRIDGE_ACCOUNT;
  if (!config || !config.managed || window.__bridgeReadOnlySmoke) return;
  let timer = null, stopped = false, busy = false, failures = 0, structuredAt = 0;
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
  function paint(result){
    if (!result || result.ok === false || !result.progress || !Object.keys(result.progress).length) return;
    const state = Object.assign({}, result.task || {}, result.progress || result);
    state.account = state.account || result.account;
    if (state.account && state.account !== config.id) return;
    if (!state.state && !state.stage && !state.message) return;
    const active = ['running','pending','starting','cancelling'].includes(state.state);
    const label = document.querySelector('#updbar .lbl') ||
      (typeof updLbl !== 'undefined' ? updLbl : null);
    const elapsed = typeof updT !== 'undefined' ? updT : null;
    structuredAt = Date.now();
    if (!active && !['failed','error'].includes(state.state)) return;
    if (active && typeof showUpd === 'function') showUpd();
    if (label) {
      label.classList.toggle('bad', ['failed','error'].includes(state.state));
      const count = Number(state.count == null ? state.processed : state.count);
      label.textContent = String(state.message || state.stage_label || state.error || '正在同步').slice(0, 240)
        + (Number.isFinite(count) && count > 0 ? ' · 已处理 ' + count : '');
      label.title = String(state.error || state.message || '').slice(0, 480);
    }
    const seconds = Number(state.elapsed_seconds == null ? state.elapsed : state.elapsed_seconds);
    if (elapsed && Number.isFinite(seconds) && seconds >= 0) {
      elapsed.textContent = Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2,'0');
    }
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
      if (!stopped) timer = setTimeout(poll, document.hidden ? 30000 : Math.min(60000, 6000 * Math.pow(2,failures)));
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !busy && !stopped) { clearTimeout(timer); poll(); }
  });
  window.addEventListener('pagehide', () => { stopped = true; clearTimeout(timer); });
  timer = setTimeout(poll, 1800);
})();
