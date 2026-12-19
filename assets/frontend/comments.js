/* On-demand, read-only comments. Install dynamically for retained legacy shells. */
(function initComments(){
  'use strict';
  const body = document.querySelector('#play .pbody');
  if (!body || document.getElementById('plcomments')) return;
  const quick = document.getElementById('commentsToggle');
  const section = document.createElement('section');
  section.id = 'plcomments'; section.className = quick ? 'player-panel comments' : 'psec comments';
  const toggle = quick || document.createElement('button');
  if (!quick) {
    toggle.type = 'button'; toggle.id = 'commentsToggle'; toggle.textContent = '评论区';
    section.append(toggle);
  } else {
    section.hidden = true;
    section.setAttribute('aria-label', '评论');
    quick.setAttribute('aria-controls', section.id);
  }
  toggle.setAttribute('aria-expanded', 'false');
  if (!quick) toggle.setAttribute('aria-controls', 'commentsPanel');
  const panel = document.createElement('div');
  panel.id = 'commentsPanel'; panel.hidden = true; panel.tabIndex = 0;
  panel.setAttribute('aria-label', '作品评论');
  const status = document.createElement('p');
  status.className = 'comments-status'; status.setAttribute('role', 'status');
  const list = document.createElement('div'); list.className = 'comments-list';
  const more = document.createElement('button'); more.type = 'button'; more.hidden = true;
  panel.append(status, list, more); section.append(panel);
  if (quick) quick.closest('.player-hud').append(section);
  else body.append(section);
  function accountScope(){
    const account = window.BRIDGE_ACCOUNT || {};
    return [account.managed, account.id || '', account.port || 9021, window.BRIDGE_AUTH || ''].join('|');
  }
  let current = '', generation = 0, root = null, sessionScope = accountScope();
  const pending = new Set();
  function reset(id){
    const restoreFocus = panel.contains(document.activeElement);
    generation++; current = id || ''; sessionScope = accountScope();
    pending.forEach(controller => controller.abort()); pending.clear();
    list.replaceChildren(); status.textContent = ''; more.hidden = true;
    root = {cursor:'0', busy:false, loaded:false, seen:new Set()};
    if (restoreFocus && current && playBox.classList.contains('on')) toggle.focus({preventScroll:true});
    if (!panel.hidden && current) load(root, list, status, more, '');
  }
  function line(tag, name, value){
    const element = document.createElement(tag); element.className = name;
    element.textContent = value; return element;
  }
  function row(comment){
    const article = document.createElement('article'); article.className = 'comment';
    article.dataset.commentId = comment.id;
    article.append(line('div', 'comment-author', comment.author || '抖音用户'),
                   line('p', 'comment-text', comment.text || '（非文字评论）'));
    const parts = [];
    if (comment.created_at){
      const date = new Date(comment.created_at * 1000);
      if (!Number.isNaN(date.getTime())) parts.push(date.toLocaleDateString());
    }
    if (comment.location) parts.push(comment.location);
    parts.push('赞 ' + (Number(comment.likes) || 0));
    article.append(line('div', 'comment-meta', parts.join(' · ')));
    if (comment.reply_count > 0){
      const replies = document.createElement('div'); replies.className = 'comment-replies'; replies.hidden = true;
      const button = document.createElement('button'); button.type = 'button';
      button.className = 'comment-reply-toggle'; button.textContent = '查看回复（' + comment.reply_count + '）';
      button.setAttribute('aria-expanded', 'false');
      const note = line('p', 'comments-status', ''); note.setAttribute('role', 'status');
      const items = document.createElement('div'), next = document.createElement('button');
      next.type = 'button'; next.hidden = true;
      const state = {cursor:'0', busy:false, loaded:false, seen:new Set()};
      next.onclick = () => load(state, items, note, next, comment.id);
      button.onclick = () => {
        replies.hidden = !replies.hidden;
        button.setAttribute('aria-expanded', String(!replies.hidden));
        button.textContent = replies.hidden ? '查看回复（' + comment.reply_count + '）' : '收起回复';
        if (!replies.hidden && !state.loaded) load(state, items, note, next, comment.id);
      };
      replies.append(note, items, next); article.append(button, replies);
    }
    return article;
  }
  async function load(state, target, note, next, parent){
    if (state.busy || !current) return;
    if (accountScope() !== sessionScope) {
      reset(''); status.textContent = '账号已变化，请重新打开播放页'; return;
    }
    const id = current, stamp = generation, cursor = state.cursor, scope = sessionScope;
    const controller = new AbortController(); pending.add(controller);
    state.busy = true; next.disabled = true; note.textContent = '正在加载评论…';
    target.setAttribute('aria-busy', 'true');
    let timedOut = false;
    const timer = setTimeout(() => {timedOut = true; controller.abort();}, 45000);
    const isCurrent = () => {
      if (stamp !== generation || id !== current || String(playId || '') !== id) return false;
      if (accountScope() !== scope) {
        reset(''); status.textContent = '账号已变化，请重新打开播放页'; return false;
      }
      return true;
    };
    try {
      const query = new URLSearchParams({aweme_id:id, cursor, count:'20'});
      if (parent) query.set('comment_id', parent);
      const response = await bridgeFetch(RESOLVER + (parent ? '/comments/replies?' : '/comments?') + query,
        {signal:controller.signal, cache:'no-store'});
      if (!isCurrent()) return;
      const data = await response.json();
      if (!isCurrent()) return;
      if (!response.ok || !data.ok){
        const failure = new Error('request'); failure.kind = data.err; throw failure;
      }
      if (!Array.isArray(data.comments) || typeof data.has_more !== 'boolean' ||
          !/^\d{1,19}$/.test(String(data.cursor)) ||
          (data.has_more && BigInt(data.cursor) <= BigInt(cursor))) throw new Error('pagination');
      // Validate the whole page before changing the DOM or committing the cursor.
      if (data.comments.some(c => !c || !/^\d{1,24}$/.test(String(c.id)) ||
          typeof c.text !== 'string' || typeof c.author !== 'string')) throw new Error('response');
      data.comments.forEach(comment => {
        if (!state.seen.has(comment.id)){
          state.seen.add(comment.id); target.append(row(comment));
        }
      });
      state.cursor = String(data.cursor); state.loaded = true;
      note.textContent = !state.seen.size ? (data.has_more ? '本页暂无评论，可继续加载' : '暂无评论') :
        (data.has_more ? '' : '已显示全部可见评论');
      next.hidden = !data.has_more; next.textContent = parent ? '更多回复' : '加载更多评论';
    } catch (error){
      if (!isCurrent()) return;
      if (error.name === 'AbortError' && !timedOut) return;
      note.textContent = error.kind === 'cookie' ? '评论访问受限或登录失效，请检查账号后重试' :
        timedOut ? '评论加载超时，请重试' : '评论加载失败，请重试';
      next.hidden = false; next.textContent = parent ? '重试回复' : '重试评论';
    } finally {
      clearTimeout(timer); pending.delete(controller);
      if (isCurrent()) {state.busy = false; next.disabled = false; target.setAttribute('aria-busy', 'false');}
    }
  }
  more.onclick = () => load(root, list, status, more, '');
  toggle.onclick = () => {
    const closing = !panel.hidden;
    if (!closing && quick) setPlayerMore(false);
    if (closing && panel.contains(document.activeElement)) toggle.focus({preventScroll:true});
    panel.hidden = closing;
    if (quick) section.hidden = closing;
    toggle.setAttribute('aria-expanded', String(!closing));
    if (closing) reset(current);
    else if (current && !root.loaded) load(root, list, status, more, '');
  };
  document.addEventListener('bridge:playchange', event => reset(event.detail.id));
  document.addEventListener('bridge:playclose', () => reset(''));
})();
