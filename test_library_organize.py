"""Edge regression for cross-source library operations. Only synthetic rows and temporary browser storage."""
from playwright.sync_api import expect, sync_playwright
from diagnostics_ui_interactions_offline import ORIGIN, fixture_html


def run():
    html = fixture_html(3)
    # Same ID in two sources, different IDs with the same title and author.
    html = html.replace('300000000', '100000000')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        page = browser.new_page(viewport={'width':1280, 'height':800})
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.route('**/*', lambda req: req.fulfill(content_type='text/html; charset=utf-8',body=html)
                   if req.request.url == ORIGIN else req.abort())
        page.set_default_timeout(4500)
        page.goto(ORIGIN)
        page.wait_for_selector('#grid .card')
        state = page.evaluate('JSON.stringify([DATA.fav,DATA.like])')
        page.click('#libraryOrganize')
        dialog = page.locator('#organizeDialog')
        expect(dialog).to_be_visible()
        expect(page.locator('#orgCount')).to_have_text('602 条')
        expect(page.locator('.org-row')).to_have_count(50)
        for scope, n in [('both',1),('fav',599),('like',2),('all',602)]:
            page.select_option('#orgScope',scope)
            expect(page.locator('#orgCount')).to_have_text(f'{n} 条')
        page.fill('#orgSearch', 'fixture-author-1 测试 1')
        matches = [str(prefix) + f'{i:08d}' for prefix, size in [(1,600),(3,3)] for i in range(size)
                   if str(i % 50).startswith('1')]
        expect(page.locator('#orgCount')).to_have_text(f'{len(matches)} 条')
        actual = []
        while True:
            actual.extend(page.locator('.org-row').evaluate_all('els => els.map(el=>el.dataset.id)'))
            if page.locator('#orgNext').is_disabled(): break
            page.click('#orgNext')
        assert actual == matches and {'100000001','300000001'} <= set(actual)
        page.fill('#orgSearch','')
        page.locator('.org-row input').first.check()
        page.click('#orgNext')
        page.locator('.org-row input').first.check()
        page.click('#orgPrev')
        expect(page.locator('.org-row input').first).to_be_checked()
        page.click('#orgAdd')
        expect(dialog.locator('output')).to_contain_text('已加入 2 条')
        assert page.evaluate('clips.items.map(x => x.vid)') == ['100000000','100000050']
        page.locator('.org-row input').first.check()
        expect(page.locator('#orgAdd')).to_be_disabled()
        page.click('#orgRemove')
        assert page.evaluate('clips.items.length') == 2
        page.click('#orgRemove')
        assert page.evaluate('clips.items.map(x => x.vid)') == ['100000050']
        assert page.evaluate('JSON.stringify([DATA.fav,DATA.like])') == state
        print('PASS ID-only merge, same-title works, source filters, selection across pages and confirmed removal')
        page.select_option('#orgScope','like')
        page.check('#orgAll')
        page.evaluate('playMedia=()=>{};ensurePreload=()=>{};clearPreload=()=>{};_plog=()=>{};enterPlayerFullscreen=()=>{};setMode("seq")')
        original = page.evaluate('ST[tab].focus')
        page.locator('.org-row button').first.click()
        assert page.evaluate('playId') == '300000001'
        assert page.evaluate('playList().length === 2 && roamPool().length === 2 && !prevForPlay(playId)')
        page.evaluate('stepPlay(1)')
        assert page.evaluate('playId === "300000002" && !nextForPlay(playId)')
        page.evaluate('closePlay()')
        expect(dialog).to_be_visible()
        expect(page.locator('#orgAll')).to_be_checked()
        assert page.evaluate('ST[tab].focus') == original
        assert page.evaluate('organizeQueue === null && playList().length===600')
        page.evaluate('''() => {
          const data = {fav:DATA.fav, like:DATA.like.slice(0,2), bin:DATA.bin, hot:DATA.hot};
          const batches = Object.fromEntries(Object.keys(data).map(k => [k, [{name:'fresh',q:'2026Q4',count:data[k].length,ids:data[k].map(d => d.aweme_id)}]]));
          applyPayload({build:BUILD+1,shell:SHELL_VER,data,batches,cats:CAT_META});
        }''')
        expect(page.locator('#orgCount')).to_have_text('1 条')
        expect(dialog.locator('output')).to_contain_text('已选 1 条')
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        print('PASS queue boundaries, restore on close and hot update selection by ID')
        page.locator('#search').fill('fixture-author-2')
        page.wait_for_function('searching()')
        page.click('#libraryOrganize')
        expect(page.locator('#orgScope')).to_have_value('current')
        assert page.locator('#orgCount').inner_text() == f"{page.evaluate('hitAll(ST[tab].q).length')} 条"
        for w,h in [(1280,800),(390,720),(320,568)]:
            page.set_viewport_size({'width':w,'height':h})
            assert dialog.evaluate('el=>el.scrollWidth<=el.clientWidth+1 && el.querySelector("#orgAdd").getBoundingClientRect().bottom <= innerHeight')
        assert not errors, errors
        print('PASS current search, responsive dialog and no runtime errors')
        browser.close()


if __name__ == '__main__':
    run()
