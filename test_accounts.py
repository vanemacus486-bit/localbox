"""Offline account boundary regression. All state lives in TemporaryDirectory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from bridge_accounts import Registry, Manager, atomic_json, operation_lock, prepare_page, read_json
from bridge_account_worker import crawl_all, Incomplete, validate_page, verify_template, SessionExpired


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='Bridge-accounts-test-')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.registry = Registry(self.home)
        self.a = 'a' * 32
        self.b = 'b' * 32

    def user(self, uid='101', name='测试账号 A'):
        return {'uid': uid, 'sec_uid': 'sec_' + uid, 'nickname': name}

    def test_empty_install_generates_runnable_guide_without_a_library(self):
        result = subprocess.run([sys.executable, 'bridge_accounts.py', 'prepare'], env=self.registry.env('legacy'), capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        html = (self.home / 'douyin_data/Bridge.html').read_text('utf-8')
        self.assertIn('account-guide-title', html)
        self.assertIn('bridge-account.js', html)
        self.assertEqual(self.registry.public()['accounts'], [])

    def test_empty_install_and_selection_survives_restart(self):
        self.assertEqual(self.registry.public()['accounts'], [])
        self.registry.register(self.a, self.user())
        self.registry.register(self.b, self.user('202', '测试账号 B'))
        self.registry.select(self.a)
        restarted = Registry(self.home)
        self.assertEqual(restarted.account()['id'], self.a)
        self.assertNotEqual(restarted.account(self.a)['port'], restarted.account(self.b)['port'])

    def test_existing_library_and_profile_are_retained_in_place(self):
        data = self.home / 'douyin_data'; data.mkdir()
        original = b'[{"aweme_id":"12345678"}]'
        (data / 'likes.json').write_bytes(original)
        profile = self.home / '.browser-profile'; profile.mkdir()
        (profile / 'fixture').write_text('legacy profile')
        self.assertEqual(self.registry.account()['id'], 'legacy')
        self.registry.register('legacy', self.user() | {'legacy_profile_verified': True})
        self.registry.register(self.a, self.user('202'))
        self.registry.select('legacy')
        self.assertEqual((data / 'likes.json').read_bytes(), original)
        self.assertEqual((profile / 'fixture').read_text(), 'legacy profile')

    def test_duplicate_identity_cannot_become_two_accounts(self):
        self.registry.register(self.a, self.user())
        result, duplicate = self.registry.register(self.b, self.user(name='changed nickname'))
        self.assertTrue(duplicate)
        self.assertEqual(result['id'], self.a)
        self.assertEqual(len(self.registry.load()['accounts']), 1)
        self.assertFalse(self.registry.base(self.b).exists())

    def test_reauthentication_cannot_replace_identity(self):
        self.registry.register(self.a, self.user())
        with self.assertRaisesRegex(ValueError, '不同'):
            self.registry.register(self.a, self.user('202'))
        self.assertEqual(self.registry.account()['identity'], '101')

    def test_unknown_legacy_cannot_bind_qr_but_can_add_isolated_account(self):
        (self.home / '.browser-profile').mkdir()
        for extra in ({}, {'staged_profile': True}, {'staged_profile': True, 'legacy_profile_verified': True}):
            with self.assertRaisesRegex(ValueError, '原有账号'):
                self.registry.register('legacy', self.user() | extra)
        self.assertFalse(self.registry.path.exists())
        self.registry.register(self.a, self.user())
        self.assertIsNone(self.registry.account('legacy')['identity'])
        self.assertEqual(self.registry.account(self.a)['identity'], '101')

    def test_failed_profile_replacement_preserves_profile_and_registry(self):
        self.registry.register(self.a, self.user())
        self.registry.register(self.b, self.user('202'))
        before = self.registry.path.read_bytes()
        base = self.registry.base(self.a)
        profile, stage = base / '.browser-profile', base / '.login-profile'
        profile.mkdir(parents=True)
        stage.mkdir()
        (profile / 'marker').write_text('original')
        (stage / 'marker').write_text('new login')
        rename = Path.rename
        def fail_stage(path, target):
            if path == stage:
                raise PermissionError('fixture: profile still locked')
            return rename(path, target)
        with patch.object(Path, 'rename', fail_stage):
            with self.assertRaises(PermissionError):
                self.registry.register(self.a, self.user() | {'staged_profile': True})
        self.assertEqual((profile / 'marker').read_text(), 'original')
        self.assertEqual((stage / 'marker').read_text(), 'new login')
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(list(base.glob('.browser-profile.saved-*')), [])

    def test_registry_write_failure_rolls_back_installed_profile(self):
        self.registry.register(self.a, self.user())
        before = self.registry.path.read_bytes()
        base = self.registry.base(self.a)
        profile, stage = base / '.browser-profile', base / '.login-profile'
        profile.mkdir(parents=True)
        stage.mkdir()
        (profile / 'marker').write_text('original')
        (stage / 'marker').write_text('new login')
        def fail_registry(path, value):
            if Path(path) != self.registry.path:
                return atomic_json(path, value)
            self.assertEqual((profile / 'marker').read_text(), 'new login')
            self.assertFalse(stage.exists())
            raise OSError('fixture: registry disk full')
        with patch('bridge_accounts.atomic_json', side_effect=fail_registry):
            with self.assertRaises(OSError):
                self.registry.register(self.a, self.user() | {'staged_profile': True})
        self.assertEqual((profile / 'marker').read_text(), 'original')
        self.assertEqual((stage / 'marker').read_text(), 'new login')
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_successful_profile_replacement_retains_old_backup(self):
        self.registry.register(self.a, self.user())
        base = self.registry.base(self.a)
        profile, stage = base / '.browser-profile', base / '.login-profile'
        profile.mkdir(parents=True)
        stage.mkdir()
        (profile / 'marker').write_text('original')
        (stage / 'marker').write_text('new login')
        account, duplicate = self.registry.register(self.a, self.user() | {'staged_profile': True})
        self.assertFalse(duplicate)
        self.assertEqual(account['id'], self.a)
        self.assertEqual((profile / 'marker').read_text(), 'new login')
        self.assertFalse(stage.exists())
        saved = list(base.glob('.browser-profile.saved-*'))
        self.assertEqual(len(saved), 1)
        self.assertEqual((saved[0] / 'marker').read_text(), 'original')

    def test_duplicate_login_never_installs_profile_or_changes_selection(self):
        self.registry.register(self.a, self.user())
        self.registry.register(self.b, self.user('202'))
        before = self.registry.path.read_bytes()
        duplicate_id = 'c' * 32
        stage = self.registry.base(duplicate_id) / '.login-profile'
        stage.mkdir(parents=True)
        (stage / 'marker').write_text('duplicate login')
        account, duplicate = self.registry.register(duplicate_id, self.user() | {'staged_profile': True})
        self.assertTrue(duplicate)
        self.assertEqual(account['id'], self.a)
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertTrue(stage.is_dir())
        self.assertFalse(stage.with_name('.browser-profile').exists())

    def test_os_lock_blocks_other_process_without_stale_lock(self):
        code = "from bridge_accounts import operation_lock; import sys\ntry:\n with operation_lock(sys.argv[1]): pass\nexcept RuntimeError: sys.exit(7)"
        with operation_lock(self.home):
            result = subprocess.run([sys.executable, '-c', code, str(self.home)], capture_output=True)
            self.assertEqual(result.returncode, 7, result.stderr)
        with operation_lock(self.home):
            pass

    def test_scoped_processes_never_read_other_account_paths(self):
        for aid, marker in [(self.a, 'A'), (self.b, 'B')]:
            base = self.registry.base(aid)
            (base / 'douyin_data').mkdir(parents=True)
            (base / 'douyin_data' / 'likes.json').write_text(json.dumps([marker]))
            (base / 'categories.json').write_text(marker)
        code = '''import json
from bridge_paths import DATA, PROFILE, CATEGORIES
import bridge_play, bridge_categories, bridge_exclude, bridge_progress, play_log, douyin_session
print(json.dumps({'rows':json.loads((DATA/'likes.json').read_text()),'cat':CATEGORIES.read_text(),'cache':len(bridge_play._cache),'profile':str(douyin_session.PROFILE),'recycle':str(bridge_play.RECYCLE),'exclude':str(bridge_exclude.EXCLUDE),'progress':str(bridge_progress.PROGRESS),'log':str(play_log.LOG)}))'''
        for aid, marker in [(self.a, 'A'), (self.b, 'B')]:
            result = subprocess.run([sys.executable, '-c', code], env=self.registry.env(aid), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            state = json.loads(result.stdout)
            self.assertEqual(state['rows'], [marker])
            self.assertEqual(state['cat'], marker)
            for key in ('profile', 'recycle', 'exclude', 'progress', 'log'):
                self.assertTrue(Path(state[key]).is_relative_to(self.registry.base(aid)))

    def test_empty_intermediate_pages_do_not_end_full_scan(self):
        calls = []
        pages = {'0': {'aweme_list': [{'aweme_id': '10000001'}], 'cursor': '10', 'has_more': 1},
                 '10': {'aweme_list': [], 'cursor': '20', 'has_more': 1},
                 '20': {'aweme_list': [{'aweme_id': '10000002'}], 'cursor': '0', 'has_more': 0}}
        def fetch(cursor):
            calls.append(cursor)
            return {'status_code': 0, **pages[cursor]}
        result = crawl_all('favorites', fetch, self.home, lambda *a: None, delay=0)
        self.assertTrue(result['complete'])
        self.assertEqual(calls, ['0', '10', '20'])
        self.assertEqual(result['pages'], 3)
        self.assertEqual(result['count'], 2)

    def test_network_failure_resumes_exact_failed_page(self):
        progress = []
        def failing(cursor):
            if cursor == '10':
                raise OSError('fixture network failure')
            return {'status_code': 0, 'aweme_list': [], 'max_cursor': '10', 'has_more': 1}
        with self.assertRaises(OSError):
            crawl_all('likes', failing, self.home, lambda k, cp: progress.append(dict(cp)), delay=0)
        self.assertFalse(progress[-1]['complete'])
        calls = []
        def resumed(cursor):
            calls.append(cursor)
            return {'status_code': 0, 'aweme_list': [], 'max_cursor': '0', 'has_more': 0}
        result = crawl_all('likes', resumed, self.home, lambda *a: None, delay=0)
        self.assertEqual(calls, ['10'])
        self.assertTrue(result['complete'])
        self.assertEqual(result['pages'], 2)

    def test_missing_end_marker_stall_limit_and_cycle_are_incomplete(self):
        for payload in ({'status_code': 0, 'aweme_list': []},
                        {'status_code': 0, 'aweme_list': [], 'has_more': 1, 'cursor': '0'},
                        {'status_code': 9, 'aweme_list': [], 'has_more': 0},
                        {'status_code': 0, 'aweme_list': 'bad', 'has_more': 0}):
            with self.subTest(payload=payload), self.assertRaises(Incomplete):
                validate_page(payload, '0', 'cursor')
        with self.assertRaises(Incomplete):
            crawl_all('favorites', lambda c: {'status_code': 0, 'aweme_list': [], 'has_more': 1, 'cursor': '10' if c == '0' else '0'}, self.home, lambda *a: None, delay=0)

    def test_switch_blocked_while_account_a_task_is_running(self):
        self.registry.register(self.a, self.user())
        self.registry.register(self.b, self.user('202'))
        manager = Manager(self.registry)
        stop = threading.Event()
        manager.thread = threading.Thread(target=lambda: stop.wait(3))
        manager.thread.start()
        try:
            with self.assertRaisesRegex(RuntimeError, '尚未结束'):
                manager.activate(self.a)
            self.assertEqual(self.registry.account()['id'], self.b)
        finally:
            stop.set(); manager.thread.join()

    def test_old_page_upgrade_preserves_embedded_data_and_shell(self):
        from refresh_bridge_page import SCRIPTS, runtime_values
        data = self.home / 'douyin_data'; data.mkdir()
        values = {'DATA': {'likes': [{'aweme_id': '12345678', 'desc': '合成旧库'}], 'favorites': []},
                  'BATCH_META': {}, 'CAT_META': {}, 'PROTOCOL': 'bridge', 'BUILD': 'old-build'}
        script = '\n'.join('const %s=%s;' % (key, json.dumps(value, ensure_ascii=False)) for key, value in values.items())
        page = data / 'Bridge.html'
        page.write_text('<html><head><style>/* preserve-shell */</style></head><body>快照 2026-01-01 12:00<script src="bridge-auth.js"></script><script>\n' + script + '\n// obsolete runtime\n</script></body></html>', 'utf-8')
        before = runtime_values(script)
        with patch('bridge_accounts.subprocess.run', side_effect=AssertionError('must not rebuild library')):
            self.assertEqual(prepare_page(self.registry), page)
        html = page.read_text('utf-8')
        runtime = next(m[1] for m in SCRIPTS.finditer(html) if 'const DATA=' in m[1] or 'const DATA =' in m[1])
        self.assertEqual(runtime_values(runtime), before)
        self.assertIn('/* preserve-shell */', html)
        self.assertIn('account-guide-title', runtime)
        self.assertNotIn('obsolete runtime', runtime)
        self.assertEqual(html.count('src="bridge-account.js"'), 1)
        self.assertEqual(prepare_page(self.registry).read_text('utf-8'), html)

    def test_profile_journal_recovers_three_crash_boundaries(self):
        class Crash(BaseException):
            pass
        for boundary in ('backup', 'install', 'commit'):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as tmp:
                registry = Registry(tmp)
                registry.register(self.a, self.user())
                before = registry.path.read_bytes()
                base = registry.base(self.a)
                profile, stage = base / '.browser-profile', base / '.login-profile'
                profile.mkdir(parents=True); stage.mkdir()
                (profile / 'marker').write_text('old')
                (stage / 'marker').write_text('new')
                template = base / 'douyin_data/.private/fav_http_template.json'
                atomic_json(template, {'cookie': 'synthetic'})
                rename = Path.rename
                def interrupt_rename(path, target):
                    result = rename(path, target)
                    if (boundary == 'backup' and path == profile) or (boundary == 'install' and path == stage):
                        raise Crash()
                    return result
                def interrupt_commit(path, value):
                    atomic_json(path, value)
                    if boundary == 'commit' and Path(path) == registry.path:
                        raise Crash()
                with patch.object(Path, 'rename', interrupt_rename), patch('bridge_accounts.atomic_json', side_effect=interrupt_commit):
                    with self.assertRaises(Crash):
                        registry.register(self.a, self.user() | {'staged_profile': True})
                self.assertTrue((Path(tmp) / '.bridge-profile-transaction.json').exists())
                restarted = Registry(tmp)
                restarted.load()
                self.assertEqual((profile / 'marker').read_text(), 'new' if boundary == 'commit' else 'old')
                self.assertEqual(stage.exists(), boundary != 'commit')
                if boundary != 'commit':
                    self.assertEqual((stage / 'marker').read_text(), 'new')
                    self.assertEqual(registry.path.read_bytes(), before)
                    self.assertTrue(template.exists())
                else:
                    self.assertFalse(template.exists())
                    saved = list(base.glob('.browser-profile.saved-*'))
                    self.assertEqual((saved[0] / 'marker').read_text(), 'old')
                self.assertFalse((Path(tmp) / '.bridge-profile-transaction.json').exists())
                restarted.load()  # Recovery must be idempotent.

    def test_http_template_checks_exact_cookie_identity(self):
        from unittest.mock import Mock
        template = {'url': 'https://www.douyin.com/aweme/v1/web/aweme/listcollection/',
                    'cookie': 'sessionid=synthetic', 'headers': {'Cookie': 'wrong', 'Host': 'wrong', 'Referer': 'https://www.douyin.com/'}}
        for owner in (self.user(), self.user('202'), self.user() | {'sec_uid': 'wrong'}):
            response = Mock(status_code=200, url='https://www.douyin.com/aweme/v1/web/user/profile/self/')
            response.json.return_value = {'status_code': 0, 'user': owner}
            with self.subTest(owner=owner), patch('curl_cffi.requests.get', return_value=response) as get:
                if owner == self.user():
                    self.assertIs(verify_template(template, self.user()), template)
                else:
                    with self.assertRaises(SessionExpired):
                        verify_template(template, self.user())
                headers = get.call_args.kwargs['headers']
                self.assertEqual(headers['cookie'], template['cookie'])
                self.assertNotIn('Cookie', headers)
                self.assertNotIn('Host', headers)
                self.assertFalse(get.call_args.kwargs['allow_redirects'])
        with patch('curl_cffi.requests.get') as get:
            with self.assertRaises(SessionExpired):
                verify_template(template | {'url': 'https://example.invalid/'}, self.user())
            get.assert_not_called()

    def test_account_resolver_restarts_with_pinned_account_and_home(self):
        import socket
        self.registry.register(self.a, self.user())
        self.registry.register(self.b, self.user('202'))
        state = self.registry.load()
        for account in state['accounts']:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0)); account['port'] = sock.getsockname()[1]
        atomic_json(self.registry.path, state)
        manager = Manager(self.registry)
        self.addCleanup(manager.close)
        def ping(aid):
            port = self.registry.account(aid)['port']
            with urlopen('http://127.0.0.1:%s/ping' % port, timeout=2) as response:
                return json.load(response)
        manager.ensure_account_worker(self.a)
        first = manager.workers[self.a]
        self.assertEqual(ping(self.a)['account'], self.a)
        first.terminate(); first.wait(timeout=10)
        manager.ensure_account_worker(self.a)
        self.assertNotEqual(first.pid, manager.workers[self.a].pid)
        self.assertEqual(ping(self.a)['account'], self.a)
        self.assertEqual(ping(self.a)['home'], str(self.home))
        self.assertEqual(self.registry.account()['id'], self.b)
        self.assertNotIn(self.b, manager.workers)

    def test_rebuild_targets_only_requested_account_and_obeys_global_lock(self):
        self.registry.register(self.a, self.user())
        self.registry.register(self.b, self.user('202'))
        for aid, marker in ((self.a, 'A'), (self.b, 'B')):
            atomic_json(self.registry.base(aid) / 'douyin_data/likes.json', [{'aweme_id': '12345678', 'desc': marker}])
        bpage = self.registry.base(self.b) / 'douyin_data/Bridge.html'
        bpage.write_text('B library must stay unchanged')
        manager = Manager(self.registry)
        self.addCleanup(manager.close)
        manager.start('rebuild', self.a)
        manager.thread.join(timeout=30)
        self.assertEqual(manager.status()['task']['state'], 'complete', manager.status())
        self.assertTrue((self.registry.base(self.a) / 'douyin_data/Bridge.html').exists())
        self.assertEqual(bpage.read_text(), 'B library must stay unchanged')
        self.assertEqual(self.registry.account()['id'], self.b)
        apage = self.registry.base(self.a) / 'douyin_data/Bridge.html'
        before = apage.read_bytes()
        with operation_lock(self.home):
            manager.start('rebuild', self.a)
            manager.thread.join(timeout=5)
            self.assertEqual(manager.status()['task']['state'], 'failed')
            self.assertIn('已有', manager.status()['task']['message'])
        self.assertEqual(apage.read_bytes(), before)

    def test_http_authorization_and_account_list(self):
        from bridge_account_server import Handler
        from bridge_local_http import BoundedHTTPServer
        self.registry.register(self.a, self.user())
        server = BoundedHTTPServer(('127.0.0.1', 0), Handler, token='test-token')
        server.manager = Manager(self.registry)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = 'http://127.0.0.1:' + str(server.server_port)
        with self.assertRaises(HTTPError) as error:
            urlopen(base + '/accounts')
        self.assertEqual(error.exception.code, 401)
        with urlopen(Request(base + '/accounts', headers={'X-Bridge-Token': 'test-token'})) as r:
            state = json.load(r)
        self.assertEqual(state['active'], self.a)
        self.assertNotIn('sec_uid', json.dumps(state))
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(base + '/accounts/switch', data=b'{"id":"../../"}', headers={'X-Bridge-Token': 'test-token','Content-Type':'application/json'}))
        self.assertEqual(error.exception.code, 409)


if __name__ == '__main__':
    unittest.main(verbosity=2)
