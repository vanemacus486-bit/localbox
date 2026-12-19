"""Floating library sidebar regression. Synthetic records; no real accounts or updates.
Run: venv/Scripts/python.exe test_sidebar.py
"""
import re
import tempfile
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright
from diagnostics_ui_interactions_offline import fixture_html, ORIGIN
from refresh_bridge_page import refresh, runtime_values, SCRIPTS

ROOT = Path(__file__).resolve().parent


def exercise_sidebar(page):
    """Exercise the same original controls in a browser or native WebView2."""
    checks = []

    def check(name, condition):
        assert condition, name
        checks.append(name)

    page.wait_for_selector('#librarySidebar', state='attached')
    page.evaluate("localStorage.removeItem('bridge.sidebar.collapsed')")
    page.set_viewport_size({'width': 1440, 'height': 900})
    page.reload(wait_until='load')
    page.wait_for_selector('#librarySidebar')
    check('nav order fav/like/follow/recent/clips in #tabs',
          page.locator('#librarySidebar #tabs .tab').evaluate_all(
              "els => els.map(x=>x.dataset.tab)") == ['fav', 'like', 'follow', 'recent', 'clips'])
    check('bin moved to sidebar-bottom, above settings',
          page.locator('#librarySidebar .sidebar-bottom .tab').evaluate_all(
              "els => els.map(x=>x.dataset.tab)") == ['bin']
          and page.evaluate("""() => {
            const bin = document.querySelector('.sidebar-bottom .tab[data-tab="bin"]');
            const set = document.getElementById('setopen');
            return !!bin && bin.getBoundingClientRect().bottom <= set.getBoundingClientRect().top;
          }"""))
    check('sidebar-cats title row carries the ＋ new-category button',
          page.locator('#sidebarCatsAdd').is_visible())
    page.click('#sidebarCatsAdd')
    check('＋ opens the new category rule panel',
          page.locator('#catrule').evaluate("e => e.classList.contains('on')"))
    page.keyboard.press('Escape')
    check('all controls occur once', page.evaluate("""() =>
      ['searchBtn','setopen','upd','updfull','tabs','sidebarClose','sidebarOpen'].every(id=>
        document.querySelectorAll('#'+id).length===1)"""))
    check('control placement and button sizes', page.evaluate("""() => {
      const r=id=>document.getElementById(id).getBoundingClientRect();
      const side=r('librarySidebar'),search=r('searchBtn'),close=r('sidebarClose'),
        sync=r('syncToggle'),tabs=r('tabs'),settings=r('setopen');
      return side.left>0 && side.top>0 && search.left>side.left+side.width/2 &&
        close.left>search.left && search.bottom<sync.top && sync.bottom<tabs.top &&
        sync.height===40 && r('tabs').height>=240 &&
        settings.top>tabs.bottom && settings.bottom>side.bottom-55;
    }"""))
    check('neutral UI token values and card rhythm', page.evaluate("""() => {
      const css=s=>getComputedStyle(document.querySelector(s));
      return css('body').backgroundColor==='rgb(11, 11, 12)' && css('#librarySidebar').backgroundColor==='rgb(20, 20, 22)' &&
        css('.desc').color==='rgba(255, 255, 255, 0.92)' && css('.au').color==='rgba(255, 255, 255, 0.52)' &&
        css('.win').color==='rgba(255, 255, 255, 0.34)' && css('.shot').borderRadius==='8px' &&
        css('#syncToggle').borderRadius==='6px' && css('.q').borderRadius==='4px' &&
        css('#grid').columnGap==='20px' && css('#grid').rowGap==='24px' && css('.desc').lineHeight==='24px';
    }"""))
    check('sync options hidden initially', not page.locator('#upd').is_visible() and not page.locator('#updfull').is_visible())
    check('current-view toolbar hierarchy', page.evaluate("document.getElementById('viewTitle').textContent==='收藏' && getComputedStyle(document.getElementById('where')).fontSize==='12px' && document.getElementById('older').getBoundingClientRect().width===26 && document.getElementById('older').getBoundingClientRect().left-document.getElementById('newer').getBoundingClientRect().right===2"))
    check('tab counts use tabular dim right-aligned numerals', page.evaluate("['n-fav','n-like','n-recent'].every(id=>{const s=getComputedStyle(document.getElementById(id));return s.fontVariantNumeric==='tabular-nums'&&s.textAlign==='right'&&s.opacity==='0.35';})"))
    page.hover('#tabs [data-tab="like"]');page.wait_for_timeout(180)
    check('tab counts brighten on hover', page.locator('#n-like').evaluate("e=>getComputedStyle(e).opacity==='0.7'"))
    page.mouse.move(1000,500)
    page.click('#syncToggle');page.keyboard.press('Escape')
    check('sync disclosure Escape closes and restores focus', page.evaluate("!document.getElementById('syncMenu').open && document.activeElement.id==='syncToggle'"))
    for state in ['ready','warning','error']:
        page.evaluate("state=>setSyncStatus(state,'测试状态')",state)
        check('sync status '+state, page.get_attribute('#syncStatus','data-state')==state and page.get_attribute('#syncToggle','aria-label')=='同步：测试状态')
    for tab in ['like', 'bin', 'follow', 'recent', 'clips', 'fav']:
        page.click('#librarySidebar .tab[data-tab="' + tab + '"]')
        check('tab '+tab+' retains original handler', page.get_attribute('body', 'data-tab') == tab)
        check('view title follows '+tab, page.locator('#viewTitle').inner_text() ==
              {'like':'喜欢','bin':'回收','follow':'关注','recent':'观看历史','clips':'收藏夹','fav':'收藏'}[tab])
    page.click('#librarySidebar .cat-nav[data-cat-key="hot"]')
    check('category click enters filter view',
          page.get_attribute('body', 'data-tab') == 'hot'
          and page.locator('#viewTitle').inner_text() == '筛选')
    page.click('#searchBtn')
    check('search focuses original input', page.locator('#search').evaluate('e=>e===document.activeElement'))
    page.locator('#search').fill('fixture-author-49')
    page.wait_for_timeout(250)
    check('search filters records', page.evaluate("ST[tab].q==='fixture-author-49' && document.querySelectorAll('#grid .card').length>0 && document.querySelectorAll('#grid .card').length<DATA.fav.length"))
    page.keyboard.press('Escape')
    check('Escape clears and closes search', page.evaluate("!ST[tab].q && !document.getElementById('bar').classList.contains('searching')"))
    page.click('#setopen')
    check('bottom settings opens existing dialog', page.locator('#set').evaluate("e=>e.classList.contains('on')"))
    page.keyboard.press('Escape')
    for button, dialog, cancel in [('upd', 'modal', 'mcancel'), ('updfull', 'modal2', 'f2cancel')]:
        page.click('#syncToggle')
        page.click('#'+button)
        check(button+' opens existing confirmation', page.locator('#'+dialog).evaluate("e=>e.classList.contains('on')"))
        page.click('#'+cancel)
    page.click('#sidebarClose')
    check('collapse provides reopen button', page.locator('#sidebarOpen').is_visible() and not page.locator('#librarySidebar').is_visible())
    page.keyboard.press('/')
    check('keyboard search works collapsed', page.locator('#search').evaluate('e=>e===document.activeElement'))
    page.keyboard.press('Escape')
    page.reload(wait_until='load')
    check('collapse survives reload', page.locator('#sidebarOpen').is_visible())
    page.click('#sidebarOpen')
    check('sidebar reopens', page.locator('#librarySidebar').is_visible())
    page.evaluate("applyTheme('light',false)")
    check('light theme is retained', page.get_attribute('html', 'data-theme') == 'light')
    page.evaluate("applyTheme('dark',false)")
    for width in [760, 390, 320]:
        page.set_viewport_size({'width': width, 'height': 740})
        if page.locator('#sidebarOpen').is_visible():
            page.click('#sidebarOpen')
        check(str(width)+'px sidebar fits viewport', page.evaluate("""() => {
          const r=document.getElementById('librarySidebar').getBoundingClientRect();
          return r.left>=0 && r.right<=innerWidth && document.documentElement.scrollWidth<=innerWidth;
        }"""))
        page.click('#tabs [data-tab="like"]')
        check(str(width)+'px selecting tab dismisses sidebar', page.locator('#sidebarOpen').is_visible())
        page.click('#sidebarOpen')
        page.click('#searchBtn')
        check(str(width)+'px search is accessible', page.locator('#search').evaluate('e=>e===document.activeElement') and not page.locator('#librarySidebar').is_visible())
        page.keyboard.press('Escape')
    return checks


