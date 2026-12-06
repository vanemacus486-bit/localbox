"""Focused login/sync outcome regressions. Synthetic state only; no remote calls."""
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from bridge_accounts import Manager, atomic_json, read_json
import bridge_account_worker as worker
import test_account_login as login_fixtures
import test_account_feedback as feedback_fixtures


class IdentityBudgetTests(unittest.TestCase):
    setUp = login_fixtures.LoginTests.setUp
    run_login = login_fixtures.LoginTests.run_login
    state = login_fixtures.LoginTests.state

    def test_identity_request_can_take_longer_than_one_second(self):
        self.page.hide_at = 2
        original = self.page.get
        def slow_get(url, timeout, *, headers, max_redirects):
            if timeout < 2500:
                self.clock.now += timeout / 1000
                raise worker.PlaywrightTimeoutError('synthetic slow self profile')
            self.clock.now += 2.5
            self.page.success_at = self.clock.now
            return original(url, timeout, headers=headers, max_redirects=max_redirects)
        self.page.request.get = slow_get
        self.run_login()
        self.assertEqual(self.state(), 'success')
        self.assertTrue(self.result.exists())

    def test_panel_hidden_twenty_seconds_before_identity_is_not_cancelled(self):
        self.page.hide_at, self.page.success_at = 2, 22
        self.page.cookies = lambda url: []
        self.run_login()
        self.assertEqual(self.state(), 'success')


class OutcomeTests(unittest.TestCase):
    setUp = feedback_fixtures.FeedbackTests.setUp

    def login_manager(self, page_error=None, sync_error=None):
        manager = Manager(self.registry)
        manager.task = {'id': 'synthetic-login', 'kind': 'login', 'account': self.aid, 'state': 'running'}
        def launch(*args, **kwargs):
            atomic_json(self.data / '.private/login-result.json', self.user)
            return SimpleNamespace(wait=lambda: 0)
        def start_sync(kind, aid):
            if sync_error:
                raise sync_error
            # Exercise real start's state replacement, without launching a worker.
            with patch('bridge_accounts.threading.Thread'):
                return Manager.start(manager, kind, aid)
        with patch('bridge_accounts.subprocess.Popen', side_effect=launch), \
             patch('bridge_accounts.prepare_page', side_effect=page_error), \
             patch.object(manager, 'start', side_effect=start_sync):
            manager._run('login', self.aid)
        return manager

    def test_login_success_survives_auto_sync_and_manager_restart(self):
        manager = self.login_manager()
        self.assertEqual(manager.task['kind'], 'sync')
        self.assertEqual(manager.task.get('login_result', {}).get('state'), 'success')
        restored = Manager(self.registry)
        self.assertEqual(restored.status()['task']['login_result']['state'], 'success')
        self.assertIsNone(restored.thread)

    def test_page_build_failure_does_not_turn_verified_login_into_failure(self):
        manager = self.login_manager(OSError('synthetic page build failure'))
        self.assertEqual(manager.task['state'], 'complete')
        self.assertEqual(manager.task.get('code'), 'page_failed')
        self.assertIn('登录成功', manager.task['message'])
        self.assertEqual(self.registry.session(self.registry.account(self.aid))['state'], 'logged_in')
        self.assertEqual(Manager(self.registry).status()['task']['login_result']['state'], 'success')

    def test_sync_start_failure_preserves_login_and_is_reported_as_sync(self):
        manager = self.login_manager(sync_error=RuntimeError('synthetic thread failure'))
        task = Manager(self.registry).status()['task']
        self.assertEqual(task['kind'], 'sync')
        self.assertEqual(task['state'], 'failed')
        self.assertEqual(task['code'], 'sync_start_failed')
        self.assertEqual(task['login_result']['state'], 'success')

    def sync_case(self, failure_at, error, user=None):
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        with ExitStack() as stack:
            for obj, name, value in ((worker, 'DATA', self.data), (worker, 'ACCOUNT', self.aid)):
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch('bridge_accounts.Registry', return_value=self.registry))
            stack.enter_context(patch('douyin_session.DouyinSession', return_value=session))
            stack.enter_context(patch.object(worker, 'identity', return_value=user or self.user))
            stack.enter_context(patch('douyin_fav_http.load_template', return_value={'cookie': 'SYNTHETIC'}))
            verify = stack.enter_context(patch.object(worker, 'verify_template', side_effect=lambda t, u: t))
            crawl = stack.enter_context(patch.object(worker, 'crawl_all', return_value={'stop_reason': 'end'}))
            publish = stack.enter_context(patch.object(worker, 'publish', return_value=0))
            build = stack.enter_context(patch('subprocess.run'))
            {'template': verify, 'crawl': crawl, 'publish': publish, 'build': build}[failure_at].side_effect = error
            with self.assertRaises(type(error)):
                worker.sync()
            if user and user.get('sec_uid') != self.user['sec_uid']:
                verify.assert_not_called()
                crawl.assert_not_called()
                publish.assert_not_called()
                build.assert_not_called()
            return read_json(self.data / 'account-session.json'), read_json(self.data / 'account-sync.json')

    def test_sync_later_failures_preserve_browser_authentication_evidence(self):
        for phase, error in [('template', OSError('network')), ('template', worker.SessionExpired('wrong HTTP owner')),
                             ('crawl', OSError('network')), ('publish', OSError('disk')),
                             ('build', RuntimeError('build'))]:
            with self.subTest(phase=phase, error=type(error).__name__):
                session, sync = self.sync_case(phase, error)
                self.assertEqual(session['state'], 'logged_in')
                self.assertEqual(session['source'], 'browser_self')
                self.assertEqual(sync['state'], 'failed')

    def test_sync_rejects_same_uid_with_wrong_sec_uid_before_collection(self):
        session, sync = self.sync_case('crawl', worker.SessionExpired('should not collect'),
                                       self.user | {'sec_uid': 'other-owner'})
        self.assertNotEqual(session['state'], 'logged_in')
        self.assertEqual(sync['error'], 'session_expired')


if __name__ == '__main__':
    unittest.main()
