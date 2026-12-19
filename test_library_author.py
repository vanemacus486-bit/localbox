"""Exercise the library author page in Edge with synthetic library and video only."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from bridge_frontend import load_template
from bridge_security import html_json, render_page
from bridge_test_util import launch

ROOT = Path(__file__).resolve().parent
ORIGIN = 'http://library-author.fixture.test/'
MODULE = ROOT / 'assets' / 'frontend' / 'library-author.js'
CATS = {'hot': {'label': '筛选', 'hint': '', 'builtin': True}}


def row(id_, uid='filler', *, title=None, name='同名作者', publish='2026-10-01', likes=0):
    return {'aweme_id': str(id_), 'author_uid': uid, 'author': name, 'desc': title or f'作品 {id_}',
            'publish': publish, 'digg': likes, 'dur': 8, 'seq': -id_, 'cover': '',
            'q': '2026Q4', 'window': '2026-10-01 ~ 2026-12-01', 'media_kind': 'video'}


def batch(items, number, total):
    return {'name': f'合成批次 {number}', 'q': '2026Q4', 'part': number, 'parts': total,
            'count': len(items), 'ids': [item['aweme_id'] for item in items]}


def fixture(build):
    shared = row(101, 'author-a', title='跨来源作品', publish='2026-11-06', likes=8)
    fav_only = row(102, 'author-a', title='收藏独有', publish='2026-10-05', likes=99)
    like_only = row(103, 'author-a', title='喜欢独有', publish='2026-12-04', likes=12)
    same_name = row(104, 'author-b')
    missing_a = row(105, '')
    missing_b = row(106, '')
    no_date = row(107, 'author-a', title='时间未知的作品', publish='')
    groups = [[row(i) for i in range(200, 224)],
              [shared, fav_only, same_name, missing_a, missing_b, no_date] + [row(i) for i in range(300, 324)],
              [row(i) for i in range(400, 424)]]
    if build == 2:
        groups.insert(0, [row(i) for i in range(500, 524)])
        like_only = row(108, 'author-a', title='热换加入', publish='2026-12-09', likes=5)
    hot = [{**shared, 'hit': ['跨来源']}]
    data = {'fav': sum(groups, []), 'like': [{**shared, 'author_uid': ''}, like_only], 'hot': hot, 'bin': []}
    batches = {key: [batch(items, 1, 1)] if items else [] for key, items in data.items()}
    batches['fav'] = [batch(items, i, len(groups)) for i, items in enumerate(groups, 1)]
    return {'build': build, 'shell': 'library-author-test', 'data': data, 'batches': batches, 'cats': CATS}


def test_library_author():
    template = load_template()
    if "dialog.id = 'libraryAuthor'" not in template:
        # Use the same load order as the production assembler while this module lands independently.
        marker = 'const DATA = __DATA__;'
        assert marker in template
        template = template.replace(marker, MODULE.read_text(encoding='utf-8') + '\n' + marker, 1)
    initial = fixture(1)
    rendered = render_page(template, data=initial['data'], batches=initial['batches'], cats=CATS,
                           protocol='fixture:no-op', build=1, snapshot='离线测试', favicon='', mark='',
                           shell=initial['shell'])
    media = (ROOT / 'test_fixtures' / 'playback_keyboard.webm').read_bytes()
    errors = []
    with sync_playwright() as playwright:
        browser = launch(playwright, headless=True)
        context = browser.new_context(viewport={'width': 1100, 'height': 740})

        def handle(route):
            url = route.request.url
            if url == ORIGIN:
                route.fulfill(content_type='text/html; charset=utf-8', body=rendered)
            elif url.startswith(ORIGIN + 'Bridge-data.js?'):
                route.fulfill(content_type='text/javascript', body='window.__BRIDGE_DATA=' + html_json(fixture(2)))
            elif url == ORIGIN + 'work.webm':
                route.fulfill(content_type='video/webm', body=media)
            else:
                route.abort()

        context.route('**/*', handle)
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(ORIGIN)
        page.evaluate('''url => {
          pingResolver = () => Promise.resolve(true); resolverUp = true;
          resolveUrl = () => Promise.resolve({ok:true, kind:'video', url});
          ensurePreload = () => {}; clearPreload(); _plog = () => {};
          setMode('seq'); setBatch(1);
        }''', ORIGIN + 'work.webm')
        page.wait_for_function('Date.now() > feedHold && feedActive()')
        author = page.locator('#libraryAuthor')
        work = author.locator('.la-work')
        sources = author.get_by_label('来源')
        sort = author.get_by_label('排序')
        entry = page.locator('#grid .card[data-id="101"] button[data-action="author"]')
        entry.scroll_into_view_if_needed()
        entry.focus()
        anchor = page.evaluate('captureAnchor()')
        assert anchor and page.evaluate('scrollY') > 0
        assert page.locator('#grid .bsec .card[data-id="101"]').count() == 1
        page.keyboard.press('Enter')
        expect(author).to_be_visible()
        expect(author.get_by_role('heading', name='同名作者')).to_be_visible()
        expect(page.locator('#play')).to_be_hidden()
        backgrounds = [page.evaluate('theme => { applyTheme(theme, false); return getComputedStyle(document.getElementById("libraryAuthor")).backgroundColor; }', theme)
                       for theme in ('light', 'dark')]
        assert backgrounds[0] != backgrounds[1], backgrounds
        assert work.evaluate_all('(els) => els.map(el => el.dataset.id)') == ['103', '101', '102', '107']
        expect(work.locator('text=收藏 · 喜欢 · 发布 2026-11-06')).to_have_count(1)
        expect(author.get_by_text('2026-10-01 ~ 2026-12-01')).to_have_count(0)

        # Native arrow and Space behavior keeps the underlying library and player idle.
        sources.focus()
        page.keyboard.press('ArrowDown')
        expect(sources).to_have_value('fav')
        assert work.evaluate_all('(els) => els.map(el => el.dataset.id)') == ['101', '102', '107']
        assert page.evaluate('ST.fav.batch') == 1
        sources.select_option('like')
        assert work.evaluate_all('(els) => els.map(el => el.dataset.id)') == ['103', '101']
        sources.select_option('all')
        sort.select_option('old')
        assert work.evaluate_all('(els) => els.map(el => el.dataset.id)') == ['102', '101', '103', '107']
        sort.select_option('likes')
        assert work.evaluate_all('(els) => els.map(el => el.dataset.id)') == ['102', '103', '101', '107']
        follow = author.get_by_role('button', name='关注', exact=True)
        follow.focus()
        page.keyboard.press('Space')
        expect(author.get_by_role('button', name='取消关注')).to_be_focused()
        assert page.evaluate('following.has("author-a") && DATA.follow.length === 4')
        page.keyboard.press('Space')
        expect(follow).to_be_focused()
        assert page.evaluate('!following.has("author-a") && DATA.follow.length === 0')

        # A real payload swap with a new first batch preserves the underlying work's screen position.
        sources.select_option('like')
        page.evaluate('lastAct = 0; requestRefresh(2)')
        expect(work.filter(has_text='热换加入')).to_be_visible()
        expect(work.filter(has_text='喜欢独有')).to_have_count(0)
        expect(sources).to_have_value('like')
        expect(sort).to_have_value('likes')
        assert page.evaluate('ST.fav.batch') == 2

        # Play a work present only in Likes using the production media element and renderer.
        selected = work.filter(has_text='热换加入')
        selected.focus()
        page.keyboard.press('Space')
        expect(author).to_be_hidden()
        expect(page.locator('#play')).to_be_visible()
        page.wait_for_function('playId === "108" && curVideo()?.readyState >= 2 && curVideo().videoWidth === 160')
        assert page.evaluate('playList().map(r => r.aweme_id)') == work.evaluate_all('(els) => els.map(el => el.dataset.id)')
        assert page.evaluate('roamPool() === playList() && !nextForPlay(playList().at(-1).aweme_id)')
        if page.evaluate('!!document.fullscreenElement'):
            page.evaluate('document.exitFullscreen()')
        page.evaluate('setPlayerHud(true); setPlayerMore(true)')
        page.locator('#plmeta').click()
        assert page.evaluate('authorMode?.uid') == 'author-a'
        page.keyboard.press('Escape')
        assert page.evaluate('!authorMode && playId === "108"')
        page.keyboard.press('Escape')
        expect(author).to_be_visible()
        expect(selected).to_be_focused()
        page.keyboard.press('Escape')
        expect(author).to_be_hidden()
        expect(entry).to_be_focused()
        position = page.evaluate('id => document.querySelector(`#grid .card[data-id="${id}"]`).getBoundingClientRect().top', anchor['id'])
        assert abs(position - anchor['top']) <= 2, (anchor, position)
        assert page.evaluate('ST.fav.batch') == 2

        # A missing UID is scoped to the work ID even when every display name matches.
        page.locator('#grid .card[data-id="105"] button[data-action="author"]').click()
        assert work.evaluate_all('(els) => els.map(el => el.dataset.id)') == ['105']
        expect(follow).to_be_disabled()
        sources.select_option('like')
        expect(author.get_by_text('此来源暂无作品')).to_be_visible()
        author.get_by_role('button', name='← 返回').click()

        # Independent search and right-click collection actions still use the original grid routes.
        page.evaluate('setTab("hot")')
        page.locator('#grid [data-q="跨来源"]').click()
        expect(page.locator('#search')).to_have_value('跨来源')
        page.locator('#grid .card[data-id="101"] .shot-play').click(button='right')
        assert page.evaluate('inOneClip("101")')
        page.locator('#grid .card[data-id="101"] button[data-action="author"]').click()
        page.keyboard.press('Escape')
        expect(page.locator('#search')).to_have_value('跨来源')
        assert not errors, errors
        browser.close()


if __name__ == '__main__':
    test_library_author()
    print('PASS library author, theme, source filters, keyboard, follow, hot swap and synthetic video')
