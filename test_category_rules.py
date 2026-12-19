# -*- coding: utf-8 -*-
r"""分类规则面板 / 标签增删 / Esc 关搜索 —— 回归测试（2026-11-14）。

覆盖用户这一轮提的四件事：
  1. 「分类」行右侧有「规则」按钮，点开能看到当前分类规则（四张词表 + 权重 + 门槛）；
  2. 规则能改，保存 → POST /cats（body 正确，写盘由 bridge_categories 负责）；
  3. 同一行能添加 / 删除标签（POST /cats、POST /cats/delete，页面立刻反映）；
  4. BUG：点开搜索后 Esc 关不掉 —— 焦点离开输入框后也必须能关。

页内数据全是合成的（diagnostics_ui_interactions_offline.fixture_html），
fetch 全部由页内假实现接管：不碰真实 categories.json，不起重建，不联网。
跑法：venv\Scripts\python.exe test_category_rules.py
"""
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from diagnostics_ui_interactions_offline import fixture_html, ORIGIN   # noqa: E402
from playwright.sync_api import sync_playwright                        # noqa: E402

RESULTS = []


def record(name, passed, evidence):
    RESULTS.append(dict(name=name, passed=bool(passed), evidence=evidence))
    print(('PASS ' if passed else 'FAIL ') + name + ' ' + json.dumps(evidence, ensure_ascii=False), flush=True)


# ───────────────────────── 1 · Python 侧：规则读写契约 ─────────────────────────
def python_checks():
    import bridge_categories as bc

    tmp = Path(tempfile.mkdtemp())
    old = bc.FILE
    bc.FILE = tmp / 'categories.json'
    try:
        st = bc.state()
        record('empty rules file still exposes the builtin category',
               [e['id'] for e in st] == ['hot'] and st[0]['builtin'] and not st[0]['overridden'],
               dict(ids=[e['id'] for e in st], builtin=st[0]['builtin'], overridden=st[0]['overridden']))

        e = bc.save({'id': 'knowledge', 'label': '知识', 'tags': '科普，历史\n原理',
                     'kw': ['讲解'], 'w_tag': 3, 'w_kw': 1, 'min': 3, 'cap': 300, 'hint': 'h'})
        st = {x['id']: x for x in bc.state()}
        record('saving a new category writes the file and parses mixed-separator word lists',
               e['id'] == 'knowledge' and e['tags'] == ['科普', '历史', '原理']
               and st['knowledge']['label'] == '知识' and st['knowledge']['overridden']
               and not st['knowledge']['builtin'],
               dict(entry=e, state={k: v['label'] for k, v in st.items()}))

        # 只改门槛：不能把四张词表冲空（load_categories 对「用户覆盖内置」是缺字段补空表）
        before = {x['id']: x for x in bc.state()}['hot']
        bc.save({'id': 'hot', 'min': 4})
        after = {x['id']: x for x in bc.state()}['hot']
        record('partial save keeps the builtin word lists intact',
               after['min'] == 4 and after['tags'] == before['tags'] and after['neg'] == before['neg']
               and len(after['neg']) > 50,
               dict(before_tags=len(before['tags']), after_tags=len(after['tags']), min=after['min']))

        try:
            bc.save({'id': 'Bad Key!', 'label': 'x'})
            bad_id = None
        except ValueError as exc:
            bad_id = str(exc)
        record('invalid category key is rejected', bool(bad_id), dict(err=bad_id))

        out = bc.delete('knowledge')
        record('deleting a custom category removes it and keeps builtin hot',
               out['removed'] and [c['id'] for c in out['cats']] == ['hot'], dict(cats=[c['id'] for c in out['cats']]))

        out = bc.delete('hot')
        hot = {x['id']: x for x in out['cats']}['hot']
        record('deleting the override restores the builtin hot rules',
               out['removed'] and hot['builtin'] and not hot['overridden'] and len(hot['neg']) > 50,
               dict(overridden=hot['overridden'], neg=len(hot['neg'])))
    finally:
        bc.FILE = old


# ───────────────────────── 2 · 页内 fixture ─────────────────────────
FAKE_CATS = [
    {'id': 'hot', 'label': '分类甲', 'hint': '甲说明', 'builtin': True, 'overridden': True,
     'tags': ['甜妹', '美女'], 'kw': ['气质'], 'dance': ['舞蹈'], 'fit': ['瑜伽'], 'neg': ['男'],
     'w_tag': 3, 'w_kw': 0, 'w_dance': 2, 'w_fit': 1, 'min': 3, 'author_score': 1, 'cap': 300},
    {'id': 'other', 'label': '分类乙', 'hint': '乙说明', 'builtin': False, 'overridden': True,
     'tags': ['知识'], 'kw': [], 'dance': [], 'fit': [], 'neg': [],
     'w_tag': 3, 'w_kw': 1, 'w_dance': 0, 'w_fit': 0, 'min': 3, 'author_score': 1, 'cap': 300},
]


