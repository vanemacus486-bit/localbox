"""Offline regressions for the real worker login state machine."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bridge_account_worker as worker
import douyin_session


USER = {'uid': '123', 'sec_uid': 'test-sec', 'nickname': '测试'}
ANONYMOUS = {'status_code': 0, 'user': None}


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now


class Locator:
    def __init__(self, page, kind):
        self.page, self.kind = page, kind
        self.first = self

    def is_visible(self):
        p = self.page
        p.check('visible')
        if self.kind == 'panel':
            return p.panel_visible()
        if self.kind == 'image':
            return p.panel_visible() and p.clock.now >= p.image_at
        if self.kind == 'button':
            return not p.panel_visible()
        return p.expired and p.panel_visible()

    def click(self, timeout):
        self.page.check('click')
        self.page.clicks += 1
        if self.page.click_timeout:
            raise worker.PlaywrightTimeoutError('click timed out')

    def evaluate(self, script, timeout):
        self.page.check('evaluate')
        assert 'img.complete' in script and 'img.naturalWidth > 0' in script
        return (self.page.clock.now >= self.page.loaded_at and
                self.page.complete and self.page.natural_width > 0)

    def get_by_text(self, text, exact):
        assert text in ('二维码已过期', '二维码已失效') and not exact
        return Locator(self.page, 'expiry')


class Page:
    def __init__(self, clock, data):
        self.clock, self.data = clock, data
        self.panel_at, self.image_at, self.loaded_at = 0, 0, 0
        self.complete, self.natural_width = True, 512
        self.hide_at = self.close_at = self.success_at = float('inf')
        self.hint_at = float('inf')
        self.close_during = 'wait'
        self.expired = self.click_timeout = False
        self.clicks = 0
        self.wait_states = []
        self.requests = []
        self.payload = None
        self.request = SimpleNamespace(get=self.get)

    def panel_visible(self):
        return self.panel_at <= self.clock.now < self.hide_at

    def check(self, operation):
        if self.clock.now >= self.close_at and self.close_during == operation:
            raise worker.TargetClosedError()

    def goto(self, url, **kwargs):
        self.check('goto')

    def is_closed(self):
        return self.clock.now >= self.close_at and self.close_during == 'closed'

    def locator(self, selector):
        assert selector in ('#login-panel-new', '#login-panel-new #douyin_login_comp_scan_code_qrcode img')
        return Locator(self, 'image' if selector.endswith(' img') else 'panel')

    def get_by_role(self, role, *, name, exact):
        assert (role, name, exact) == ('button', '登录', True)
        return Locator(self, 'button')

    def get(self, url, timeout, *, headers, max_redirects):
        assert url == worker.SELF_URL
        assert headers == {'Referer': 'https://www.douyin.com/', 'Accept': 'application/json'}
        assert max_redirects == 0
        self.check('request')
        self.requests.append((self.clock.now, timeout))
        payload = self.payload
        if payload is None:
            payload = {'status_code': 0, 'user': USER} if self.clock.now >= self.success_at else ANONYMOUS
        return SimpleNamespace(status=200, url=worker.SELF_URL, json=lambda: payload)

    def cookies(self, url):
        self.check('cookies')
        if self.clock.now >= min(self.hint_at, self.success_at):
            return [{'name': next(iter(douyin_session.LOGIN_COOKIES)), 'value': 'fake-session-value'}]
        return []

    def wait_for_timeout(self, milliseconds):
        path = self.data / 'login-progress.json'
        if path.exists():
            self.wait_states.append((self.clock.now, json.loads(path.read_text(encoding='utf-8'))['state']))
        self.clock.now += milliseconds / 1000
        self.check('wait')

    def close(self):
        pass


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.data = self.home / 'data'
        self.result = self.home / 'result.json'
        self.clock = Clock()
        self.page = Page(self.clock, self.data)
        self.sessions = []
        def enter(session):
            self.sessions.append((session.headless, session.profile))
            session.page = self.page
            session._ctx = self.page
            return session
        for obj, name, value in (
            (worker, 'DATA', self.data), (worker, 'PROFILE', self.home / 'existing-profile'),
            (worker, 'ACCOUNT', 'a' * 32), (worker, 'time', self.clock),
            (douyin_session.DouyinSession, '__enter__', enter),
        ):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_login(self, **kwargs):
        worker.login(self.result, **kwargs)

    def state(self):
        return json.loads((self.data / 'login-progress.json').read_text(encoding='utf-8'))['state']

    def test_unloaded_image_never_ready(self):
        self.page.loaded_at = float('inf')
        with self.assertRaisesRegex(worker.SessionExpired, '二维码未加载'):
            self.run_login(load_seconds=4)
        self.assertEqual(self.clock.now, 4)
        self.assertNotIn('waiting_scan', [state for _, state in self.page.wait_states])
        self.assertFalse(self.result.exists())

    def test_image_requires_complete_and_positive_width(self):
        for complete, width in ((False, 512), (True, 0)):
            with self.subTest(complete=complete, width=width):
                self.clock.now = 0
                self.page.wait_states.clear()
                self.page.complete, self.page.natural_width = complete, width
                with self.assertRaisesRegex(worker.SessionExpired, '二维码未加载'):
                    self.run_login(load_seconds=2)
                self.assertNotIn('waiting_scan', [s for _, s in self.page.wait_states])

    def test_cancel_identity_network_timeout_remains_bounded(self):
        self.page.hide_at = 2
        def get(url, timeout, *, headers, max_redirects):
            self.clock.now += timeout / 1000
            raise worker.PlaywrightTimeoutError('request timeout')
        self.page.request.get = get
        with self.assertRaisesRegex(worker.SessionExpired, '身份确认超时'):
            self.run_login()
        self.assertLessEqual(self.clock.now, 82.001)
        self.assertGreaterEqual(self.clock.now, 62)
        self.assertEqual(self.state(), 'failed')

    def test_official_delayed_panel_and_image(self):
        self.page.panel_at, self.page.image_at, self.page.loaded_at = 16, 16, 20
        self.page.success_at = 21
        self.run_login()
        waits = [(t, s) for t, s in self.page.wait_states if s == 'waiting_scan']
        self.assertTrue(waits)
        self.assertGreaterEqual(waits[0][0], 20)
        self.assertEqual(self.page.clicks, 1)
        self.assertEqual(self.state(), 'success')

    def test_missing_panel_loading_timeout(self):
        self.page.panel_at = float('inf')
        with self.assertRaisesRegex(worker.SessionExpired, '加载等待超时'):
            self.run_login(load_seconds=5)
        self.assertEqual(self.clock.now, 5)
        self.assertEqual(self.state(), 'failed')

    def test_scan_timeout_has_separate_budget_and_no_false_expiry(self):
        self.page.loaded_at = 20
        with self.assertRaises(worker.SessionExpired) as caught:
            self.run_login(seconds=240)
        self.assertEqual(self.clock.now, 260)
        self.assertIn('等待扫码登录超时', str(caught.exception))
        self.assertNotIn('过期', str(caught.exception))

    def test_panel_hide_rechecks_identity_then_reports_unconfirmed_not_cancelled(self):
        self.page.hide_at = 2
        with self.assertRaisesRegex(worker.SessionExpired, '身份确认超时'):
            self.run_login()
        self.assertEqual(self.clock.now, 62)
        self.assertGreaterEqual(len(self.page.requests), 2)
        self.assertTrue(all(timeout <= 20000 for _, timeout in self.page.requests))
        self.assertEqual(self.state(), 'failed')

    def test_delayed_identity_after_panel_hide_without_hint(self):
        self.page.hide_at = 2
        self.page.success_at = 6
        self.page.cookies = lambda url: []
        self.run_login()
        self.assertEqual(self.clock.now, 6)
        self.assertEqual(self.state(), 'success')

    def test_identity_without_hint_while_panel_remains_visible(self):
        self.page.success_at = 6
        self.page.cookies = lambda url: []
        self.run_login()
        self.assertTrue(self.page.panel_visible())
        self.assertLessEqual(self.clock.now, 10)
        self.assertEqual(self.state(), 'success')

    def test_hidden_panel_keeps_bounded_poll_intervals(self):
        self.page.hide_at = 2
        self.page.success_at = 6
        self.page.cookies = lambda url: []
        self.run_login()
        self.assertLess(len(self.page.wait_states), 20)

    def test_temporary_panel_hide_is_not_cancel(self):
        self.page.panel_visible = lambda: not 2 <= self.clock.now < 3
        self.page.success_at = 6
        self.run_login()
        self.assertEqual(self.state(), 'success')

    def test_identity_success_after_panel_disappears(self):
        self.page.hide_at = 2
        original = self.page.request.get
        def get(url, timeout, *, headers, max_redirects):
            if self.clock.now >= 3:
                return SimpleNamespace(status=200, url=worker.SELF_URL, json=lambda: {'status_code': 0, 'user': USER})
            return original(url, timeout, headers=headers, max_redirects=max_redirects)
        self.page.request.get = get
        self.run_login()
        self.assertEqual(self.clock.now, 3)
        self.assertEqual(self.state(), 'success')

    def test_window_close_races_are_cancelled(self):
        for operation in ('closed', 'wait', 'cookies', 'visible', 'evaluate', 'request', 'goto', 'click'):
            with self.subTest(operation=operation):
                self.clock.now = 0
                self.page.close_at = 0 if operation in ('goto', 'click') else 1
                self.page.close_during = operation
                self.page.hint_at = 0
                self.page.loaded_at = 10
                self.page.panel_at = 100 if operation == 'click' else 0
                with self.assertRaisesRegex(worker.Cancelled, '已取消登录'):
                    self.run_login(load_seconds=5)
                self.assertLessEqual(self.clock.now, 1)
                self.assertFalse(self.result.exists())

    def test_anonymous_cookie_hint_cannot_authenticate(self):
        self.page.hint_at = 0
        with self.assertRaisesRegex(worker.SessionExpired, '等待扫码登录超时'):
            self.run_login(seconds=3)
        self.assertTrue(self.page.requests)
        self.assertFalse(self.result.exists())

    def test_success_saves_staged_result_only(self):
        self.page.success_at = 2
        self.run_login()
        saved = json.loads(self.result.read_text(encoding='utf-8'))
        self.assertEqual(saved, dict(USER, staged_profile=True))
        self.assertEqual(self.sessions, [(False, self.home / '.login-profile')])
        self.assertFalse((self.home / 'existing-profile').exists())
        self.assertEqual(self.state(), 'success')

    def test_click_timeout_still_waits_for_official_panel(self):
        self.page.click_timeout = True
        self.page.panel_at, self.page.loaded_at, self.page.success_at = 16, 20, 21
        self.run_login()
        self.assertEqual(self.state(), 'success')

    def test_expiry_requires_official_message(self):
        self.page.expired = True
        with self.assertRaisesRegex(worker.SessionExpired, '官方提示二维码已过期'):
            self.run_login()
        self.assertEqual(self.clock.now, 0)

    def test_identity_rejects_invalid_json_shapes(self):
        session = SimpleNamespace(page=self.page)
        for payload in ([], None, 'invalid', {'status_code': 1, 'user': None}, {'status_code': 0},
                        {'status_code': 0, 'user': []}, {'status_code': 0, 'user': 'invalid'},
                        {'status_code': 0, 'user': {}}):
            with self.subTest(payload=payload):
                self.page.request.get = lambda *a, **k: SimpleNamespace(status=200, url=worker.SELF_URL, json=lambda: payload)
                with self.assertRaises(RuntimeError) as error:
                    worker.identity(session)
                self.assertNotIsInstance(error.exception, worker.SessionExpired)

    def test_identity_requires_an_explicit_anonymous_response_to_expire(self):
        self.page.request.get = lambda *a, **k: SimpleNamespace(
            status=200, url=worker.SELF_URL, json=lambda: {'status_code': 0, 'user': None})
        with self.assertRaises(worker.SessionExpired):
            worker.identity(SimpleNamespace(page=self.page))

    def test_template_rejects_invalid_payload_and_user(self):
        from curl_cffi import requests
        template = {'url': 'https://www.douyin.com/aweme/v1/web/aweme/listcollection/', 'cookie': 'fake'}
        for payload in ([], None, {'status_code': 0, 'user': None},
                        {'status_code': 0, 'user': []}, {'status_code': 0, 'user': 'invalid'}):
            with self.subTest(payload=payload), patch.object(requests, 'get', return_value=SimpleNamespace(
                    status_code=200, url=worker.SELF_URL, json=lambda: payload)):
                with self.assertRaisesRegex(worker.SessionExpired, '格式异常'):
                    worker.verify_template(template, USER)

    def test_legacy_valid_profile_preserved(self):
        profile = self.home / 'existing-profile'
        profile.mkdir()
        self.page.success_at = 0
        with patch.object(worker, 'ACCOUNT', 'legacy'):
            self.run_login()
        self.assertEqual(self.sessions[0][0], True)
        self.assertEqual(json.loads(self.result.read_text(encoding='utf-8')), dict(USER, legacy_profile_verified=True))
        self.assertFalse((self.home / '.login-profile').exists())

    def test_unknown_legacy_library_not_claimed(self):
        from bridge_accounts import Registry
        with patch.object(worker, 'ACCOUNT', 'legacy'), patch.object(Registry, 'account', return_value={'identity': None}):
            with self.assertRaisesRegex(worker.SessionExpired, '旧库已保留'):
                self.run_login()
        self.assertFalse(self.sessions)
        self.assertFalse(self.result.exists())

    def test_main_sanitizes_browser_error_details(self):
        def goto(*args, **kwargs):
            raise worker.PlaywrightError('request failed: secret-challenge-fixture')
        self.page.goto = goto
        with patch.object(worker.sys, 'argv', ['worker', 'login', '--result', str(self.result)]):
            self.assertEqual(worker.main(), 1)
        error = json.loads((self.data / 'login-error.json').read_text(encoding='utf-8'))
        self.assertEqual(error['error'], 'login_failed')
        self.assertNotIn('secret-challenge-fixture', error['message'])

    def test_main_writes_cancelled_error_from_real_login(self):
        self.page.close_at = 1
        with patch.object(worker.sys, 'argv', ['worker', 'login', '--result', str(self.result)]):
            self.assertEqual(worker.main(), 1)
        error = json.loads((self.data / 'login-error.json').read_text(encoding='utf-8'))
        self.assertEqual(error['error'], 'cancelled')
        self.assertIn('已取消登录', error['message'])
        self.assertNotIn('TargetClosed', error['message'])


if __name__ == '__main__':
    unittest.main()
