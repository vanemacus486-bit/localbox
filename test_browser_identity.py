"""Header-aware identity regressions. Synthetic requests and temporary state only."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import bridge_account_worker as worker
from bridge_accounts import atomic_json
import test_account_login as fixtures


HEADERS = {'Referer': 'https://www.douyin.com/', 'Accept': 'application/json'}
USER = fixtures.USER
TEMPLATE = {'url': 'https://www.douyin.com/aweme/v1/web/aweme/listcollection/',
            'cookie': 'SYNTHETIC_ONLY', 'headers': {'rEfErEr': 'https://untrusted.invalid/',
            'aCcEpT': 'text/html', 'Host': 'untrusted.invalid', 'Cookie': 'wrong',
            'Authorization': 'wrong', 'User-Agent': 'synthetic-agent'}}


def header_response(url, *, headers=None, **kwargs):
    values = {key.lower(): value for key, value in (headers or {}).items()}
    authenticated = all(values.get(key.lower()) == value for key, value in HEADERS.items())
    payload = {'status_code': 0, 'user': USER if authenticated else None}
    return SimpleNamespace(url=url, status=200, status_code=200, json=lambda: payload)


class BrowserIdentityTests(unittest.TestCase):
    setUp = fixtures.LoginTests.setUp
    run_login = fixtures.LoginTests.run_login
    state = fixtures.LoginTests.state

    def check_http_session(self):
        self.clock.time = self.clock.monotonic
        atomic_json(self.data / 'fav_http_template.json', TEMPLATE)
        account = {'id': 'a' * 32, 'identity': USER['uid'], 'sec_uid': USER['sec_uid']}
        with patch('bridge_accounts.Registry', return_value=SimpleNamespace(account=lambda _: account)):
            worker.check_session()
        return json.loads((self.data / 'account-session.json').read_text(encoding='utf-8'))

    def test_browser_headers_regression(self):
        self.assertIsNone(header_response(worker.SELF_URL).json()['user'])
        get = Mock(side_effect=header_response)
        self.page.request.get = get
        self.assertEqual(worker.identity(SimpleNamespace(page=self.page), timeout=4321), USER)
        get.assert_called_once_with(worker.SELF_URL, headers=HEADERS, timeout=4321, max_redirects=0)

    def test_login_with_header_aware_request_reaches_success(self):
        self.page.request.get = header_response
        self.run_login()
        self.assertEqual(self.state(), 'success')
        self.assertEqual(json.loads(self.result.read_text(encoding='utf-8')), dict(USER, staged_profile=True))

    def test_verify_template_headers_regression(self):
        self.assertIsNone(header_response(worker.SELF_URL, headers=TEMPLATE['headers']).json()['user'])
        before = json.dumps(TEMPLATE, sort_keys=True)
        with patch('curl_cffi.requests.get', side_effect=header_response) as get:
            self.assertIs(worker.verify_template(TEMPLATE, USER), TEMPLATE)
        self.assertEqual(json.dumps(TEMPLATE, sort_keys=True), before)
        headers = get.call_args.kwargs['headers']
        self.assertEqual(headers, dict(HEADERS, cookie='SYNTHETIC_ONLY', **{'User-Agent': 'synthetic-agent'}))
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertEqual(get.call_args.kwargs['timeout'], 20)

    def test_check_session_headers_regression(self):
        self.assertIsNone(header_response(worker.SELF_URL, headers=TEMPLATE['headers']).json()['user'])
        with patch('curl_cffi.requests.get', side_effect=header_response) as get:
            self.assertEqual(self.check_http_session()['state'], 'logged_in')
        self.assertEqual(get.call_args.kwargs['headers'],
                         dict(HEADERS, cookie='SYNTHETIC_ONLY', **{'User-Agent': 'synthetic-agent'}))
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertEqual(get.call_args.kwargs['timeout'], 20)

    def test_browser_rejects_redirect_and_untrusted_response(self):
        for status, url in [(302, worker.SELF_URL), (200, 'https://untrusted.invalid/'),
                            (200, worker.SELF_URL.replace('www.douyin.com', 'www.douyin.com.evil')),
                            (200, worker.SELF_URL.replace('https:', 'http:')),
                            (200, worker.SELF_URL.replace('www.douyin.com', 'www.douyin.com:444')),
                            (200, worker.SELF_URL.replace('www.douyin.com', 'name@www.douyin.com')),
                            (200, worker.SELF_URL.replace('/self/', '/other/'))]:
            with self.subTest(status=status, url=url):
                response = header_response(url, headers=HEADERS)
                response.status = status
                self.page.request.get = Mock(return_value=response)
                with self.assertRaises((worker.SessionExpired, RuntimeError)):
                    worker.identity(SimpleNamespace(page=self.page))

    def test_strict_identity_in_all_three_paths(self):
        payloads = [{'status_code': value, 'user': USER} for value in (False, True, 0.0, '0', None, 1)]
        payloads += [{'status_code': 0, 'user': USER | {key: value}}
                     for key in ('uid', 'sec_uid') for value in (None, '', ' ', '0', 0, False, [], {})]
        payloads += [[], None, {'status_code': 0, 'author': USER}, {'status_code': 0, 'user': None}]
        for payload in payloads:
            with self.subTest(payload=payload):
                response = header_response(worker.SELF_URL, headers=HEADERS)
                response.json = lambda: payload
                self.page.request.get = Mock(return_value=response)
                with self.assertRaises(worker.SessionExpired):
                    worker.identity(SimpleNamespace(page=self.page))
                with patch('curl_cffi.requests.get', return_value=response):
                    with self.assertRaises(worker.SessionExpired):
                        worker.verify_template(TEMPLATE, USER)
                    self.assertNotEqual(self.check_http_session()['state'], 'logged_in')

    def test_http_rejects_redirect_untrusted_origin_and_wrong_owner(self):
        cases = [(302, worker.SELF_URL, USER), (200, 'https://untrusted.invalid/', USER),
                 (200, worker.SELF_URL, USER | {'uid': 'other'}),
                 (200, worker.SELF_URL, USER | {'sec_uid': 'other'})]
        for status, url, user in cases:
            with self.subTest(status=status, url=url, user=user):
                response = SimpleNamespace(status_code=status, url=url,
                                           json=lambda: {'status_code': 0, 'user': user})
                with patch('curl_cffi.requests.get', return_value=response):
                    with self.assertRaises(worker.SessionExpired):
                        worker.verify_template(TEMPLATE, USER)
                    self.assertNotEqual(self.check_http_session()['state'], 'logged_in')

    def test_untrusted_templates_never_send_cookie(self):
        for url in ('https://www.douyin.com.evil/aweme/v1/web/aweme/listcollection/',
                    TEMPLATE['url'].replace('https:', 'http:'),
                    TEMPLATE['url'].replace('www.douyin.com', 'www.douyin.com:444'),
                    TEMPLATE['url'].replace('www.douyin.com', 'user@www.douyin.com'),
                    TEMPLATE['url'].replace('www.douyin.com', 'www.douyin.com:invalid'),
                    'https://www.douyin.com/aweme/v1/web/user/profile/other/'):
            with self.subTest(url=url), patch('curl_cffi.requests.get') as get:
                with self.assertRaises(worker.SessionExpired):
                    worker.verify_template(TEMPLATE | {'url': url}, USER)
                with patch.dict(TEMPLATE, {'url': url}):
                    self.assertEqual(self.check_http_session()['state'], 'unknown')
                get.assert_not_called()

    def test_user_info_alias_and_numeric_uid_remain_supported(self):
        response = SimpleNamespace(status=200, status_code=200, url=worker.SELF_URL,
                                   json=lambda: {'status_code': 0, 'user_info': USER | {'uid': 123}})
        self.page.request.get = Mock(return_value=response)
        self.assertEqual(worker.identity(SimpleNamespace(page=self.page)), USER)
        with patch('curl_cffi.requests.get', return_value=response):
            self.assertIs(worker.verify_template(TEMPLATE, USER), TEMPLATE)
            self.assertEqual(self.check_http_session()['state'], 'logged_in')


if __name__ == '__main__':
    unittest.main(verbosity=2)