class SidebarTests(unittest.TestCase):
    def test_original_controls_and_responsive_interactions(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', headless=True)
            context = browser.new_context(viewport={'width': 1440, 'height': 900}, service_workers='block')
            html = fixture_html(40)
            # Simulate an old retained shell with all settings that were removed.
            html = html.replace('data-pane="display">显示</button>', 'data-pane="display">外观与显示</button>')
            legacy_nav = '<div class="sgroup">浏览与播放</div>' + ''.join(
                '<button class="snavitem" data-pane="'+key+'">'+label+'</button>'
                for key, label in [('browse', '浏览'), ('play', '播放'), ('lib', '分类与库')])
            html = html.replace('<div class="snone"', legacy_nav+'<div class="snone"', 1)
            legacy_panes = ''.join('<div class="pane" data-pane="'+key+'"><div class="sec"><h3>旧说明</h3></div></div>'
                                   for key in ['browse', 'play', 'lib'])
            html = html.replace('<div class="spane">', '<div class="spane">'+legacy_panes, 1)
            html = html.replace('<div class="pane" data-pane="misc" role="tabpanel">',
                                '<div class="pane" data-pane="misc" role="tabpanel"><div class="sec first"><h3>回收站</h3></div><div class="sec" id="account-update-help"><h3>更新库 / 全量重扫</h3><p>旧说明</p></div>', 1)
            restored = []
            def route_request(route):
                url = route.request.url
                cors = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'X-Bridge-Token, Content-Type',
                        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS'}
                if route.request.method == 'OPTIONS':
                    route.fulfill(status=204, headers=cors)
                elif '/excluded?' in url:
                    route.fulfill(status=200, headers=cors, json={'ok': True, 'items': [] if restored else
                                  [{'id': 'fixture-removed', 'author': '合成作者', 'desc': '合成移出作品', 'at': '2026-11-22'}]})
                elif url.endswith('/exclude') and route.request.method == 'POST':
                    restored.append(route.request.post_data_json)
                    route.fulfill(status=200, headers=cors, json={'ok': True})
                elif url == ORIGIN:
                    route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
                else:
                    route.abort()
            context.route('**/*', route_request)
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(ORIGIN, wait_until='load')
            checks = exercise_sidebar(page)
            self.assertEqual(page.locator('#setnav .snavitem').all_text_contents(), ['显示', '维护', '账号'])
            self.assertEqual(page.locator('#set .pane').evaluate_all('els=>els.map(e=>e.dataset.pane)'), ['display', 'misc', 'accounts'])
            self.assertEqual(page.locator('#setnav .sgroup, #account-update-help').count(), 0)
            self.assertEqual(page.locator('#set .pane[data-pane="misc"] h3').all_text_contents(), ['已移出（分类）'])
            self.assertEqual(page.locator('#excsum, #exclist').count(), 2)
            page.set_viewport_size({'width': 1440, 'height': 900})
            if page.locator('#sidebarOpen').is_visible(): page.click('#sidebarOpen')
            page.click('#setopen'); page.click('#setnav [data-pane="misc"]')
            page.wait_for_selector('#exclist button[data-id="fixture-removed"]')
            page.click('#exclist button[data-id="fixture-removed"]')
            page.wait_for_function("!document.getElementById('set').classList.contains('on')")
            self.assertEqual(len(restored), 1)
            self.assertEqual({key: restored[0][key] for key in ['ids', 'tab', 'undo']},
                             {'ids': ['fixture-removed'], 'tab': 'hot', 'undo': True})
            page.evaluate("window.BRIDGE_ACCOUNT={managed:true,id:'legacy',managerPort:9,managerToken:'synthetic'};initAccounts()")
            self.assertEqual(page.locator('#account-panel h3').inner_text(), '账号')
            self.assertEqual(errors, [])
            print(str(len(checks))+' browser interaction checks passed', flush=True)
            browser.close()

    def test_legacy_page_upgrade_preserves_data_shell_and_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix='Bridge-sidebar-') as directory:
            path = Path(directory)/'Bridge.html'
            html = fixture_html(20).replace('<script>window.BRIDGE_AUTH="synthetic-offline";</script>',
                                           '<script src="bridge-auth.js"></script>').replace('offline-fixture', '2026-11-21 22:00')
            html = re.sub(r'<style\b[^>]*>.*?</style>', '<style>/* legacy layout */ body{color:red}</style>', html, count=1, flags=re.S)
            html = html.replace('<head>', '<head><meta name="sidebar-test" content="preserve">')
            path.write_text(html, encoding='utf-8')
            original = path.read_bytes()
            before = runtime_values(next(m[1] for m in SCRIPTS.finditer(html) if re.search(r'^const DATA\s*=', m[1], re.M)))
            dry = refresh(path)
            self.assertTrue(dry['would_change'])
            self.assertEqual(path.read_bytes(), original)
            result = refresh(path, write=True)
            updated = path.read_text(encoding='utf-8')
            self.assertTrue(result['written'])
            self.assertEqual(result['runtime_sha256_before'], result['runtime_sha256_after'])
            self.assertEqual(before, runtime_values(next(m[1] for m in SCRIPTS.finditer(updated) if re.search(r'^const DATA\s*=', m[1], re.M))))
            self.assertIn('<meta name="sidebar-test" content="preserve">', updated)
            self.assertIn('/* legacy layout */ body{color:red}', updated)
            self.assertIn('Floating library navigation', updated)
            self.assertIn('initLibrarySidebar', updated)
            self.assertIn('src="bridge-auth.js"', updated)
            self.assertIn('src="bridge-account.js"', updated)
            self.assertFalse(refresh(path, write=True)['written'])


if __name__ == '__main__':
    unittest.main()