def rules_html():
    html = fixture_html(60)

    def row(prefix, i):
        return dict(aweme_id=f'{prefix}{i:08d}', desc=f'fixture 中文 {i}', author='fixture-author',
                    author_uid='90001', cover='', url='', dur=15, create_time=1700000000 - i,
                    win='2026Q4', kind='video')

    data = {'fav': [row('1', i) for i in range(20)], 'hot': [row('2', i) for i in range(20)],
            'other': [row('5', i) for i in range(20)], 'like': [row('3', i) for i in range(20)],
            'bin': []}
    batches = {k: ([dict(name='b', q='2026Q4', part=1, parts=1, count=len(v),
                         ids=[d['aweme_id'] for d in v])] if v else []) for k, v in data.items()}
    cats = {'hot': {'label': '分类甲', 'hint': '甲说明', 'count': 20, 'builtin': True},
            'other': {'label': '分类乙', 'hint': '乙说明', 'count': 20, 'builtin': False}}
    for name, value in [('DATA', data), ('BATCH_META', batches), ('CAT_META', cats)]:
        html, n = re.subn(r'(const ' + name + r' = ).*?(;[^\n]*\n)',
                          lambda m: m[1] + json.dumps(value, ensure_ascii=False) + m[2], html, count=1)
        assert n == 1, name
    return html


FAKE_FETCH = """
(cats) => {
  window.__cats = cats;
  window.__calls = [];
  window.fetch = (u, o) => {
    const url = String(u);
    const body = (o && o.body) ? JSON.parse(o.body) : null;
    __calls.push({url: url, method: (o && o.method) || 'GET', body: body});
    if (url.indexOf('/cats/delete') >= 0) {
      __cats = __cats.filter(c => c.id !== body.id);
      return Promise.resolve({json: () => Promise.resolve({ok: true, removed: true, id: body.id, cats: __cats})});
    }
    if (url.indexOf('/cats') >= 0) {
      if (o && o.method === 'POST') {
        const i = __cats.findIndex(c => c.id === body.id);
        const merged = Object.assign({builtin: false, overridden: true}, i >= 0 ? __cats[i] : {}, body);
        if (i >= 0) __cats[i] = merged; else __cats.push(merged);
        return Promise.resolve({json: () => Promise.resolve({ok: true, cat: merged, rebuilt: true, cats: __cats})});
      }
      return Promise.resolve({json: () => Promise.resolve({ok: true, cats: __cats})});
    }
    return Promise.resolve({json: () => Promise.resolve({ok: true})});
  };
}
"""


