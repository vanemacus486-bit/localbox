"""Synthetic playback cache/state and actual appended frontend lifecycle tests.

No real account/media/network access; all persistence uses TemporaryDirectory.
Run: venv/Scripts/python.exe -B -m unittest -v test_playback_tools
"""
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

import bridge_play as bp
import bridge_playback_state as state

ROOT = Path(__file__).resolve().parent


class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        self.a, self.b = 'a' * 32, 'b' * 32
        self.manager = SimpleNamespace(registry=SimpleNamespace(
            account=lambda a: {'id': a} if a in (self.a, self.b, 'legacy') else None,
            base=lambda a: home / a))

    def call(self, method='GET', account=None, aid='100', **values):
        data = dict(account=account or self.a, id=aid, **values)
        if method == 'GET':
            from urllib.parse import urlencode
            return state.dispatch(self.manager, method, '/playback/state?' + urlencode(data))
        return state.dispatch(self.manager, method, '/playback/state', data)

    def test_read_only_empty_get(self):
        self.assertIsNone(self.call()[0]['state'])
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
        self.assertIsNone(state.dispatch(self.manager, 'GET', '/other'))

    def test_scope_restart_and_near_end(self):
        self.assertEqual(self.call('POST', position=22, duration=100)[1], 200)
        self.assertEqual(self.call()[0]['state']['position'], 22)
        self.assertIsNone(self.call(account=self.b)[0]['state'])
        self.assertIsNone(self.call(aid='101')[0]['state'])
        self.call('POST', position=98, duration=100)
        self.assertIsNone(self.call()[0]['state'])
        self.call('POST', position=3, duration=100)
        self.assertIsNone(self.call()[0]['state'])

    def test_validation_no_write(self):
        for p, d in [(float('nan'), 100), (10, float('inf')), (True, 10), ('20', 100), (-1, 100), (101, 100), (0, 0)]:
            self.assertEqual(self.call('POST', position=p, duration=d)[1], 400)
        for account in ('../outside', '', 'c' * 32):
            self.assertIn(state.dispatch(self.manager, 'GET', '/playback/state', {'account':account})[1], (400, 404))
        self.assertEqual(self.call('POST', aid='../bad', position=10, duration=100)[1], 400)
        self.assertEqual(state.dispatch(self.manager, 'GET', '/playback/state?account=legacy&id=1&id=2')[1], 400)
        self.assertEqual(self.call('DELETE')[1], 405)
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_expiration_corruption_and_bound(self):
        with patch.object(state, 'MAX_ENTRIES', 3):
            for i in range(6):
                self.call('POST', aid=str(i), position=20, duration=100)
            ledger = Path(self.manager.registry.base(self.a)) / 'douyin_data/playback-state.json'
            self.assertEqual(len(json.loads(ledger.read_text())['entries']), 3)
            before = ledger.read_bytes()
            with patch.object(state.time, 'time', return_value=time.time() + state.MAX_AGE + 1):
                self.assertIsNone(self.call(aid='5')[0]['state'])
            self.assertEqual(ledger.read_bytes(), before)
            ledger.write_text('{broken', encoding='utf-8')
            self.assertIsNone(self.call()[0]['state'])
            self.call('POST', position=20, duration=100)
            self.assertEqual(self.call()[0]['state']['position'], 20)

    def test_concurrent_atomic_writes(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda n: self.call('POST', aid=str(n), position=20, duration=100), range(40)))
        self.assertTrue(all(code == 200 for _, code in results))
        ledger = Path(self.manager.registry.base(self.a)) / 'douyin_data/playback-state.json'
        self.assertEqual(len(json.loads(ledger.read_text())['entries']), 40)
        self.assertEqual(list(ledger.parent.glob('*.tmp')), [])

    def test_unreadable_ledger_cannot_be_overwritten(self):
        self.call('POST', position=20, duration=100)
        with patch.object(Path, 'open', side_effect=PermissionError('synthetic inaccessible ledger')):
            self.assertEqual(self.call()[1], 503)
            self.assertEqual(self.call('POST', position=30, duration=100)[1], 503)
        self.assertEqual(self.call()[0]['state']['position'], 20)

    def test_unknown_account_and_malformed_ledger(self):
        self.assertEqual(self.call(account='c' * 32)[1], 404)
        self.call('POST', position=20, duration=100)
        ledger = Path(self.manager.registry.base(self.a)) / 'douyin_data/playback-state.json'
        for value in [[], {'version':1,'entries':[]}, {'version':1,'entries':{'100':None}},
                      {'version':1,'entries':{'100':{'position':20,'duration':100,'updated_at':time.time()+100}}}]:
            ledger.write_text(json.dumps(value), encoding='utf-8')
            self.assertIsNone(self.call()[0]['state'])
        ledger.write_bytes(b' ' * (state.MAX_BYTES + 1))
        self.assertIsNone(self.call()[0]['state'])

    def test_authenticated_manager_boundary(self):
        import http.client
        from bridge_local_http import BoundedHTTPServer
        from bridge_account_server import Handler
        server = BoundedHTTPServer(('127.0.0.1', 0), Handler, token='synthetic-capability')
        server.manager = self.manager
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        def request(method, authorized):
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            headers = {'Content-Type':'application/json'}
            if authorized: headers['X-Bridge-Token'] = 'synthetic-capability'
            path = '/playback/state?account=' + self.a + '&id=100'
            body = None
            if method == 'POST':
                path = '/playback/state'
                body = json.dumps(dict(account=self.a,id='100',position=20,duration=100))
            try:
                connection.request(method, path, body, headers)
                response = connection.getresponse(); code = response.status; response.read()
                return code
            finally: connection.close()
        try:
            self.assertEqual(request('POST', False), 401)
            self.assertEqual(request('GET', False), 401)
            self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
            self.assertEqual(request('GET', True), 200)
            self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
            self.assertEqual(request('POST', True), 200)
            self.assertEqual(self.call()[0]['state']['position'], 20)
        finally:
            server.shutdown(); server.server_close(); thread.join(3)

    def test_failed_replace_preserves_ledger(self):
        self.call('POST', position=20, duration=100)
        with patch.object(state.os, 'replace', side_effect=OSError('synthetic')):
            self.assertEqual(self.call('POST', position=30, duration=100)[1], 503)
        self.assertEqual(self.call()[0]['state']['position'], 20)
        self.assertEqual(list(Path(self.tmp.name).rglob('*.tmp')), [])


