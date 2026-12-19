/* Inline after bridge.js. Extend the rule editor; saving stays in its existing flow. */
(function libraryClassify(){
  'use strict';
  if (document.getElementById('library-classify')) return;
  const tags = crEl('crtags');
  const accountId = () => String(window.BRIDGE_ACCOUNT?.id || 'legacy');
  const account = accountId();
  const panel = document.createElement('div');
  panel.id = 'library-classify';
  panel.innerHTML = `<div class="lc-actions">
    <button class="ghost" type="button" data-lc="suggest">从库中找建议</button>
    <button class="ghost" type="button" data-lc="preview">预览命中</button>
  </div>
  <div class="lc-status" role="status"></div>
  <div class="lc-terms"></div>
  <ul class="lc-samples" hidden></ul>`;
  tags.closest('label').before(panel);
  const style = document.createElement('style');
  style.textContent = `
    #library-classify .lc-actions, #library-classify .lc-terms {display:flex;align-items:center;gap:6px;flex-wrap:wrap}
    #library-classify .lc-status:not(:empty) {color:var(--dim);font-size:12px;margin-block:6px}
    #library-classify .lc-samples {margin:6px 0 2px;padding-inline-start:20px;font-size:12px;overflow-wrap:anywhere}
    #library-classify .lc-samples li + li {margin-top:3px}
  `;
  document.head.append(style);
  const status = panel.querySelector('.lc-status');
  const terms = panel.querySelector('.lc-terms');
  const samples = panel.querySelector('.lc-samples');
  const actions = Array.from(panel.querySelectorAll('[data-lc]'));
  let request = null;
  const visible = () => catRuleBox.classList.contains('on');

  function setAvailability(){
    const disabled = crSaving || (!crCreating && !crCat);
    for (const button of actions) button.disabled = disabled;
  }

  function clear(message = ''){
    if (request) request.abort();
    request = null;
    panel.removeAttribute('aria-busy');
    status.textContent = message;
    terms.replaceChildren();
    samples.replaceChildren();
    samples.hidden = true;
    setAvailability();
  }

  function fillTerm(term){
    if (crSaving || accountId() !== account) return;
    const existing = crList(tags.value);
    if (!existing.some(word => word.toLowerCase() === term.toLowerCase())) {
      tags.value = crWords([...existing, term]);
    }
    if (crCreating && !crEl('crlabel').value.trim()) crEl('crlabel').value = term.slice(0, 24);
    status.textContent = '已填入标签词「' + term + '」。可预览命中后保存。';
    tags.focus({preventScroll:true});
    tags.setSelectionRange(tags.value.length, tags.value.length);
  }

  function showSuggestions(rows){
    status.textContent = rows.length ? '点击建议填入标签词 · 数字为出现条数' : '当前库里没有可补充的标签或标题词。';
    for (const {term, count, source} of rows) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'ghost';
      button.textContent = (source === 'tag' ? '#' : '') + term + ' · ' + count;
      button.title = '填入标签词：' + term;
      button.addEventListener('click', () => {
        fillTerm(term);
        button.disabled = true;
      });
      terms.append(button);
    }
  }

  function showPreview(result){
    status.textContent = '预计命中 ' + result.count + ' 条';
    for (const row of result.samples) {
      const li = document.createElement('li');
      li.textContent = (row.title || row.id) + (row.author ? ' · ' + row.author : '');
      samples.append(li);
    }
    samples.hidden = !result.samples.length;
  }

  async function run(suggestions){
    if (!visible() || crSaving || (!crCreating && !crCat)) return;
    clear();
    if (accountId() !== account) {
      status.textContent = '页面账号已变化，请重新打开本页。';
      return;
    }
    const draft = crPayload();
    const signature = JSON.stringify(draft);
    const build = dataBuild;
    const controller = new AbortController();
    const current = () => request === controller && visible() && !crSaving &&
      build === dataBuild && accountId() === account && signature === JSON.stringify(crPayload());
    request = controller;
    panel.setAttribute('aria-busy', 'true');
    status.textContent = suggestions ? '正在读取本页库…' : '正在计算命中…';
    const timer = setTimeout(() => {
      if (current()) clear('本地服务超时，请重试。');
    }, 12000);
    try {
      if (window.bridgeServicesReady) await window.bridgeServicesReady();
      if (!current()) return;
      if (!await ensureCats()) throw new Error('本地服务未连接');
      if (!current()) return;
      const response = await bridgeFetch(RESOLVER + '/cats/preview', {
        method:'POST', cache:'no-store', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({...draft, account, suggestions}), signal:controller.signal
      });
      const result = await response.json();
      if (!current()) return;
      if (!response.ok || !result.ok) throw new Error(result.err || '本地服务未返回结果');
      if (result.account !== account) throw new Error('此服务与页面的账号不一致');
      if (suggestions) showSuggestions(result.suggestions);
      else showPreview(result);
    } catch (error) {
      if (current()) clear(error.message || '计算失败，请重试。');
    } finally {
      clearTimeout(timer);
      if (request === controller) {
        if (!current()) clear();
        else {
          request = null;
          panel.removeAttribute('aria-busy');
          setAvailability();
        }
      }
    }
  }

  for (const button of actions) {
    button.addEventListener('click', () => run(button.dataset.lc === 'suggest'));
  }
  catRuleBox.addEventListener('input', event => {
    if (event.target.matches('input, textarea')) clear();
  });
  new MutationObserver(() => {
    if (visible() && crCreating) {
      // Match the saved-rule defaults when starting an empty draft.
      for (const [id, value] of Object.entries({crwtag:3, crwkw:0, crwdance:2, crwfit:1,
        crmin:3, crauthor:1, crcap:300})) {
        if (crEl(id).value === '') crEl(id).value = value;
      }
    }
    clear();
  }).observe(catRuleBox, {attributes:true, attributeFilter:['class']});
  new MutationObserver(setAvailability).observe(crEl('crstat'), {childList:true});

  const wasBusy = userBusy;
  userBusy = function(){ return visible() || wasBusy(); };
  const swap = applyPayload;
  applyPayload = function(payload){
    swap(payload);
    if (visible()) clear('库已更新，可以重新预览。');
  };
})();
