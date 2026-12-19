"""Offline advanced-search regressions in Microsoft Edge with synthetic library data."""
import unittest

from playwright.sync_api import sync_playwright

from bridge_frontend import load_template
from bridge_security import render_page
from test_hot_reload import SHELL, batches, payload, rows

ORIGIN = "http://library-search.fixture.test/"


def search_rows():
    entries = rows(620)
    for entry in entries:
        number = int(entry['aweme_id'])
        entry.update(desc='Alpha sample', author='Beta', author_uid='b1',
                     duration_ms=65000, publish='2025-12-01 10:00')
        if number % 2 == 0:
            entry.update(desc='Alpha Beta sample')
        if number % 7 == 0:
            entry.update(author='Beta spam', author_uid='b2')
        if number % 11 == 0:
            entry.update(publish='2024-01-01')
        if number % 13 == 0:
            entry.update(duration_ms=6000)
    entries[0].update(desc='Alpha İ A+B [x] <img src=x onerror=alert(1)> & "q"')
    entries[2].update(author_uid='b3')  # 同名作者
    return entries


def fixture():
    p = payload(7, search_rows(), rows(3, 1001))
    p['cats']['other'] = dict(label='其他分类', hint='', count=1)
    for key, start in [('hot', 2001), ('other', 3001)]:
        p['data'][key] = [dict(rows(1, start)[0], desc='Alpha Beta')]
        p['batches'][key] = batches(p['data'][key])
    return p


class LibrarySearchEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(channel='msedge', headless=True, args=['--no-first-run'])
        cls.addClassCleanup(cls.browser.close)
        p = fixture()
        template = load_template().replace('<script src="bridge-auth.js"></script>',
                                           '<script>window.BRIDGE_AUTH="fixture";</script>')
        cls.html = render_page(template, data=p['data'], batches=p['batches'], cats=p['cats'],
                               protocol='fixture:no-op', build=p['build'], snapshot=p['snapshot'],
                               favicon='', mark='', shell=SHELL)

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 900}, service_workers='block')
        self.addCleanup(self.context.close)
        self.errors, self.writes = [], []

        def route(request):
            if request.request.method not in ('GET', 'HEAD', 'OPTIONS'):
                self.writes.append(request.request.method)
            if request.request.url == ORIGIN:
                request.fulfill(status=200, content_type='text/html; charset=utf-8', body=self.html)
            else:
                request.abort()

        self.context.route('**/*', route)
        self.page = self.context.new_page()
        self.page.set_default_timeout(5000)
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.goto(ORIGIN)
        self.search = self.page.locator('#search')
        self.menu = self.page.locator('#durationMenu')
        self.panel = self.page.locator('#librarySearchPanel')

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.assertEqual(self.writes, [])

    def query(self, text):
        self.search.fill(text)
        self.search.press('Enter')

    def open_filters(self):
        if not self.menu.evaluate('el => el.open'):
            self.menu.locator('summary').click()
        self.panel.wait_for(state='visible')

    def field(self, name):
        return self.panel.locator(f'[data-field="{name}"]')

    def matches(self):
        return self.page.evaluate('playList().map(row => row.aweme_id)')

    def test_large_author_lookup_and_sorted_playback(self):
        self.page.evaluate('''() => {
          DATA.fav = DATA.fav.map((d,i) => ({...d,author_uid:String(i+1000), author:'测试作者'+i, digg:i}));
        }''')
        self.open_filters()
        lookup = self.panel.get_by_label('查找作者名或 UID')
        self.assertEqual(self.field('author').locator('option').count(), 101)
        self.panel.get_by_label('下一组作者').click()
        self.assertEqual(self.field('author').locator('option').nth(1).get_attribute('value'), 'uid:1100')
        lookup.fill('1619')
        self.field('author').select_option('uid:1619')
        self.assertEqual(self.matches(), ['620'])
        self.panel.locator('[data-reset]').click()
        self.assertEqual(lookup.input_value(), '')
        self.query('alpha')
        self.open_filters()
        for order, column, descending in [('newest','publish',True),('oldest','publish',False),('likes','digg',True),('duration','duration_ms',True)]:
            self.field('order').select_option(order)
            actual = self.page.evaluate('col=>playList().map(r=>r[col])',column)
            self.assertEqual(len(actual),620)
            self.assertEqual(actual,sorted(actual,reverse=descending))
            self.assertEqual(self.page.locator('#grid .card').first.get_attribute('data-id'), self.matches()[0])

    def test_words_exclusion_highlights_and_history(self):
        self.query('ALPHA beta -spam')
        self.assertEqual(len(self.matches()), 532)
        self.assertEqual(self.page.locator('#grid [data-id="1"] mark').all_text_contents(), ['Alpha', 'Beta'])
        query = 'A+B [x] <img beta i'
        self.query(query)
        self.assertEqual(self.matches(), ['1'])
        self.assertEqual(self.page.locator('#grid .desc mark').all_text_contents(), ['İ', 'A+B', '[x]', '<img'])
        self.assertEqual(self.page.locator('#grid .desc img').count(), 0)
        self.assertIn('& "q"', self.page.locator('#grid .desc').inner_text())
        self.open_filters()
        self.panel.get_by_role('button', name='ALPHA beta -spam').click()
        self.assertEqual(self.search.input_value(), 'ALPHA beta -spam')
        self.assertTrue(self.search.evaluate('el => el === document.activeElement'))
        self.open_filters()
        self.panel.get_by_role('button', name='清空', exact=True).click()
        self.assertFalse(self.panel.get_by_role('list', name='最近搜索').is_visible())
        self.page.reload()
        self.open_filters()
        self.assertFalse(self.panel.get_by_role('list', name='最近搜索').is_visible())

    def test_intersection_relevance_full_queue_and_watch_updates(self):
        self.query('alpha beta')
        self.open_filters()
        self.field('order').select_option('relevance')
        self.assertEqual(self.matches()[:4], ['2', '4', '6', '8'])
        self.assertEqual(self.page.locator('#grid .card').count(), 300)
        self.assertTrue(self.page.evaluate('''() => {
          const all = playList(); setMode('seq');
          return nextForPlay(all[299].aweme_id).id === all[300].aweme_id
            && prevForPlay(all[300].aweme_id).id === all[299].aweme_id;
        }'''))
        self.field('author').select_option('uid:b3')
        self.assertEqual(self.matches(), ['3'])
        self.field('author').select_option('')
        self.field('year').select_option('2025')
        self.field('exclude').fill('spam')
        self.field('exclude').press('Enter')
        self.panel.locator('#durationFilter [data-duration="medium"]').click()
        expected = [str(i) for i in range(1, 621) if all(i % n for n in (7, 11, 13))]
        self.assertCountEqual(self.matches(), expected)
        self.assertEqual(self.page.evaluate('ST.fav.spage'), 0)
        self.page.locator('#snext').click()
        self.assertEqual(self.page.locator('#grid .card').count(), len(expected) - 300)
        self.assertCountEqual(self.matches(), expected)
        self.open_filters()
        self.field('watched').select_option('unseen')
        self.page.evaluate("recordRecent('2')")
        self.assertNotIn('2', self.matches())
        self.field('watched').select_option('seen')
        self.assertEqual(self.matches(), ['2'])
        other = self.context.new_page()
        other.goto(ORIGIN)
        other.evaluate("recordRecent('4')")
        self.page.wait_for_function("playList().some(row => row.aweme_id === '4')")
        self.assertEqual(self.matches(), ['2', '4'])

    def test_tab_category_isolation_and_narrow_keyboard_focus(self):
        self.query('alpha beta')
        self.open_filters()
        self.field('author').select_option('uid:b3')
        self.field('year').focus()
        self.page.keyboard.press('3')
        self.assertEqual(self.page.evaluate('tab'), 'fav')
        self.page.keyboard.press('Escape')
        self.assertEqual(self.search.input_value(), 'alpha beta')
        self.assertTrue(self.menu.locator('summary').evaluate('el => el === document.activeElement'))
        self.page.locator('#sidebarCatsInner .cat-nav[data-cat-key="hot"]').click()
        self.query('beta alpha')
        self.assertEqual(self.matches(), ['2001'])
        self.page.locator('#catTabs [data-key="other"]').click()
        self.assertEqual(self.search.input_value(), '')
        self.query('alpha beta')
        self.assertEqual(self.matches(), ['3001'])
        self.page.locator('#tabs [data-tab="fav"]').click()
        self.assertEqual(self.matches(), ['3'])
        self.page.locator('#sidebarClose').click()
        self.page.set_viewport_size({'width': 320, 'height': 480})
        self.open_filters()
        box = self.panel.bounding_box()
        self.assertGreaterEqual(box['x'], 0)
        self.assertLessEqual(box['x'] + box['width'], 320)
        self.assertLessEqual(box['y'] + box['height'], 480)

    def test_following_rebuild_discards_stale_search_and_roam_entries(self):
        fresh = fixture()
        for item, uid, quarter, date in zip(fresh['data']['fav'][:3], ('a', 'b', 'c'),
                                             ('2026Q3', '2026Q2', '2026Q1'),
                                             ('2026-09-01', '2026-06-01', '2026-03-01')):
            item.update(author='Beta', author_uid=uid, q=quarter, publish=date)
        fresh['build'] = 8
        self.page.evaluate('''next => {
          following = new Set(['a', 'b', 'c']);
          applyPayload(next); setTab('follow');
        }''', fresh)
        self.query('alpha beta')
        self.assertEqual(self.matches(), ['1', '2', '3'])
        result = self.page.evaluate('''() => {
          const before = roamIndex()['2'];
          setMode('roam'); roamNextFor('2');
          following.delete('a'); updateFollowing();
          const after = roamIndex()['2'];
          const roam = nextForPlay('2').id;
          setMode('seq');
          return [before, after, roam, nextForPlay('2').id];
        }''')
        self.assertEqual(result, [1, 0, '3', '3'])
        self.assertEqual(self.matches(), ['2', '3'])

    def test_hot_update_preserves_nested_feed_anchor(self):
        self.page.evaluate('setBatch(3)')
        self.page.wait_for_function('''() => Date.now() > feedHold &&
          document.querySelector('#grid .bsec[data-b="3"] .card') &&
          document.querySelector('#grid .bsec[data-b="3"]').getAnimations().every(a => a.playState === 'finished')''')
        self.page.evaluate('''async () => {
          window.scrollBy(0, 140);
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        }''')
        before = self.page.evaluate('captureAnchor()')
        self.assertIsNotNone(before)
        fresh = fixture()
        plus = [dict(d, aweme_id=str(5000 + i)) for i, d in enumerate(search_rows()[:30])]
        fresh['data']['fav'] = plus + fresh['data']['fav']
        fresh['batches']['fav'] = batches(fresh['data']['fav'])
        fresh['build'] = 8
        self.page.evaluate('next => applyPayload(next)', fresh)
        self.page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        anchor = self.page.locator(f'#grid .bsec .card[data-id="{before["id"]}"]')
        self.assertAlmostEqual(before['top'], anchor.evaluate('el => el.getBoundingClientRect().top'), delta=2)
        self.assertEqual(self.page.evaluate('ST.fav.batch'), 4)

    def test_hot_update_remaps_filtered_page_and_return_batch(self):
        self.page.evaluate('setBatch(3)')
        self.query('alpha beta')
        self.page.locator('#snext').click()
        self.page.evaluate('window.scrollTo(0, 450)')
        before = self.page.evaluate('captureAnchor()')
        self.assertIsNotNone(before)
        fresh = fixture()
        plus = [dict(d, aweme_id=str(4000 + i)) for i, d in enumerate(search_rows()[:30])]
        fresh['data']['fav'] = plus + fresh['data']['fav']
        fresh['batches']['fav'] = batches(fresh['data']['fav'])
        fresh['build'] = 8
        self.page.evaluate('next => applyPayload(next)', fresh)
        self.page.wait_for_function('dataBuild === 8')
        self.page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        after = self.page.locator(f'#grid .card[data-id="{before["id"]}"]').evaluate('el => el.getBoundingClientRect().top')
        self.assertAlmostEqual(before['top'], after, delta=2)
        self.assertEqual(self.page.evaluate('ST.fav.spage'), 1)
        self.assertEqual(self.page.evaluate('ST.fav.batch'), 4)
        self.assertEqual(self.matches()[:2], ['4000', '4001'])
        self.assertEqual(len(self.matches()), 650)
        self.page.locator('#sclr').click()
        self.assertTrue(self.page.locator('#grid .bsec[data-b="4"]').count())
        self.assertEqual(self.page.evaluate('ST.fav.batch'), 4)


if __name__ == '__main__':
    unittest.main()
