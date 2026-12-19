"""Real settings clicks must change computed grid tracks, not just button state.
Tests generated HTML with all network requests intercepted and isolated storage.
"""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / 'douyin_data' / 'Bridge.html'
OUT = ROOT / '_runs' / 'column_layout'
OUT.mkdir(parents=True, exist_ok=True)
results = []


def check(name, passed, evidence):
    results.append(dict(name=name, passed=bool(passed), evidence=evidence))
    print(('PASS ' if passed else 'FAIL ') + name + ' ' + json.dumps(evidence, ensure_ascii=False), flush=True)


def grid_state(page):
    return page.evaluate('''()=>({
      selected:document.body.dataset.cols||'',
      stored:localStorage.getItem('bridge.cols'),
      variable:getComputedStyle(document.body).getPropertyValue('--cols').trim(),
      columns:getComputedStyle(document.getElementById('grid')).gridTemplateColumns.split(/\\s+/).length,
      tracks:getComputedStyle(document.getElementById('grid')).gridTemplateColumns,
      active:document.querySelector('#colseg button.on')?.dataset.cols,
      cards:document.querySelectorAll('#grid .card').length,
      tracks:(()=>{const s=document.querySelector('#grid .bsec');
        return s?getComputedStyle(s).gridTemplateColumns.split(/\\s+/).length:0})()
    })''')


with sync_playwright() as pw:
    browser = pw.chromium.launch(channel='msedge', headless=True)
    context = browser.new_context(viewport={'width':1200,'height':760}, service_workers='block')
    context.route('http://**/*', lambda r:r.abort())
    context.route('https://**/*', lambda r:r.abort())
    page = context.new_page()
    page.goto(PAGE.as_uri())
    page.wait_for_selector('#grid .card')
    for width in [1760,1440,1200,1180,960,700,680,627]:
        page.set_viewport_size({'width':width,'height':900})
        page.click('#setopen')
        for n in [4,5,6,8]:
            page.locator(f'#colseg button[data-cols="{n}"]').click()
            state = grid_state(page)
            check(f'{width}px click {n} columns', state['tracks']==n and state['selected']==str(n) and state['stored']==str(n) and state['active']==str(n), state)
        page.click('#setclose')
    page.set_viewport_size({'width':1200,'height':760})
    page.click('#setopen')
    page.locator('#colseg button[data-cols="6"]').click()
    page.click('#setclose')
    # 分类入口现在在侧栏（库段只留收藏/喜欢/回收站）；贯通视图的列数看段内网格
    for tab in ['like','bin','fav']:
        page.locator(f'#tabs .tab[data-tab="{tab}"]').click()
        state=grid_state(page)
        check(f'6 columns retained on {tab}', state['tracks']==6, state)
    page.locator('#sidebarCatsInner .cat-nav[data-cat-key="hot"]').click()
    state=grid_state(page)
    check('6 columns retained on hot', state['tracks']==6, state)
    page.reload()
    page.wait_for_selector('#grid .card')
    state=grid_state(page)
    check('6 columns survive reload', state['tracks']==6 and state['active']=='6', state)
    page.click('#setopen')
    page.locator('#colseg button[data-cols=""]').click()
    state=grid_state(page)
    check('default restores responsive grid', state['tracks']==4 and state['selected']=='' and state['stored'] is None, state)
    page.click('#setclose')
    page.screenshot(path=str(OUT/'default.png'))
    page.click('#setopen')
    page.locator('#colseg button[data-cols="6"]').click()
    page.click('#setclose')
    page.screenshot(path=str(OUT/'six-columns.png'))
    browser.close()
(OUT/'report.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
failed=[r['name'] for r in results if not r['passed']]
print(f'{len(results)-len(failed)}/{len(results)} passed', flush=True)
raise SystemExit(1 if failed else 0)
