(() => {
  'use strict';
  const player = document.getElementById('play');
  if (!player || !window.playerMarks || document.getElementById('playerKeys')) return;
  const host = [...document.querySelectorAll('#set h3')].find(h => h.textContent.trim() === '播放快捷键')?.parentElement;
  if (!host) return;
  const actions = [
    ['a', '循环起点', () => playerMarks.markA(), '已设 A 点'],
    ['b', '循环终点', () => playerMarks.markB(), 'AB 循环中'],
    ['c', '清除循环', () => playerMarks.clear(), '已清除循环'],
    ['d', '添加书签', () => playerMarks.add(), '已加书签'],
    ['p', '画中画', () => window.playerFrame?.pip()],
    ['s', '截取画面', () => window.playerFrame?.snapshot()],
    ['h', '后退 5 秒', () => jumpTime(-5)],
    ['g', '前进 5 秒', () => jumpTime(5)],
    ['z', '降低倍速', () => adjust(-1)],
    ['x', '提高倍速', () => adjust(1)]
  ];
  const allowed = [...'abcdefghinpqstuvwxyz'];
  const defaults = actions.map(a => a[0]);
  const key = 'bridge.playerKeys.v1';
  let keys = defaults.slice();
  try {
    const stored = JSON.parse(localStorage.getItem(key));
    if (Array.isArray(stored) && stored.length === defaults.length && new Set(stored).size === stored.length && stored.every(k => allowed.includes(k))) keys = stored;
  } catch (_) {}
  const style = document.createElement('style');
  style.textContent = `#playerKeys summary {cursor:pointer;padding:8px 0;color:var(--dim)}
    #playerKeys .bindings {display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:8px 18px}
    #playerKeys label {display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:13px}
    #playerKeys select {color:inherit;background:transparent;border:1px solid var(--line);border-radius:7px;padding:4px 7px}
    #playerKeys option {color:CanvasText;background:Canvas}
    #playerKeys button {margin:10px 0 0}
    #playerKeyHint {position:absolute;z-index:15;left:50%;top:12%;transform:translateX(-50%);color:white;background:rgb(15 16 20 / .78);font:500 14px system-ui;padding:8px 16px;border-radius:24px;pointer-events:none;font-variant-numeric:tabular-nums}
    #playerKeyHint:empty {display:none}`;
  document.head.append(style);
  const details = document.createElement('details');
  details.id = 'playerKeys';
  details.innerHTML = '<summary>自定义播放快捷键</summary><div class="bindings"></div><button type="button" class="ghost">恢复默认键位</button><p role="status"></p>';
  host.insertAdjacentHTML('beforeend', '<p>图集内按 <kbd>A</kbd> 看上一张，按 <kbd>D</kbd> 看下一张。</p>' +
    '<p>按住画面临时 2×，松开恢复。拖动进度条预览，松手定位。书签备注和片段循环在「更多」里。</p>');
  host.append(details);
  const fields = actions.map(([, name], i) => {
    const label = document.createElement('label');
    label.textContent = name;
    const select = document.createElement('select');
    for (const letter of allowed) select.add(new Option(letter.toUpperCase(), letter));
    select.value = keys[i];
    select.onchange = () => {
      const next = keys.slice(), other = keys.indexOf(select.value);
      if (other >= 0) next[other] = keys[i];
      next[i] = select.value;
      save(next, other >= 0 ? '已与「' + actions[other][1] + '」交换键位' : '已保存到本机');
    };
    label.append(select);
    details.querySelector('.bindings').append(label);
    return select;
  });
  function save(next, status){
    try { localStorage.setItem(key, JSON.stringify(next)); keys = next; }
    catch (_) { status = '无法保存键位，请检查浏览器存储权限'; }
    fields.forEach((el, i) => el.value = keys[i]);
    details.querySelector('p').textContent = status;
  }
  details.querySelector('button').onclick = () => save(defaults.slice(), '已恢复默认键位');
  const hint = document.createElement('output');
  hint.id = 'playerKeyHint';
  player.append(hint);
  let timer;
  function tell(text){
    clearTimeout(timer);
    hint.textContent = text;
    if (text) timer = setTimeout(() => hint.textContent = '', 1050);
  }
  for (const name of ['bridge:playchange','bridge:playclose']) document.addEventListener(name, () => tell(''));
  function jumpTime(delta){
    const v = curVideo();
    v.currentTime = Math.max(0, Math.min(v.duration, v.currentTime + delta));
    tell(Math.floor(v.currentTime / 60) + ':' + String(Math.floor(v.currentTime % 60)).padStart(2, '0'));
  }
  function adjust(delta){
    setPlaybackRate(PLAYBACK_RATES[Math.max(0, Math.min(PLAYBACK_RATES.length - 1, PLAYBACK_RATES.indexOf(playbackRate) + delta))]);
    tell(playbackRate + '×');
  }
  document.addEventListener('keydown', e => {
    if (!player.classList.contains('on') || e.defaultPrevented || e.isComposing || e.keyCode === 229 || e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
    if (document.querySelector('dialog[open]') || !(e.target instanceof Element) || e.target.isContentEditable || e.target.closest('input,textarea,select,[role="textbox"],#plcomments,#commentsToggle,.clip-pick')) return;
    const i = keys.indexOf(e.key.toLowerCase());
    if (i < 0 || player.dataset.media !== 'video') return;
    const video = curVideo();
    if (!video || !Number.isFinite(video.duration) || video.dataset.aid !== String(playId)) return;
    e.preventDefault();
    if (e.repeat && i !== 6 && i !== 7) return;
    const [, , action, feedback] = actions[i];
    const result = action();
    if (feedback && result) tell(feedback);
    if (i === 1 && !result) tell('先设 A 点，再选更晚的 B 点');
  });
})();