def ui_checks():
    html = rules_html()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
        context = browser.new_context(viewport={'width': 1536, 'height': 864}, service_workers='block')
        context.route('**/*', lambda r: r.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
                      if r.request.url == ORIGIN else r.abort())
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))

        def reset():
            page.goto(ORIGIN, wait_until='load')
            page.wait_for_selector('#grid .card')
            page.evaluate(FAKE_FETCH, FAKE_CATS)

        reset()
        page.click('.cat-nav[data-cat-key=hot]')
        page.wait_for_selector('#catTabs:not([hidden])')

        # 1) 工具按钮在分类子标签那一行里，且在标签右侧
        add_box = page.locator('#catTabs .cat-tools #catAdd').bounding_box()
        rule_box = page.locator('#catTabs #catRule').bounding_box()
        last_tab = page.locator('#catTabsInner .cat-tab').last.bounding_box()
        record('规则 / ＋标签 live in the category row, right of the last sub-tab',
               bool(add_box and rule_box and last_tab)
               and rule_box['x'] > last_tab['x'] + last_tab['width'] - 1,
               dict(rule_x=rule_box and rule_box['x'], tab_right=last_tab and (last_tab['x'] + last_tab['width'])))

        # 2) 点「规则」→ 面板打开并回填当前分类规则
        page.click('#catRule')
        page.wait_for_function("document.getElementById('catrule').classList.contains('on')")
        page.wait_for_function("document.getElementById('crtags').value !== ''")
        shown = page.evaluate("""({title: document.getElementById('crtitle').textContent,
                                  label: document.getElementById('crlabel').value,
                                  tags: document.getElementById('crtags').value,
                                  kw: document.getElementById('crkw').value,
                                  min: document.getElementById('crmin').value,
                                  cap: document.getElementById('crcap').value,
                                  reset: !document.getElementById('crreset').hidden,
                                  del: !document.getElementById('crdelete').hidden})""")
        record('rule panel shows the current category rule',
               shown['label'] == '分类甲' and shown['tags'] == '甜妹，美女' and shown['kw'] == '气质'
               and shown['min'] == '3' and shown['cap'] == '300' and shown['del'] is False,
               shown)

        # 3) 改门槛 → 保存 → POST /cats（body 只带改过的东西 + 完整词表），面板收起
        page.fill('#crmin', '4')
        page.click('#crsave')
        page.wait_for_function("!document.getElementById('catrule').classList.contains('on')")
        posts = page.evaluate("__calls.filter(c => c.method === 'POST' && c.url.indexOf('/cats') >= 0)")
        post = posts[-1] if posts else {}
        record('saving a rule POSTs the edited rule to /cats',
               post.get('url', '').endswith('/cats') and post.get('body', {}).get('id') == 'hot'
               and post.get('body', {}).get('min') == 4
               and post.get('body', {}).get('tags') == ['甜妹', '美女']
               and post.get('body', {}).get('neg') == ['男'],
               dict(body=post.get('body')))

        # 4) ESC 关掉规则面板（面板里 input 有焦点时也一样）
        page.click('#catRule')
        page.wait_for_selector('#catrule.on')
        page.keyboard.press('Escape')
        record('Escape closes the rule panel',
               not page.evaluate("document.getElementById('catrule').classList.contains('on')"), {})

        # 5) ＋标签 → 填名 / 词 → 保存 → 行里立刻多一个标签
        page.click('#catAdd')
        page.wait_for_selector('#catrule.on')
        new_id = page.input_value('#crid')
        page.fill('#crlabel', '测试标签')
        page.fill('#crtags', '测试词，另一个词')
        page.click('#crsave')
        page.wait_for_selector('.cat-tab[data-key="%s"]' % new_id)
        added = page.evaluate("""(id) => ({label: document.querySelector('.cat-tab[data-key="' + id + '"]').textContent,
                                            keys: CAT_KEYS.slice()})""", new_id)
        record('adding a category from the row appends a sub-tab immediately',
               added['keys'][-1] == new_id and added['label'].startswith('测试标签'),
               dict(new_id=new_id, label=added['label'], keys=added['keys']))

        # 6) 标签上的 × → 确认 → POST /cats/delete → 标签消失
        page.hover('.cat-tab[data-key="%s"]' % new_id)
        page.click('.cat-x[data-del="%s"]' % new_id)
        page.wait_for_selector('#modal3.on')
        page.click('#m3go')
        page.wait_for_function("""(id) => !document.querySelector('.cat-tab[data-key="' + id + '"]')""", arg=new_id)
        dels = page.evaluate("__calls.filter(c => c.method === 'POST' && c.url.indexOf('/cats/delete') >= 0)")
        record('deleting a category from the row posts /cats/delete and removes the sub-tab',
               bool(dels) and dels[-1]['body']['id'] == new_id,
               dict(body=dels[-1]['body'] if dels else None))

        # 搜索框已常显。失焦后 Esc 仍须清空查询、退出搜索态，并保留输入入口。
        reset()
        page.click('#searchBtn')
        page.fill('#search', 'fixture')
        page.wait_for_function("ST[tab].q === 'fixture'")
        page.keyboard.press('j')                     # 焦点离开输入框（真实用户的「点一下 / 滚一下」）
        page.evaluate("document.getElementById('search').blur()")
        page.keyboard.press('Escape')
        after = page.evaluate("""({q: ST[tab].q, value: document.getElementById('search').value,
                                  searching: document.getElementById('bar').classList.contains('searching'),
                                  display: getComputedStyle(document.querySelector('.searchline')).display})""")
        record('Escape clears the query after blur and keeps the persistent search input visible',
               after['q'] == '' and after['value'] == '' and after['searching'] is False
               and page.locator('#search').is_visible(),
               after)

        # 8) 输入框还有焦点时 Esc 也关（原来的路径别退化）
        reset()
        page.click('#searchBtn')
        page.fill('#search', 'fixture')
        page.wait_for_function("ST[tab].q === 'fixture'")
        page.keyboard.press('Escape')
        after = page.evaluate("""({q: ST[tab].q, searching: document.getElementById('bar').classList.contains('searching')})""")
        record('Escape from inside the input also closes the search row',
               after['q'] == '' and after['searching'] is False, after)

        record('no browser runtime errors', not errors, errors)
        browser.close()


def main():
    python_checks()
    ui_checks()
    out = ROOT / '_runs' / 'category_rules_result.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding='utf-8')
    ok = sum(1 for r in RESULTS if r['passed'])
    print('RESULT %d/%d passed; evidence=%s' % (ok, len(RESULTS), out), flush=True)
    return 0 if ok == len(RESULTS) else 1


if __name__ == '__main__':
    sys.exit(main())
