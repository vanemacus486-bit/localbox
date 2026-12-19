"""User feedback regressions; all account data and credentials are synthetic."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bridge_accounts import Registry, Manager, atomic_json, read_json
import bridge_account_worker as worker


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='Bridge-feedback-')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.registry = Registry(self.home)
        self.aid = 'a' * 32
        self.user = {'uid': '101', 'sec_uid': 'sec_101', 'nickname': '合成账号'}
        self.registry.register(self.aid, self.user)
        self.data = self.registry.base(self.aid) / 'douyin_data'
        self.data.mkdir(parents=True, exist_ok=True)

    def test_progress_read_retries_transient_access_denied_and_preserves_errors(self):
        with patch.object(Path, 'read_text', side_effect=[PermissionError('sharing'), '{"state":"running"}']), \
             patch('bridge_accounts.time.sleep') as pause:
            self.assertEqual(read_json(self.data / 'progress.json'), {'state': 'running'})
            pause.assert_called_once_with(0.02)
        with patch.object(Path, 'read_text', side_effect=PermissionError('persistent')), \
             patch('bridge_accounts.time.sleep') as pause:
            with self.assertRaises(PermissionError):
                read_json(self.data / 'progress.json', {})
            self.assertEqual(pause.call_count, 3)
        with patch.object(Path, 'read_text', return_value='{invalid'), \
             patch('bridge_accounts.time.sleep') as pause:
            with self.assertRaises(json.JSONDecodeError):
                read_json(self.data / 'progress.json', {})
            pause.assert_not_called()

    def test_successful_login_publishes_minimal_session_evidence(self):
        manager = Manager(self.registry)
        manager.task = {'kind': 'login', 'account': self.aid, 'state': 'running'}
        def launch(*args, **kwargs):
            output = self.data / '.private' / 'login-result.json'
            atomic_json(output, self.user | {'cookie': 'MUST_NOT_PERSIST', 'token': 'MUST_NOT_PERSIST'})
            return SimpleNamespace(wait=lambda: 0)
        with patch('bridge_accounts.subprocess.Popen', side_effect=launch), \
             patch('bridge_accounts.prepare_page'), patch.object(manager, 'start'):
            manager._run('login', self.aid)
        saved = read_json(self.data / 'account-session.json')
        self.assertEqual(saved['state'], 'logged_in')
        self.assertEqual(saved['registered_identity'], self.user['uid'])
        self.assertEqual(saved['source'], 'browser_self')
        self.assertEqual(saved['message'], '扫码验证成功')
        self.assertEqual(set(saved), {'state', 'account', 'registered_identity', 'checked_at', 'source', 'nickname', 'message'})
        self.assertEqual(self.registry.session(self.registry.account(self.aid))['state'], 'logged_in')

    def test_duplicate_login_does_not_publish_session_evidence(self):
        pending = 'b' * 32
        manager = Manager(self.registry)
        manager.task = {'kind': 'login', 'account': pending, 'state': 'running'}
        data = self.registry.base(pending) / 'douyin_data'
        def launch(*args, **kwargs):
            atomic_json(data / '.private' / 'login-result.json', self.user)
            return SimpleNamespace(wait=lambda: 0)
        with patch('bridge_accounts.subprocess.Popen', side_effect=launch), patch.object(manager, 'start'):
            manager._run('login', pending)
        self.assertEqual(manager.task['state'], 'duplicate')
        self.assertFalse((data / 'account-session.json').exists())
        self.assertFalse((self.data / 'account-session.json').exists())

    def test_missing_template_message_does_not_claim_login_expired(self):
        with patch.object(worker, 'DATA', self.data), patch.object(worker, 'ACCOUNT', self.aid), \
             patch.object(worker, 'PROFILE', self.home / 'synthetic-profile'), \
             patch('bridge_accounts.Registry', return_value=self.registry):
            worker.check_session()
        self.assertIn('缺少可验证的 HTTP 会话模板', read_json(self.data / 'account-session.json')['message'])

    def test_sync_failure_refreshes_session_evidence(self):
        for error, expected in [(worker.SessionExpired('synthetic expiry'), 'expired'),
                                (OSError('synthetic network failure'), 'unknown')]:
            session = Mock()
            session.__enter__ = Mock(return_value=session)
            session.__exit__ = Mock(return_value=False)
            with self.subTest(expected=expected), patch.object(worker, 'DATA', self.data), \
                 patch.object(worker, 'ACCOUNT', self.aid), \
                 patch('bridge_accounts.Registry', return_value=self.registry), \
                 patch('douyin_session.DouyinSession', return_value=session), \
                 patch.object(worker, 'identity', side_effect=error):
                with self.assertRaises(type(error)):
                    worker.sync()
            self.assertEqual(self.registry.session(self.registry.account(self.aid))['state'], expected)

    def test_sync_initial_network_failure_preserves_recent_login_evidence(self):
        worker_session = Mock()
        worker_session.__enter__ = Mock(return_value=worker_session)
        worker_session.__exit__ = Mock(return_value=False)
        with patch.object(worker, 'DATA', self.data), patch.object(worker, 'ACCOUNT', self.aid), \
             patch('bridge_accounts.Registry', return_value=self.registry), \
             patch('douyin_session.DouyinSession', return_value=worker_session), \
             patch.object(worker, 'identity', side_effect=OSError('synthetic network')):
            worker.save_session(self.registry.account(self.aid), 'logged_in', user=self.user,
                                source='browser_self', message='扫码验证成功')
            before = (self.data / 'account-session.json').read_bytes()
            with self.assertRaises(OSError):
                worker.sync()
        self.assertEqual((self.data / 'account-session.json').read_bytes(), before)
        self.assertEqual(read_json(self.data / 'account-sync.json')['state'], 'failed')

    def test_registered_identity_is_not_current_login_evidence(self):
        public = self.registry.public()['accounts'][0]
        self.assertTrue(public['verified'])
        self.assertEqual(public['session']['state'], 'unknown')
        self.assertNotIn('identity', public)

    def test_session_check_distinguishes_login_expiry_and_network_failure(self):
        atomic_json(self.data / 'fav_http_template.json', {
            'url': 'https://www.douyin.com/aweme/v1/web/aweme/listcollection/',
            'cookie': 'SYNTHETIC_ONLY'})
        for payload, expected in [({'status_code': 0, 'user': self.user}, 'logged_in'),
                                  ({'status_code': 0, 'user': None}, 'expired'),
                                  ({'status_code': 0, 'user': self.user | {'uid': 'other'}}, 'unknown'),
                                  ([], 'unknown')]:
            response = SimpleNamespace(status_code=200, url=worker.SELF_URL, json=lambda: payload)
            with self.subTest(expected=expected), patch.object(worker, 'DATA', self.data), \
                 patch.object(worker, 'ACCOUNT', self.aid), \
                 patch('bridge_accounts.Registry', return_value=self.registry), \
                 patch('curl_cffi.requests.get', return_value=response):
                worker.check_session()
                self.assertEqual(self.registry.public()['accounts'][0]['session']['state'], expected)
        with patch.object(worker, 'DATA', self.data), patch.object(worker, 'ACCOUNT', self.aid), \
             patch('bridge_accounts.Registry', return_value=self.registry), \
             patch('curl_cffi.requests.get', side_effect=OSError('synthetic network error')):
            worker.check_session()
        self.assertEqual(self.registry.public()['accounts'][0]['session']['state'], 'unknown')

    def test_task_failure_survives_restart_for_unregistered_login(self):
        manager = Manager(self.registry)
        with patch.object(manager, '_run'):
            manager.start('login')
            manager.thread.join(timeout=2)
        pending = manager.task['account']
        atomic_json(self.registry.base(pending) / 'douyin_data' / 'login-error.json',
                    {'error': 'cancelled', 'message': '模拟：扫码窗口已关闭'})
        restored = Manager(self.registry).status()['task']
        self.assertEqual(restored['state'], 'cancelled')
        self.assertEqual(restored['account'], pending)
        self.assertIn('扫码窗口已关闭', restored['message'])
        self.assertEqual(len(self.registry.public()['accounts']), 1)

    def test_running_sync_restores_as_interrupted_without_starting_worker(self):
        manager = Manager(self.registry)
        with patch.object(manager, '_run'):
            manager.start('sync', self.aid, 'resume')
            manager.thread.join(timeout=2)
        restored = Manager(self.registry)
        self.assertEqual(restored.status()['task']['state'], 'failed')
        self.assertIn('中断', restored.status()['task']['message'])
        self.assertIsNone(restored.thread)

    def test_terminal_failure_message_survives_restart(self):
        manager = Manager(self.registry)
        with patch.object(manager, '_run'):
            manager.start('sync', self.aid)
            manager.thread.join(timeout=2)
        manager.task.update(state='failed', message='模拟：网络异常，进度保留')
        manager.status()
        self.assertEqual(Manager(self.registry).status()['task']['message'], '模拟：网络异常，进度保留')

    def test_rebuild_failure_and_recovery_do_not_reuse_stale_sync_message(self):
        atomic_json(self.data / 'account-sync.json',
                    {'state': 'failed', 'message': 'OLD SYNC FAILURE', 'error': 'session_expired'})
        manager = Manager(self.registry)
        manager.task = {'id': 'r1', 'kind': 'rebuild', 'account': self.aid, 'state': 'running'}
        with patch('bridge_accounts.subprocess.Popen',
                   return_value=SimpleNamespace(wait=lambda: 7)):
            manager._run('rebuild', self.aid)
        self.assertEqual(manager.task['state'], 'failed')
        self.assertNotIn('OLD SYNC FAILURE', manager.task['message'])
        self.assertEqual(manager.task['code'], 'failed')
        self.assertIn('重建', manager.task['message'])

        manager.task = {'id': 'r2', 'kind': 'rebuild', 'account': self.aid, 'state': 'running'}
        manager.status()  # persist a running rebuild marker
        restored = Manager(self.registry).status()['task']
        self.assertEqual(restored['state'], 'failed')
        self.assertEqual(restored['code'], 'interrupted')
        self.assertIn('中断', restored['message'])
        self.assertNotIn('OLD SYNC FAILURE', restored['message'])

    def test_sync_failure_writes_terminal_progress_channel(self):
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        with patch.object(worker, 'DATA', self.data), patch.object(worker, 'ACCOUNT', self.aid), \
             patch('bridge_accounts.Registry', return_value=self.registry), \
             patch('douyin_session.DouyinSession', return_value=session), \
             patch.object(worker, 'identity', side_effect=OSError('synthetic network')):
            with self.assertRaises(OSError):
                worker.sync()
        progress = read_json(self.data / 'progress.json')
        self.assertEqual((progress['account'], progress['stage'], progress['state']),
                         (self.aid, 5, 'failed'))

    def test_full_scan_restarts_failed_run_but_resume_keeps_cursor(self):
        for mode, expected in [('full', '0'), ('incremental', '0'), ('resume', '10')]:
            with self.subTest(mode=mode):
                run = '123'
                directory = self.data / 'account-sync-runs' / run
                atomic_json(self.data / 'account-sync.json', {'state': 'failed', 'run': run})
                atomic_json(directory / 'favorites-position.json', {'cursor': '10', 'pages': 1, 'count': 0, 'complete': False, 'visited': ['0']})
                checkpoint = (directory / 'favorites-position.json').read_bytes()
                calls = []
                session = Mock()
                session.__enter__ = Mock(return_value=session)
                session.__exit__ = Mock(return_value=False)
                def fetch(template, cursor):
                    calls.append(cursor)
                    return {'status_code': 0, 'aweme_list': [], 'cursor': '0', 'has_more': 0}
                with patch.object(worker, 'DATA', self.data), patch.object(worker, 'ACCOUNT', self.aid), \
                     patch('douyin_session.DouyinSession', return_value=session), \
                     patch.object(worker, 'identity', return_value=self.user), \
                     patch('bridge_accounts.Registry', return_value=self.registry), \
                     patch('douyin_fav_http.load_template', return_value={'cookie': 'SYNTHETIC_ONLY'}), \
                     patch.object(worker, 'verify_template', side_effect=lambda t, u: t), \
                     patch('douyin_fav_http.http_page', side_effect=fetch), \
                     patch('douyin_like_http.http_page', return_value={'status_code': 0, 'aweme_list': [], 'max_cursor': '0', 'has_more': 0}), \
                     patch('douyin_like_http._webid_from_template', return_value='fixture'), \
                     patch('douyin_like_http.Auth'), patch('subprocess.run'), \
                     patch.object(worker, 'publish', return_value=0):
                    # Favorites must issue a real new page request even after a failed run.
                    worker.sync(mode)
                self.assertEqual(calls, [expected])
                current = read_json(self.data / 'account-sync.json')['run']
                if mode == 'resume':
                    self.assertEqual(current, run)
                else:
                    self.assertNotEqual(current, run)
                    self.assertEqual((directory / 'favorites-position.json').read_bytes(), checkpoint)


if __name__ == '__main__':
    unittest.main()
