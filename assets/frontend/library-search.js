/* Library search parsing, matching, and the disclosure attached to the existing filter menu. */
const LibrarySearch = (() => {
  const defaults = Object.freeze({exclude:'', author:'', year:'', watched:'', order:''});
  const settings = state => state.advancedSearch || defaults;
  const active = f => !!(f.exclude.trim() || f.author || f.year || f.watched || (f.order && f.order !== 'relevance'));
  const words = value => value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const unique = list => [...new Set(list)];
  let lastQuery = null;
  function parse(query){
    const key = words(query || '').join(' ');
    if (lastQuery?.key === key) return lastQuery;
    const terms = key ? key.split(' ') : [];
    const negative = term => term.startsWith('-') && term.length > 1;
    const include = unique(terms.filter(term => !negative(term)));
    const exclude = unique(terms.filter(negative).map(term => term.slice(1)));
    const pattern = include.slice().sort((a,b) => b.length - a.length)
      .map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
    return lastQuery = {key, include, exclude, marks: pattern ? new RegExp(pattern, 'g') : null};
  }
  function highlight(source, query, escape){
    const src = source || '';
    const {marks} = parse(query);
    if (!marks || !src) return escape(src);
    const folded = src.toLowerCase();
    // Lowercasing can expand a character (e.g. İ). Keep slices on original character boundaries.
    let offsets;
    if (folded.length !== src.length){
      offsets = [];
      let i = 0;
      for (const char of src){
        for (let j = 0; j < char.toLowerCase().length; j++) offsets.push([i, i + char.length]);
        i += char.length;
      }
    }
    let html = '', end = 0;
    for (const match of folded.matchAll(marks)){
      const start = offsets ? offsets[match.index][0] : match.index;
      const stop = offsets ? offsets[match.index + match[0].length - 1][1] : start + match[0].length;
      if (start < end) continue;
      html += escape(src.slice(end, start)) + '<mark>' + escape(src.slice(start, stop)) + '</mark>';
      end = stop;
    }
    return html + escape(src.slice(end));
  }
  function authorKey(row){
    return row.author_uid ? 'uid:' + row.author_uid : (row.author ? 'name:' + row.author.trim().toLowerCase() : '');
  }
  function yearOf(row){
    return /^\d{4}(?=$|[-/])/.exec(row.publish || '')?.[0] || 'unknown';
  }
  function matchRows(rows, query, filters, watched, otherMatch, textOf){
    const exclude = [...query.exclude, ...words(filters.exclude)];
    const rank = filters.order === 'relevance' && query.include.length > 0;
    const hits = [];
    const scores = new Map();
    for (const row of rows){
      if (filters.author && authorKey(row) !== filters.author) continue;
      if (filters.year && yearOf(row) !== filters.year) continue;
      if (filters.watched && watched.has(row.aweme_id) !== (filters.watched === 'seen')) continue;
      if (!otherMatch(row)) continue;
      if (query.include.length || exclude.length){
        const [title, author] = textOf(row);
        const contains = term => title.includes(term) || author.includes(term);
        if (!query.include.every(contains) || exclude.some(contains)) continue;
        if (rank) scores.set(row, query.include.reduce((score, term) => score + (title.includes(term) ? 2 : 1), 0));
      }
      hits.push(row);
    }
    if (rank) hits.sort((a,b) => scores.get(b) - scores.get(a));
    else if (filters.order === 'likes') hits.sort((a,b) => (b.digg ?? -1) - (a.digg ?? -1));
    else if (filters.order === 'duration') hits.sort((a,b) => (durationValue(b) ?? -1) - (durationValue(a) ?? -1));
    else if (filters.order === 'newest' || filters.order === 'oldest') {
      const sign = filters.order === 'newest' ? -1 : 1;
      hits.sort((a,b) => {
        const x = a.publish || '', y = b.publish || '';
        if (!x || !y) return Number(!!y) - Number(!!x);
        return sign * (x < y ? -1 : x > y ? 1 : 0);
      });
    }
    return hits;
  }

  function mount({menu, current, apply, replay, historyKey}){
    const summary = menu.querySelector('summary');
    const duration = menu.querySelector('#durationFilter');
    const panel = document.createElement('div');
    panel.id = 'librarySearchPanel';
    summary.setAttribute('aria-controls', panel.id);
    panel.innerHTML = `
      <label>排除词 <input type="search" data-field="exclude" placeholder="用空格分隔" autocomplete="off"></label>
      <div class="library-search-fields">
        <label>作者 <select data-field="author"></select></label>
        <label>发布年份 <select data-field="year"></select></label>
        <label>观看状态 <select data-field="watched"><option value="">全部</option><option value="seen">看过</option><option value="unseen">未看</option></select></label>
        <label>结果排序 <select data-field="order"><option value="">原顺序</option><option value="relevance">按命中度</option><option value="newest">最新发布</option><option value="oldest">最早发布</option><option value="likes">点赞最多</option><option value="duration">时长最长</option></select></label>
      </div>
      <div class="library-search-duration">时长</div>
      <div class="library-search-actions"><button type="button" data-reset>重置筛选</button></div>
      <div class="library-search-history" hidden>
        <div class="library-search-actions"><span>最近搜索</span><button type="button" data-clear-history>清空</button></div>
        <ul aria-label="最近搜索"></ul>
      </div>`;
    panel.querySelector('.library-search-duration').after(duration);
    menu.append(panel);
    const title = menu.querySelector('#durationLabel');
    const fields = Object.fromEntries([...panel.querySelectorAll('[data-field]')].map(el => [el.dataset.field, el]));
    const history = panel.querySelector('.library-search-history');
    const list = history.querySelector('ul');
    let optionRows, optionAuthor, shownHistory;
    // Limit native option nodes on large accounts. Every author remains reachable by name, UID or page.
    const authorPageSize = 100;
    let authorOptions = [], authorPage = 0;
    const lookup = document.createElement('div');
    lookup.className = 'library-search-actions';
    lookup.style.cssText = 'display:none; margin-top:8px';
    lookup.innerHTML = '<input type="search" aria-label="查找作者名或 UID" placeholder="查找作者名或 UID" autocomplete="off"><button type="button" aria-label="上一组作者">‹</button><span style="white-space:nowrap"></span><button type="button" aria-label="下一组作者">›</button>';
    panel.querySelector('.library-search-fields').before(lookup);
    const authorInput = lookup.querySelector('input');
    const [prevAuthor, nextAuthor] = lookup.querySelectorAll('button');
    function showAuthors(selected){
      const q = authorInput.value.trim().toLowerCase();
      const filtered = q ? authorOptions.filter(([id,label]) => label.toLowerCase().includes(q) || id.slice(id.indexOf(':')+1).includes(q)) : authorOptions;
      const pages = Math.max(1,Math.ceil(filtered.length / authorPageSize));
      authorPage = Math.min(pages-1,Math.max(0,authorPage));
      const page = filtered.slice(authorPage*authorPageSize,(authorPage+1)*authorPageSize);
      const pinned = selected && authorOptions.find(([id]) => id === selected);
      if (pinned && !page.includes(pinned)) page.unshift(pinned);
      options(fields.author,page,selected);
      fields.author.value = selected;
      lookup.querySelector('span').textContent = filtered.length ? `${authorPage+1} / ${pages}` : '无匹配';
      prevAuthor.disabled = !authorPage; nextAuthor.disabled = authorPage+1 >= pages;
    }
    authorInput.oninput = () => {authorPage=0;showAuthors(optionAuthor);};
    prevAuthor.onclick = () => {authorPage--;showAuthors(optionAuthor);};
    nextAuthor.onclick = () => {authorPage++;showAuthors(optionAuthor);};
    let memoryKey, memory = [];
    const style = document.createElement('style');
    style.textContent = `
      #librarySearchPanel{position:fixed;inset:auto 12px auto auto;top:var(--library-search-top);width:min(360px,calc(100vw - 24px));
        max-height:calc(100dvh - var(--library-search-top) - 12px);overflow:auto;box-sizing:border-box;padding:12px;
        background:var(--paper);color:var(--ink);border:1px solid var(--line-2);border-radius:var(--r-2);
        box-shadow:0 8px 28px #0004;font-size:12px;app-region:no-drag;-webkit-app-region:no-drag}
      #librarySearchPanel label{display:grid;gap:4px;min-width:0;color:var(--dim)}
      #librarySearchPanel :is(input,select){width:100%;min-width:0;box-sizing:border-box;min-height:32px;
        padding:4px 7px;color:var(--ink);background:var(--s-2);border:1px solid var(--line);border-radius:var(--r-2);font:inherit}
      #librarySearchPanel :focus-visible{outline:2px solid var(--mark);outline-offset:1px}
      .library-search-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;margin-top:8px}
      .library-search-duration{color:var(--dim);margin-top:10px}
      #librarySearchPanel #durationFilter{position:static;flex-direction:row;flex-wrap:wrap;min-width:0;padding:2px 0;
        background:transparent;border:0}
      .library-search-actions{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:5px;color:var(--dim)}
      .library-search-actions button,.library-search-history li button{padding:5px 7px;border-radius:var(--r-2);color:var(--ink);min-width:0}
      .library-search-actions button:hover,.library-search-history li button:hover{background:var(--mark-bg)}
      .library-search-history{margin-top:7px;border-top:1px solid var(--line)}
      .library-search-history ul{list-style:none;padding:0;margin:2px 0 0}
      #durationMenu summary[data-active]{color:var(--ink);box-shadow:inset 0 0 0 1px var(--mark-line)}
      .library-search-history li button{display:block;width:100%;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    `;
    document.head.append(style);

    function readHistory(){
      const key = historyKey();
      if (memoryKey !== key){ memoryKey = key; memory = []; }
      try {
        const raw = JSON.parse(localStorage.getItem(key) || '[]');
        return Array.isArray(raw) ? raw.filter(value => typeof value === 'string' && value.trim()).slice(0, 8) : [];
      } catch(e){ return memory; }
    }
    function writeHistory(values){
      memoryKey = historyKey(); memory = values;
      try { localStorage.setItem(memoryKey, JSON.stringify(values)); } catch(e){}
      if (menu.open) paintHistory();
    }
    function paintHistory(){
      const values = readHistory();
      const signature = JSON.stringify(values);
      if (signature === shownHistory) return;
      shownHistory = signature;
      const items = values.map(value => {
        const li = document.createElement('li');
        const button = document.createElement('button');
        button.type = 'button'; button.textContent = button.title = value;
        button.onclick = () => { menu.open = false; replay(value); };
        li.append(button);
        return li;
      });
      history.hidden = !items.length;
      list.replaceChildren(...items);
    }
    function remember(value){
      const term = value.trim();
      if (!term || term.length > 512) return;
      const values = readHistory();
      if (values[0] === term) return;
      writeHistory([term, ...values.filter(item => item.toLowerCase() !== term.toLowerCase())].slice(0, 8));
    }
    function options(select, entries, selected){
      const fragment = document.createDocumentFragment();
      fragment.append(new Option('全部', ''));
      for (const [key, label] of entries) fragment.append(new Option(label, key));
      if (selected && !entries.some(([key]) => key === selected))
        fragment.append(new Option('当前选项已无作品', selected));
      select.replaceChildren(fragment);
    }
    function paint(){
      const {state, rows, durationLabel} = current();
      const f = settings(state);
      title.textContent = durationLabel ? '筛选 · ' + durationLabel : '筛选';
      summary.setAttribute('aria-label', '高级筛选' + (durationLabel ? '，时长 ' + durationLabel : ''));
      summary.toggleAttribute('data-active', active(f) || !!durationLabel || !!f.order);
      if (!menu.open) return;
      if (rows !== optionRows){
        authorPage = 0; authorInput.value = '';
        const authors = new Map(), years = new Set();
        for (const row of rows){
          if (row.dead) continue;
          const key = authorKey(row);
          if (key && !authors.has(key)) authors.set(key, row.author || '未知作者');
          years.add(yearOf(row));
        }
        const names = new Map();
        for (const name of authors.values()) names.set(name, (names.get(name) || 0) + 1);
        authorOptions = [...authors].map(([key,name]) => [key, names.get(name) > 1 ? `${name}（${key.slice(key.indexOf(':') + 1)}）` : name]);
        lookup.style.display = authorOptions.length > authorPageSize ? 'flex' : 'none';
        showAuthors(f.author);
        options(fields.year, [...years].sort((a,b) => (Number(b) || 0) - (Number(a) || 0))
          .map(year => [year, year === 'unknown' ? '未知' : year]), f.year);
        optionRows = rows;
      } else if (optionAuthor !== f.author) showAuthors(f.author);
      optionAuthor = f.author;
      for (const [key, field] of Object.entries(fields)) if (field.value !== f[key]) field.value = f[key];
      paintHistory();
    }
    function position(){
      const header = menu.closest('#bar');
      panel.style.setProperty('--library-search-top', Math.round(header.getBoundingClientRect().bottom + 6) + 'px');
    }
    const resize = new ResizeObserver(() => { if (menu.open) position(); });
    resize.observe(menu.closest('#bar'));
    menu.addEventListener('toggle', () => { if (menu.open){ position(); paint(); } });
    panel.addEventListener('change', e => {
      const key = e.target.dataset.field;
      if (fields[key] === e.target) apply({[key]:e.target.value});
    });
    fields.exclude.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229){
        e.preventDefault(); apply({exclude:fields.exclude.value});
      }
    });
    panel.querySelector('[data-reset]').onclick = () => {
      authorPage = 0; authorInput.value = ''; showAuthors(''); apply(defaults, true);
    };
    panel.querySelector('[data-clear-history]').onclick = () => {
      summary.focus({preventScroll:true});
      writeHistory([]);
    };
    return {paint, remember};
  }
  return {settings, active, parse, highlight, matchRows, mount};
})();