class CacheTests(unittest.TestCase):
    def setUp(self):
        with bp._cache_lock:
            bp._cache.clear()
        self.addCleanup(bp._cache.clear)

    def test_signed_ttl_and_nested_deadline(self):
        with patch.object(bp.time, 'time', return_value=1000), patch.object(bp.time, 'monotonic', return_value=50):
            value = {'url':'https://cdn.test/v?x-expires=1200', 'images':[{'live':{'url':'https://cdn.test/i?expires=1100'}}]}
            bp._cache_put(('1', 1080), value)
        self.assertEqual(value['cache_expires_at'], 1070)
        self.assertIsNotNone(bp._cache_get(('1',1080),119))
        self.assertIsNone(bp._cache_get(('1',1080),120))
        for raw in ('900', 'NaN', 'nope'):
            self.assertEqual(bp._link_ttl({'url':'https://cdn.test/v?x-expires='+raw}, 1000), 0)
        self.assertEqual(bp._link_ttl({'url':'https://cdn.test/plain'}, 1000), bp.CACHE_TTL)

    def test_cache_capacity_and_defensive_copy(self):
        with patch.object(bp, 'CACHE_CAPACITY', 3):
            for i in range(6): bp._cache_put((str(i),1080), {'url':'https://cdn.test/plain', 'nested':[]})
        self.assertEqual(len(bp._cache), 3)
        item = bp._cache_get(('5',1080), time.monotonic()); item['nested'].append('x')
        self.assertEqual(bp._cache_get(('5',1080), time.monotonic())['nested'], [])

    def test_failed_fresh_removes_old_signature(self):
        bp._cache_put(('1',1080), {'url':'https://cdn.test/old'})
        with patch.object(bp, '_auth', side_effect=RuntimeError('synthetic offline')):
            with self.assertRaises(RuntimeError): bp.resolve('1', use_cache=False)
        self.assertIsNone(bp._cache_get(('1',1080), time.monotonic()))

    def test_fresh_serializes_after_older_inflight_resolution(self):
        started, release = threading.Event(), threading.Event()
        def resolve(aid, gear, use_cache):
            if use_cache:
                started.set()
                if not release.wait(3): raise AssertionError('release missing')
                bp._cache_put((aid, gear), {'url':'https://cdn.test/old'})
            else:
                bp.invalidate(aid, gear)
                bp._cache_put((aid, gear), {'url':'https://cdn.test/new'})
        with patch.object(bp, '_resolve', side_effect=resolve), ThreadPoolExecutor(max_workers=2) as pool:
            old = pool.submit(bp.resolve, '1')
            self.assertTrue(started.wait(3))
            fresh = pool.submit(bp.resolve, '1', 1080, False)
            release.set(); old.result(3); fresh.result(3)
        self.assertEqual(bp._cache_get(('1',1080), time.monotonic())['url'], 'https://cdn.test/new')


class FrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        from diagnostics_ui_interactions_offline import fixture_html, ORIGIN
        from bridge_test_util import launch
        cls.origin = ORIGIN
        cls.pw = sync_playwright().start()
        cls.browser = launch(cls.pw)
        cls.html = fixture_html(5)
        source = (ROOT / 'assets/frontend/playback-tools.js').read_text(encoding='utf-8')
        # Parent may still be wiring assembly: append in the base runtime script.
        if source not in cls.html:
            end = cls.html.rfind('</script>')
            cls.html = cls.html[:end] + '\n' + source + '\n' + cls.html[end:]

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop()

    def setUp(self):
        self.context = self.browser.new_context(service_workers='block')
        self.held = []
        def route(r):
            if r.request.url == self.origin:
                r.fulfill(status=200, content_type='text/html', body=self.html)
            elif r.request.resource_type == 'media':
                self.held.append(r)  # pending synthetic URL, never dispatched to network
            else:
                r.abort()
        self.context.route('**/*', route)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.page.goto(self.origin, wait_until='load')
        self.page.evaluate(r'''() => {
          window.BRIDGE_ACCOUNT={managed:true,id:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',managerPort:9022,managerToken:'fixture'};
          window.__p={gets:[],posts:[],resolves:[]};
          window.fetch=(input,opt={})=>{
            const u=new URL(input,location.href);
            if(u.pathname==='/playback/state') {
              if(opt.method==='POST'){__p.posts.push(JSON.parse(opt.body));return Promise.resolve(new Response('{"ok":true}'));}
              return new Promise((resolve,reject)=>__p.gets.push({id:u.searchParams.get('id'),resolve:j=>resolve(new Response(JSON.stringify(j))),reject}));
            }
            if(u.pathname==='/resolve')return new Promise((resolve,reject)=>__p.resolves.push({id:u.searchParams.get('aweme_id'),fresh:u.searchParams.get('fresh'),resolve:j=>resolve(new Response(JSON.stringify(j))),reject}));
            return Promise.resolve(new Response('{}'));
          };
          setTab('like'); resolverUp=true;
          window.__open=()=>openPlay(DATA.like[0].aweme_id);
          window.__video=()=>{
            const v=document.querySelector('#play video.vp');
            let position=0;
            Object.defineProperties(v,{currentTime:{configurable:true,get:()=>position,set:p=>{position=p;}},duration:{configurable:true,get:()=>100}});
            v.dispatchEvent(new Event('loadedmetadata'));return v;
          };
          window.__answer=(i=0)=>{
            const r=__p.resolves[i];r.done=true;r.resolve({ok:true,id:r.id,kind:'video',url:'https://media.fixture.test/held.mp4',h:720});
          };
          window.__answerCurrent=()=>{const i=__p.resolves.findLastIndex(r=>r.id===playId&&!r.done);if(i>=0)__answer(i);};
          window.__resume=(i=0,p=25)=>{const r=__p.gets[i];r.resolve({ok:true,account:BRIDGE_ACCOUNT.id,id:r.id,state:{position:p,duration:100}});};
        }''')

    def tearDown(self):
        self.page.evaluate('closePlay()')
        for route in self.held:
            try:
                route.abort()
            except Exception:
                pass
        self.context.close()
        self.assertEqual(self.errors, [])

    def settle(self):
        self.page.evaluate('() => new Promise(r=>setTimeout(r,0))')

    def test_resume_and_save_actual_lifecycle(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('window.__v=__video();__resume()'); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 25)
        self.page.evaluate('__v.currentTime=40;__v.dispatchEvent(new Event("timeupdate"));__v.currentTime=42;__v.dispatchEvent(new Event("timeupdate"));__v.dispatchEvent(new Event("pause"))')
        self.settle()
        self.assertEqual(self.page.evaluate('__p.posts.map(p=>p.position)'), [40,42])
        self.page.evaluate('__v.currentTime=45;document.getElementById("plclose").click()'); self.settle()
        self.assertEqual(self.page.evaluate('__p.posts.at(-1).position'), 45)
        self.assertIsNone(self.page.evaluate('playId'))

    def test_late_resume_after_close_and_same_id_reopen(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('window.__old=__video();closePlay();__open();__answerCurrent()'); self.settle()
        self.page.evaluate('window.__new=__video();__resume(0,35)'); self.settle()
        self.assertEqual(self.page.evaluate('__new.currentTime'), 0)
        self.page.evaluate('__resume(1,55)'); self.settle()
        self.assertEqual(self.page.evaluate('__new.currentTime'), 55)

    def test_seek_and_near_end_do_not_resume(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('window.__v=__video();__v.currentTime=15;__v.dispatchEvent(new Event("timeupdate"));__resume()'); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 15)
        self.page.evaluate('closePlay();__open();__answerCurrent()'); self.settle()
        self.page.evaluate('window.__v=__video();__resume(1,98)'); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 0)

    def test_smoke_no_state_requests_or_writes(self):
        self.page.evaluate('window.__bridgeReadOnlySmoke=true;__open();__answer()'); self.settle()
        self.page.evaluate('const v=__video();v.currentTime=30;v.dispatchEvent(new Event("timeupdate"));closePlay()'); self.settle()
        self.assertEqual(self.page.evaluate('[__p.gets.length,__p.posts.length]'), [0,0])

    def test_offline_does_not_interrupt_playback(self):
        self.page.evaluate('__open();__p.gets[0].reject(Error("offline"));__answer()'); self.settle()
        self.assertTrue(self.page.evaluate('!!document.querySelector("#play video.vp")&&playBox.classList.contains("on")'))

    def test_retry_forces_fresh_and_continue_uses_native_queue(self):
        self.page.evaluate('__open();setBad("fixture failure",playId);document.querySelector("#plretry button").click()'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.at(-1).fresh'), '1')
        self.assertTrue(self.page.evaluate('document.getElementById("plstat").textContent.length>0'))
        self.page.evaluate('setBad("fixture failure",playId);document.querySelectorAll("#plretry button")[1].click()'); self.settle()
        self.assertEqual(self.page.evaluate('playId'), '300000001')

    def test_prefetch_bound_and_close_cancels_continuation(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        ids = self.page.evaluate('__p.resolves.map(r=>r.id)')
        self.assertEqual(ids, ['300000000','300000001','300000002'])
        self.page.evaluate('closePlay();__answer(2)'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.length'), 3)
        self.assertEqual(self.page.evaluate('document.querySelectorAll("#prebox video").length'), 0)

    def test_late_resume_after_account_change(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('window.__v=__video();BRIDGE_ACCOUNT.id="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";__resume()'); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 0)
        self.assertEqual(self.page.evaluate('__p.posts.length'), 0)

    def test_close_before_resume_does_not_write_zero(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('__video();document.getElementById("plclose").click();__resume()'); self.settle()
        self.assertIsNone(self.page.evaluate('playId'))
        self.assertEqual(self.page.evaluate('__p.posts.length'), 0)

    def test_resume_rechecks_actual_duration(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('''() => {
          window.__v=__video();Object.defineProperty(__v,'duration',{configurable:true,get:()=>20});__resume(0,25);
        }'''); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 0)

    def test_save_throttle_elapsed_and_ended_flush(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('''() => {
          window.__v=__video();const now=Date.now();Date.now=()=>now;
          __v.currentTime=10;__v.dispatchEvent(new Event('timeupdate'));
          __v.currentTime=15;__v.dispatchEvent(new Event('timeupdate'));
        }'''); self.settle()
        self.assertEqual(self.page.evaluate('__p.posts.map(p=>p.position)'), [10])
        self.page.evaluate('''() => {
          const now=Date.now();Date.now=()=>now+10001;
          __v.currentTime=30;__v.dispatchEvent(new Event('timeupdate'));
        }'''); self.settle()
        self.assertEqual(self.page.evaluate('__p.posts.map(p=>p.position)'), [10,30])
        self.page.evaluate('''() => {
          __v.currentTime=100;__v.dispatchEvent(new Event('ended'));
        }'''); self.settle()
        self.assertEqual(self.page.evaluate('__p.posts.at(-1).position'), 100)
        self.assertEqual(self.page.evaluate('playId'), '300000001')

    def test_pause_before_resume_is_not_overridden(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('window.__v=__video();__v.dispatchEvent(new Event("pause"));__resume()'); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 0)
        self.assertEqual(self.page.evaluate('__p.posts.length'), 0)

    def test_resume_waits_for_metadata(self):
        self.page.evaluate('__open();__resume()'); self.settle()
        self.page.evaluate('__answer()'); self.settle()
        self.page.evaluate('window.__v=__video()'); self.settle()
        self.assertEqual(self.page.evaluate('__v.currentTime'), 25)

    def test_stale_retry_and_continue_buttons_cannot_revive_close(self):
        self.page.evaluate('__open();setBad("fixture",playId);window.__buttons=[...document.querySelectorAll("#plretry button")];closePlay();__buttons.forEach(b=>b.click())'); self.settle()
        self.assertIsNone(self.page.evaluate('playId'))
        self.assertFalse(self.page.evaluate('playBox.classList.contains("on")'))
        self.assertEqual(self.page.evaluate('__p.resolves.length'), 1)

    def test_fresh_invalidates_pending_native_preload(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('window.__fresh=resolveUrl(DATA.like[1].aweme_id,true);__answer(1)'); self.settle()
        self.assertFalse(self.page.evaluate('!!preFwd'))
        self.page.evaluate('closePlay()')

    def test_expired_metadata_and_media_slot_are_not_reused(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('''() => {
          const r=__p.resolves[1];r.done=true;r.resolve({ok:true,kind:'video',url:'https://media.fixture.test/stale.mp4',cache_expires_at:Date.now()/1000-1});
        }'''); self.settle()
        self.assertIsNone(self.page.evaluate('takePreMain(DATA.like[1].aweme_id)'))
        self.page.evaluate('openPlay(DATA.like[1].aweme_id)'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.filter(r=>r.id==="300000001").length'), 2)

    def test_save_queue_orders_same_id_reopen_and_keeps_latest(self):
        self.page.evaluate('''() => {
          const old=fetch;window.__writes=[];
          window.fetch=(url,opt={})=>opt.method==='POST'&&String(url).includes('/playback/state')?new Promise(resolve=>{
            __p.posts.push(JSON.parse(opt.body));__writes.push(()=>resolve(new Response('{"ok":true}')));
          }):old(url,opt);
          __open();__answer();
        }'''); self.settle()
        self.page.evaluate('window.__v=__video();__v.currentTime=20;__v.dispatchEvent(new Event("timeupdate"));__v.currentTime=25;closePlay();__open();__answerCurrent()'); self.settle()
        self.page.evaluate('window.__v=__video();__v.currentTime=40;__v.dispatchEvent(new Event("timeupdate"));__writes[0]()'); self.settle()
        self.assertEqual(self.page.evaluate('__p.posts.map(p=>p.position)'), [20,40])
        self.page.evaluate('__writes[1]()'); self.settle()

    def test_same_item_fullscreen_retry_assigns_new_source(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('''() => {
          window.__v=__video();
          document.addEventListener('keydown',e=>{if(e.key==='z')window.__fs=__v.requestFullscreen();});
        }''')
        self.page.keyboard.press('z')
        self.page.evaluate('async()=>await window.__fs')
        self.assertTrue(self.page.evaluate('document.fullscreenElement===__v'))
        self.page.evaluate('setBad("fixture",playId);document.querySelector("#plretry button").click()'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.at(-1).fresh'), '1')
        self.page.evaluate('''() => {
          const r=__p.resolves.at(-1);r.done=true;r.resolve({ok:true,id:r.id,kind:'video',url:'https://media.fixture.test/renewed.mp4',h:720});
        }'''); self.settle()
        self.assertTrue(self.page.evaluate('document.fullscreenElement===__v&&document.querySelector("#play video.vp")===__v'))
        self.assertTrue(self.page.evaluate('__v.src.endsWith("/renewed.mp4")'))
        self.page.evaluate('document.exitFullscreen()')

    def test_repeated_preload_plan_does_not_spawn_extra_lookahead(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('for(let i=0;i<12;i++)ensurePreload(playId)'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.map(r=>r.id)'), ['300000000','300000001','300000002'])
        self.page.evaluate('__answer(2)'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.filter(r=>r.id==="300000003").length'), 1)

    def test_prefetch_third_and_metadata_reuse(self):
        self.page.evaluate('__open();__answer()'); self.settle()
        self.page.evaluate('__answer(1);__answer(2)'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.at(-1).id'), '300000003')
        self.page.evaluate('__answer(3)'); self.settle()
        self.page.evaluate('openPlay(DATA.like[2].aweme_id)'); self.settle()
        self.assertEqual(self.page.evaluate('__p.resolves.filter(r=>r.id==="300000002").length'), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
