/* THROWAWAY: injected exclusively by the isolated appearance preview runner. */
(() => {
  const variants = {
    A: {name:'侧栏工作台', title:'喜欢的内容，值得好好整理。', sub:'导航放到左边，筛选留在手边。把注意力还给内容。', note:'侧栏导航 · 均衡密度'},
    B: {name:'沉浸画廊', title:'给收藏，一点重新发现的空间。', sub:'让画面先说话。在熟悉的收藏里，遇见新的灵感。', note:'大幅封面 · 杂志编排'},
    C: {name:'紧凑资料库', title:'快速找到，下一条想看的。', sub:'标题、作者与时间一眼可读。适合大量内容的快速浏览。', note:'列表视图 · 高效检索'}
  };
  const query = new URL(location.href);
  let key = query.searchParams.get('variant');
  if (!variants[key]) return;
  const heading = document.createElement('section');
  heading.className = 'prototype-heading';
  heading.innerHTML = '<div><p>YOUR PERSONAL LIBRARY / 外观探索</p><h2></h2><p class="prototype-subtitle"></p></div><div class="prototype-state" aria-live="polite"></div>';
  document.querySelector('#wrap').before(heading);
  const bar = document.createElement('aside');
  bar.className = 'prototype-switcher';
  bar.setAttribute('aria-label','外观原型切换');
  bar.innerHTML = '<button type="button" data-prototype-step="-1" aria-label="上一版外观">←</button><strong><small>PROTOTYPE · 仅合成演示</small><span></span></strong><button type="button" data-prototype-step="1" aria-label="下一版外观">→</button><a class="prototype-exit" href="./">原版</a>';
  document.body.append(bar);
  function status() {
    const active = document.querySelector('#tabs .tab.on');
    heading.querySelector('.prototype-state').textContent = variants[key].note + '\n当前：' + (active ? active.textContent.trim() : '收藏');
  }
  function apply(next) {
    key = next;
    document.documentElement.dataset.appearance = key;
    heading.querySelector('h2').textContent = variants[key].title;
    heading.querySelector('.prototype-subtitle').textContent = variants[key].sub;
    bar.querySelector('strong span').textContent = key + ' / ' + variants[key].name;
    status();
    // Recompute virtualization bounds after changing grid geometry.
    window.dispatchEvent(new Event('resize'));
  }
  function cycle(direction) {
    const keys = Object.keys(variants);
    const next = keys[(keys.indexOf(key) + direction + keys.length) % keys.length];
    const url = new URL(location.href);
    url.searchParams.set('variant', next);
    history.replaceState(null, '', url);
    apply(next);
  }
  bar.querySelectorAll('[data-prototype-step]').forEach(button => button.addEventListener('click', () => cycle(Number(button.dataset.prototypeStep))));
  document.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing) return;
    if (event.target.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"])')) return;
    if (document.querySelector('#play.on,#set.on,[role="dialog"].on')) return;
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    event.stopImmediatePropagation();
    cycle(event.key === 'ArrowRight' ? 1 : -1);
  }, true);
  new MutationObserver(status).observe(document.querySelector('#tabs'), {subtree:true,attributes:true,attributeFilter:['class']});
  window.addEventListener('popstate', () => {
    const next = new URL(location.href).searchParams.get('variant');
    if (variants[next]) apply(next); else location.reload();
  });
  apply(key);
})();
