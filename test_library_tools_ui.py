"""Synthetic real-Edge interactions. Every HTTP request is fulfilled or aborted.
Run: venv/Scripts/python.exe -B test_library_tools_ui.py
No real manager, library, profile, generated page or test artifacts are written.
"""
import json
from pathlib import Path
import re
import unittest

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / 'assets/frontend'
ORIGIN = 'http://library.fixture.test/'


def fixture_html(removed=()):
    # Deliberately compose only actual base assets and this module, even before
    # the parent integrates it; never substitute a simplified frontend mock.
    html = (ASSETS / 'bridge.html').read_text('utf-8')
    css = '\n'.join((ASSETS / name).read_text('utf-8') for name in ['bridge.css', 'library-tools.css'])
    js = '\n'.join((ASSETS / name).read_text('utf-8') for name in ['accounts.js', 'bridge.js', 'library-tools.js'])
    html = html.replace('__BRIDGE_CSS__', css).replace('__BRIDGE_JS__', js)
    rows = [dict(aweme_id=str(100+i), desc=desc, author=author, author_uid=author,
                 duration_ms=duration, dur=15, url='https://www.douyin.com/video/'+str(100+i),
                 cover='', q='2026Q4', window='synthetic', kind='video')
            for i, (desc, author, duration) in enumerate([
                ('red blue 中文', 'Alice', 15000), ('blue red', 'Bob', 90000),
                ('red only', 'Alice', 600000), ('blue only', 'Eve', None)])]
    rows = [row for row in rows if row['aweme_id'] not in removed]
    data = {'fav': rows, 'like': rows[:2], 'hot': rows[:2], 'bin': rows[2:]}
    batches = {key: [dict(name='Batch '+str(i+1), q='2026Q4', part=i+1, parts=2,
                          count=len(value[i*2:i*2+2]), ids=[d['aweme_id'] for d in value[i*2:i*2+2]])
                     for i in range((len(value)+1)//2)] for key, value in data.items()}
    for key, value in {'__DATA__':data, '__BATCHES__':batches, '__CATS__':{'hot':{'label':'分类','terms':[]}}, '__PROTOCOL__':'fixture:no-op', '__BUILD__':0}.items():
        html = html.replace(key, json.dumps(value, ensure_ascii=False))
    html = html.replace('__FAVICON__','').replace('__MARK__','').replace('__SNAPSHOT__','synthetic')
    return html.replace('<script src="bridge-auth.js"></script>', '<script>window.BRIDGE_AUTH="synthetic";window.BRIDGE_ACCOUNT={id:"legacy",managerPort:9022,managerToken:"fixture-only"};</script>')


class LibraryToolsUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(channel='msedge', headless=True)
        cls.html = fixture_html()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width':1280,'height':900}, service_workers='block', accept_downloads=True)
        self.requests, self.errors, self.delayed = [], [], []
        self.offline = False
        self.paged = False
        self.rebuild_state, self.rebuild_account, self.rebuild_id = 'complete', 'legacy', 'fixture-rebuild'
        self.rebuild_polls, self.rebuild_fail, self.rebuild_requested = 0, False, False
        self.regenerate, self.removed, self.loads = False, [], 0
        self.status_account = 'legacy'
        self.context.route('**/*', self.route)
        self.page = self.context.new_page()
        self.page.on('pageerror', lambda error:self.errors.append(str(error)))
        self.page.goto(ORIGIN)
        self.page.locator('#library-tools > summary').click()

    def tearDown(self):
        self.assertEqual(self.errors, [], 'browser pageerror')
        self.context.close()

    def route(self, route):
        req = route.request
        if req.url == ORIGIN:
            self.loads += 1
            route.fulfill(status=200, content_type='text/html', body=fixture_html(self.removed) if self.regenerate and self.rebuild_requested else self.html)
            return
        if req.url.startswith('http://127.0.0.1:9022/'):
            if self.offline:
                route.abort(); return
            path = req.url.split(':9022',1)[1].split('?')[0]
            body = req.post_data_json if req.method == 'POST' else None
            self.requests.append((path, req.method, body, req.headers))
            if path == '/library/search':
                if body['q'] == 'slow':
                    self.delayed.append(route); return
                result = dict(ok=True, items=[dict(id='same', account='A' if body['account']=='all' else body['account'], account_name='Source A',desc=body['q'] or 'A item',author='Alice',url='javascript:alert(1)'),dict(id='same' if body['account']=='all' else 'other',account='B' if body['account']=='all' else body['account'],account_name='Source B',desc='B item')], total=2, backend='fixture-index')
                if self.paged:
                    result['items']=[dict(id=str(i),account='legacy',account_name='Synthetic',desc='Page item '+str(i)) for i in range(body['offset'],min(body['offset']+body['limit'],102))]
                    result['total']=102
            elif path == '/library/export':
                content = {'csv':'id,title\n100,synthetic\n','markdown':'# Synthetic library\n','html':'<!doctype html><html><meta charset="utf-8"><title>Synthetic</title><p>Standalone</p></html>'}[body['format']]
                result = dict(ok=True,content=content,filename='synthetic.'+{'csv':'csv','markdown':'md','html':'html'}[body['format']],mime={'csv':'text/csv','markdown':'text/markdown','html':'text/html'}[body['format']])
            elif path == '/library/bulk':
                self.removed = body['ids']
                result = dict(ok=True,rebuild_required=True)
            elif path == '/accounts/rebuild':
                self.rebuild_requested = True
                if self.rebuild_fail:
                    route.fulfill(status=409,content_type='application/json',body=json.dumps(dict(ok=False,error='local_busy'))); return
                result = dict(ok=True,task=dict(id='fixture-rebuild',account='legacy',kind='rebuild',state='running'))
            elif path == '/accounts':
                self.rebuild_polls += 1
                result = dict(ok=True,accounts=[],active='other-account',task=dict(id=self.rebuild_id,account=self.rebuild_account,kind='rebuild',state=self.rebuild_state))
            elif path == '/library/rules':
                result = dict(ok=True,rules=[dict(id='internal-rule-id',label='synthetic rule',account='legacy',account_name='演示账号',hits=3,unique_hits=2,internal=dict(secret='DO_NOT_RENDER'))],accounts=[dict(account='legacy',account_name='演示账号',matched=3,overlap_items=1)],overlaps=[dict(account='legacy',account_name='演示账号',left_label='synthetic rule',right_label='第二条规则',count=1)])
            elif path == '/maintenance/settings':
                result = dict(ok=True,account='legacy',enabled=True,daily_time='08:30',health_enabled=False)
            elif path == '/maintenance/status':
                self.assertTrue(req.url.endswith('?account=legacy'))
                result = dict(ok=True,health=dict(state='running',account=self.status_account,checked=2,total=5),error=None,accounts={'internal':'DO_NOT_RENDER'})
            elif path == '/maintenance/check':
                result = dict(ok=True,health=dict(state='running',account='legacy',checked=0,total=body['limit']))
            elif path == '/maintenance/cancel':
                result = dict(ok=True,account='legacy',health=dict(state='cancelling',account='legacy',checked=2,total=5))
            else:
                self.fail('Unexpected manager endpoint: '+req.url)
            route.fulfill(status=200,content_type='application/json',body=json.dumps(result)); return
        route.abort()

    def search(self, value):
        if not self.page.locator('#search').is_visible():
            self.page.locator('#searchBtn').click()
        self.page.locator('#search').fill(value)
        self.page.wait_for_timeout(300)

    def test_and_author_duration_batch_offline(self):
        self.search('blue red')
        expect(self.page.locator('#grid .card')).to_have_count(2)
        self.page.locator('#lt-author').fill('alice')
        expect(self.page.locator('#grid .card')).to_have_count(1)
        self.page.locator('#lt-duration').select_option('medium')
        expect(self.page.locator('#grid .card')).to_have_count(0)
        self.page.locator('#lt-reset').click()
        self.page.locator('#lt-batch').select_option('Batch 2')
        expect(self.page.locator('#grid .card')).to_have_count(2)
        self.page.locator('#lt-duration').select_option('unknown')
        expect(self.page.locator('#grid .card')).to_have_count(1)
        self.assertEqual(self.requests, [])

    def test_selection_shift_ctrl_clear_and_playback(self):
        self.search('')
        # Search across both batches so range selection spans three cards.
        self.page.locator('#lt-author').fill('a')
        self.page.locator('#lt-author').fill('')
        self.search('e')
        self.page.locator('#lt-select').click()
        cards = self.page.locator('#grid .card')
        cards.nth(0).click()
        cards.nth(2).click(modifiers=['Shift'])
        expect(self.page.locator('#lt-count')).to_have_text('已选 3 项')
        cards.nth(1).click(modifiers=['Control'])
        expect(self.page.locator('#lt-count')).to_have_text('已选 2 项')
        self.assertFalse(self.page.locator('#play').evaluate("e=>e.classList.contains('on')"))
        self.page.locator('#lt-clear').click()
        self.page.locator('#lt-visible').click()
        expect(self.page.locator('#lt-count')).to_have_text('已选 4 项')
        self.page.locator('#lt-select').click()
        cards.nth(0).locator('[data-action=play]').first.click()
        expect(self.page.locator('#play')).to_have_class(re.compile(r'\bon\b'))

    def test_confirmed_bulk_and_export_downloads(self):
        self.page.evaluate("window.fixtureReloads=[];window.chrome.webview={postMessage:value=>window.fixtureReloads.push(value)}")
        self.page.locator('#lt-visible').click()
        self.page.once('dialog',lambda dialog:dialog.dismiss())
        self.page.locator('[data-lt-action=recycle]').click()
        self.assertFalse(any(r[0]=='/library/bulk' for r in self.requests))
        for action in ['recycle','exclude','restore']:
            self.page.locator('#lt-visible').click()
            self.page.once('dialog',lambda dialog:dialog.accept())
            self.page.locator('[data-lt-action='+action+']').click()
            expect(self.page.locator('#lt-status')).to_contain_text('成功')
        self.page.locator('#lt-visible').click()
        for fmt in ['csv','markdown','html']:
            self.page.locator('#lt-format').select_option(fmt)
            with self.page.expect_download() as download:
                self.page.locator('#lt-export').click()
            content=Path(download.value.path()).read_text('utf-8')
            self.assertIn('synthetic' if fmt=='csv' else ('Standalone' if fmt=='html' else 'Synthetic'),content)
        bulk=[r[2] for r in self.requests if r[0]=='/library/bulk']
        self.assertEqual([r['action'] for r in bulk],['recycle','exclude','restore'])
        self.assertTrue(all(r['account']=='legacy' and r['confirm'] is True for r in bulk))
        rebuilds=[r[2] for r in self.requests if r[0]=='/accounts/rebuild']
        self.assertEqual(rebuilds,[dict(id='legacy')]*3)
        self.assertEqual(self.page.evaluate('window.fixtureReloads'),[dict(bridgeAccounts='reload')]*3)
        exports=[r[2] for r in self.requests if r[0]=='/library/export']
        self.assertTrue(all('ids' not in r and all(s['account']=='legacy' for s in r['selections']) for r in exports))
        self.assertFalse(any(r[0]=='/accounts/sync' for r in self.requests))
        self.assertTrue(all(r[3]['x-bridge-token']=='fixture-only' for r in self.requests))

    def test_all_accounts_source_labels_and_write_denial(self):
        self.page.locator('#lt-scope').select_option('all')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(2)
        expect(self.page.locator('#lt-results')).to_contain_text('来源：Source A')
        expect(self.page.locator('#lt-results')).to_contain_text('来源：Source B')
        self.assertFalse(self.page.locator('#lt-results a').first.get_attribute('href'))
        self.page.locator('#lt-visible').click()
        expect(self.page.locator('#lt-count')).to_have_text('已选 2 项')
        for selector in ['[data-lt-action=recycle]','[data-lt-action=exclude]','[data-lt-action=restore]','#lt-save','#lt-check']:
            expect(self.page.locator(selector)).to_be_disabled()
        self.assertFalse(any(r[0] in ['/library/bulk','/maintenance/check'] for r in self.requests))
        self.page.locator('#lt-scope').select_option('current')
        expect(self.page.locator('#lt-count')).to_have_text('已选 0 项')

    def test_exact_merged_export_preserves_source_selection(self):
        self.page.locator('#lt-scope').select_option('all')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(2)
        self.page.locator('#lt-visible').click()
        self.page.locator('#lt-results .lt-pick').nth(1).click()
        with self.page.expect_download():
            self.page.locator('#lt-export').click()
        payload=[r[2] for r in self.requests if r[0]=='/library/export'][-1]
        self.assertEqual(payload,dict(account='all',selections=[dict(account='A',id='same')],format='csv'))
        self.page.locator('#lt-results .lt-pick').nth(1).click()
        with self.page.expect_download():
            self.page.locator('#lt-export').click()
        payload=[r[2] for r in self.requests if r[0]=='/library/export'][-1]
        self.assertNotIn('ids',payload)
        self.assertEqual(payload['selections'],[dict(account='A',id='same'),dict(account='B',id='same')])

    def test_bulk_rebuild_reloads_generated_data_only_after_matching_completion(self):
        self.regenerate=True
        self.rebuild_state='running'
        self.page.locator('#lt-visible').click()
        self.page.once('dialog',lambda dialog:dialog.accept())
        self.page.locator('[data-lt-action=recycle]').click()
        expect(self.page.locator('#lt-status')).to_contain_text('等待本页账号')
        self.assertEqual(self.loads,1)
        self.assertEqual(self.page.evaluate('DATA.fav.length'),4)
        self.rebuild_state='complete'
        self.page.wait_for_function('DATA.fav.length===2')
        self.assertEqual(self.loads,2)
        self.assertEqual(self.page.evaluate('DATA.fav.map(d=>d.aweme_id)'),['102','103'])
        self.assertGreater(self.rebuild_polls,0)
        self.assertEqual([r[2] for r in self.requests if r[0]=='/accounts/rebuild'],[dict(id='legacy')])
        self.assertFalse(any(r[0]=='/accounts/sync' for r in self.requests))

    def test_bulk_rebuild_timeout_is_bounded_without_automatic_retry(self):
        self.rebuild_state='running'
        self.page.evaluate("const fixtureNow=Date.now;let fixtureTicks=0;Date.now=()=>fixtureNow()+(++fixtureTicks>3?180000:0)")
        self.page.locator('#lt-visible').click()
        self.page.once('dialog',lambda dialog:dialog.accept())
        self.page.locator('[data-lt-action=exclude]').click()
        expect(self.page.locator('#lt-status')).to_contain_text('等待本地页面重建超时')
        expect(self.page.locator('#lt-count')).to_have_text('已选 2 项')
        self.assertEqual(self.loads,1)
        self.assertEqual(len([r for r in self.requests if r[0]=='/library/bulk']),1)
        self.assertEqual(len([r for r in self.requests if r[0]=='/accounts/rebuild']),1)

    def test_missing_token_refuses_bulk_without_mutation_or_rebuild(self):
        self.page.locator('#lt-visible').click()
        self.page.evaluate('delete window.BRIDGE_ACCOUNT.managerToken')
        self.page.once('dialog',lambda dialog:dialog.accept())
        self.page.locator('[data-lt-action=recycle]').click()
        expect(self.page.locator('#lt-status')).to_contain_text('未配置')
        expect(self.page.locator('#lt-count')).to_have_text('已选 2 项')
        self.assertEqual(self.requests,[])

    def test_bulk_rebuild_failure_and_wrong_task_preserve_selection(self):
        self.page.locator('#lt-visible').click()
        for mode in ['busy','other-account','other-task','failed']:
            self.rebuild_fail=mode=='busy'
            self.rebuild_account='other-account' if mode=='other-account' else 'legacy'
            self.rebuild_id='other-task' if mode=='other-task' else 'fixture-rebuild'
            self.rebuild_state='failed' if mode=='failed' else 'complete'
            self.page.once('dialog',lambda dialog:dialog.accept())
            self.page.locator('[data-lt-action=recycle]').click()
            expect(self.page.locator('#lt-status')).to_contain_text('本地库修改已保存，但页面尚未更新')
            expect(self.page.locator('#lt-count')).to_have_text('已选 2 项')
            expect(self.page.locator('[data-lt-action=recycle]')).to_be_enabled()
            self.assertEqual(self.loads,1)
        self.assertEqual(len([r for r in self.requests if r[0]=='/library/bulk']),4)
        self.assertEqual(len([r for r in self.requests if r[0]=='/accounts/rebuild']),4)

    def test_maintenance_scoped_readable_cancellable_and_all_makes_no_calls(self):
        self.page.locator('#lt-maintenance > summary').click()
        expect(self.page.locator('#lt-maint-status')).to_have_text('健康检查：检查中 · 已检查 2 / 5 项')
        expect(self.page.locator('#lt-health')).not_to_be_checked()
        expect(self.page.locator('#lt-limit')).to_have_value('5')
        self.page.locator('#lt-check').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('已检查 0 / 5 项')
        self.page.locator('#lt-cancel').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('正在取消')
        self.assertEqual([r[2] for r in self.requests if r[0]=='/maintenance/cancel'],[dict(account='legacy')])
        for invalid in ['11','1.5','']:
            self.page.locator('#lt-limit').fill(invalid)
            self.page.locator('#lt-check').click()
            expect(self.page.locator('#lt-maint-status')).to_contain_text('1–10')
        before=len([r for r in self.requests if r[0].startswith('/maintenance/')])
        self.page.locator('#lt-scope').select_option('all')
        expect(self.page.locator('#lt-maint-status')).to_have_text('全部账号视图只读')
        self.page.locator('#lt-refresh').click()
        self.page.evaluate("document.getElementById('lt-cancel').onclick()")
        self.assertEqual(len([r for r in self.requests if r[0].startswith('/maintenance/')]),before)
        expect(self.page.locator('#lt-cancel')).to_be_disabled()

    def test_rules_are_chinese_allowlisted_and_maintenance_rejects_wrong_account(self):
        self.page.locator('#lt-rules > summary').click()
        expect(self.page.locator('#lt-rule-text')).to_contain_text('演示账号 [legacy] · 命中 3 项 · 独占 2 项')
        expect(self.page.locator('#lt-rule-text')).to_contain_text('多规则重叠 1 项')
        expect(self.page.locator('#lt-rule-text')).to_contain_text('synthetic rule / 第二条规则 · 重叠 1 项')
        text=self.page.locator('#lt-rule-text').inner_text()
        self.assertNotIn('DO_NOT_RENDER',text)
        self.assertNotIn('unique_hits',text)
        self.status_account='other-account'
        self.page.locator('#lt-maintenance > summary').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('收到其他账号')
        self.assertNotIn('DO_NOT_RENDER',self.page.locator('#lt-maint-status').inner_text())

    def test_stale_requests_and_offline_fallback(self):
        # Simulate a transport which ignores abort; the sequence guard must
        # independently reject a response arriving after the newer query.
        self.page.evaluate("""() => {const nativeFetch=window.fetch;window.fetch=(url,options={})=>{const {signal,...rest}=options;return nativeFetch(url,rest);};}""")
        self.search('slow')
        self.page.locator('#lt-indexed').check()
        self.page.wait_for_timeout(100)
        self.search('fresh')
        expect(self.page.locator('#lt-results')).to_contain_text('fresh')
        for route in self.delayed:
            try:route.fulfill(status=200,content_type='application/json',body=json.dumps(dict(ok=True,items=[dict(id='old',desc='STALE')],total=1)))
            except Exception:pass  # An aborted fetch may already have closed its route.
        self.page.wait_for_timeout(100)
        self.assertNotIn('STALE',self.page.locator('#lt-results').inner_text())
        self.offline=True
        self.search('red')
        expect(self.page.locator('#lt-status')).to_contain_text('回退')
        expect(self.page.locator('#grid .card')).to_have_count(3)
        self.page.locator('#lt-scope').select_option('all')
        expect(self.page.locator('#lt-status')).to_contain_text('全部账号视图不可用')
        expect(self.page.locator('#grid')).to_be_hidden()

    def test_keyboard_selection_and_native_controls(self):
        self.page.locator('#lt-select').click()
        pick=self.page.locator('#grid .lt-pick').first
        pick.click();expect(pick).to_be_checked()
        expect(self.page.locator('#lt-count')).to_have_text('已选 1 项')
        pick.click();expect(pick).not_to_be_checked()
        pick.focus();pick.press('Space')
        expect(self.page.locator('#lt-count')).to_have_text('已选 1 项')
        pick.press('Space')
        expect(self.page.locator('#lt-count')).to_have_text('已选 0 项')
        pick.press('Enter')
        expect(self.page.locator('#lt-count')).to_have_text('已选 1 项')
        self.assertFalse(self.page.locator('#play').evaluate("e=>e.classList.contains('on')"))
        # Select keys belong to the native select, never to base library hotkeys.
        before=self.page.evaluate('ST[tab].batch')
        self.page.locator('#lt-duration').focus()
        self.page.keyboard.press('ArrowDown')
        self.assertEqual(self.page.evaluate('ST[tab].batch'),before)

    def test_read_only_guards_cannot_be_bypassed_by_disabled_dom(self):
        self.page.locator('#lt-scope').select_option('all')
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(2)
        self.page.locator('#lt-visible').click()
        self.page.evaluate("""() => {
          document.querySelector('[data-lt-action=recycle]').onclick();
          document.getElementById('lt-save').onclick();
          document.getElementById('lt-check').onclick();
        }""")
        self.page.keyboard.press('o')
        self.page.keyboard.press('x')
        self.page.wait_for_timeout(100)
        self.assertFalse(self.page.locator('#play').evaluate("e=>e.classList.contains('on')"))
        self.assertFalse(any(r[1]=='POST' and r[0]!='/library/search' for r in self.requests))

    def test_failure_keeps_selection_and_missing_auth_is_local(self):
        self.page.locator('#lt-visible').click()
        self.offline=True
        self.page.once('dialog',lambda dialog:dialog.accept())
        self.page.locator('[data-lt-action=recycle]').click()
        expect(self.page.locator('#lt-status')).to_contain_text('失败')
        expect(self.page.locator('#lt-count')).to_have_text('已选 2 项')
        self.offline=False
        self.page.evaluate('delete window.BRIDGE_ACCOUNT.managerToken')
        before=len(self.requests)
        self.page.locator('#lt-indexed').check()
        expect(self.page.locator('#lt-status')).to_contain_text('未配置')
        expect(self.page.locator('#grid')).to_be_visible()
        self.assertEqual(len(self.requests),before)

    def test_playback_space_keeps_player_open_after_switch(self):
        # Real decoded, in-memory video; no media or resolver request escapes.
        self.page.evaluate("""async () => {
          const canvas=document.createElement('canvas');canvas.width=160;canvas.height=90;
          const draw=()=>{const g=canvas.getContext('2d');g.fillStyle='#777777';g.fillRect(0,0,160,90);};draw();
          const stream=canvas.captureStream(10),chunks=[];
          const recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'});
          recorder.ondataavailable=e=>chunks.push(e.data);
          const done=new Promise(resolve=>recorder.onstop=resolve);
          recorder.start();const timer=setInterval(draw,80);
          await new Promise(resolve=>setTimeout(resolve,1600));recorder.stop();await done;
          clearInterval(timer);stream.getTracks().forEach(track=>track.stop());
          const media=await new Promise(resolve=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.readAsDataURL(new Blob(chunks,{type:'video/webm'}));});
          ensurePreload=()=>{};clearPreload();_plog=()=>{};
          pingResolver=()=>Promise.resolve(true);resolverUp=true;
          resolveUrl=()=>Promise.resolve({ok:true,kind:'video',url:media});setMode('loop');
        }""")
        self.page.locator('#grid .card [data-action=play]').first.click()
        try:
            self.page.wait_for_function('curVideo() && curVideo().readyState>=2',timeout=8000)
        except Exception:
            self.fail('synthetic player not ready: '+json.dumps(self.page.evaluate("""() => ({playId,status:document.getElementById('plstat').textContent,video:curVideo() && {ready:curVideo().readyState,error:curVideo().error && curVideo().error.code,src:curVideo().src.slice(0,60)},frames:document.querySelectorAll('#play iframe').length})""")))
        self.page.evaluate('curVideo().pause()')
        self.page.locator('#plclose').focus()
        self.page.keyboard.press('Space')
        self.page.wait_for_function('!curVideo().paused')
        self.page.keyboard.press('Space')
        self.assertTrue(self.page.evaluate('curVideo().paused'))
        expect(self.page.locator('#play')).to_have_class(re.compile(r'\bon\b'))
        self.page.keyboard.press('ArrowRight')
        self.page.wait_for_function("playId==='101' && curVideo() && curVideo().readyState>=2")
        self.page.evaluate('curVideo().pause()')
        self.page.keyboard.press('Space')
        self.page.wait_for_function('!curVideo().paused')
        expect(self.page.locator('#play')).to_have_class(re.compile(r'\bon\b'))

    def test_indexed_pagination_selects_only_visible_and_clear_refreshes(self):
        self.paged=True
        self.search('red')
        self.page.locator('#lt-indexed').check()
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(100)
        self.page.locator('#lt-visible').click()
        expect(self.page.locator('#lt-count')).to_have_text('已选 100 项')
        self.page.locator('#lt-results').get_by_role('button',name='下一页',exact=True).click()
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(2)
        self.page.locator('#lt-visible').click()
        expect(self.page.locator('#lt-count')).to_have_text('已选 102 项')
        self.page.locator('#lt-results').get_by_role('button',name='上一页',exact=True).click()
        expect(self.page.locator('#lt-results .lt-result')).to_have_count(100)
        self.page.locator('#sclr').click()
        self.page.wait_for_timeout(300)
        searches=[r[2] for r in self.requests if r[0]=='/library/search']
        self.assertEqual(searches[-1]['q'],'')
        self.assertEqual([r['offset'] for r in searches[:3]],[0,100,0])

    def test_favorite_right_click_write_failure_keeps_card(self):
        card = self.page.locator('#grid .card[data-id="100"]')
        menu = self.page.locator('#lt-favorite-menu')
        self.offline = True
        card.click(button='right')
        expect(menu).to_be_visible()
        menu.click()
        expect(self.page.locator('#tmsg')).to_contain_text('未确认移出')
        expect(card).to_be_visible()
        self.assertFalse(self.rebuild_requested)

    def test_tools_use_grayscale_theme_and_responsive_focus(self):
        computed=self.page.locator('#library-tools').evaluate('e=>({color:getComputedStyle(e).color,background:getComputedStyle(e).backgroundColor})')
        for value in computed.values():
            channels=[int(x) for x in re.findall(r'\d+',value)[:3]]
            self.assertEqual(channels[0],channels[1]);self.assertEqual(channels[1],channels[2])
        # Default is explicitly dark; changing the emulated OS preference does
        # not override it. Exercise the production theme function directly.
        self.page.evaluate("applyTheme('light',false)")
        light=self.page.locator('#library-tools').evaluate('e=>getComputedStyle(e).backgroundColor')
        self.assertEqual(light,'rgb(255, 255, 255)')
        self.page.set_viewport_size(dict(width=390,height=844))
        self.assertTrue(self.page.locator('#library-tools').evaluate('e=>e.scrollWidth<=e.clientWidth+1'))
        self.page.locator('#lt-indexed').focus()
        expect(self.page.locator('#lt-indexed')).to_be_focused()

    def test_rules_maintenance_validation_and_responsive_ime(self):
        self.page.locator('#lt-rules > summary').click()
        expect(self.page.locator('#lt-rule-text')).to_contain_text('synthetic rule')
        self.page.locator('#lt-maintenance > summary').click()
        expect(self.page.locator('#lt-time')).to_have_value('08:30')
        self.page.locator('#lt-time').fill('10:15')
        self.page.locator('#lt-save').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('已提交')
        self.page.locator('#lt-limit').fill('0')
        self.page.locator('#lt-check').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('1–10')
        self.page.locator('#lt-limit').fill('5')
        self.page.locator('#lt-check').click()
        expect(self.page.locator('#lt-maint-status')).to_contain_text('已提交')
        checks=[r[2] for r in self.requests if r[0]=='/maintenance/check']
        self.assertEqual(checks,[dict(account='legacy',limit=5)])
        self.page.locator('#searchBtn').click()
        self.page.locator('#search').focus()
        cdp=self.context.new_cdp_session(self.page)
        cdp.send('Input.imeSetComposition',dict(text='zhong',selectionStart=5,selectionEnd=5))
        self.assertEqual(self.page.evaluate('ST[tab].q'),'')
        cdp.send('Input.insertText',dict(text='中文'))
        expect(self.page.locator('#grid .card')).to_have_count(1)
        expect(self.page.locator('#search')).to_be_focused()
        self.page.set_viewport_size(dict(width=390,height=844))
        self.assertTrue(self.page.locator('#library-tools').evaluate('e=>e.getBoundingClientRect().right<=innerWidth'))
        self.assertTrue(self.page.locator('#library-tools').evaluate('e=>e.scrollWidth<=e.clientWidth+1'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
