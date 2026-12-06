"""Read-only comments: normalization, validation, signing and HTTP boundary tests."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

import bridge_comments as comments


RAW = {"status_code": 0, "cursor": 20, "has_more": 1, "total": 50,
       "comments": [{"cid": "123", "text": "<script>alert(1)</script>",
                     "user": {"nickname": "测试", "cookie": "must-not-return"},
                     "digg_count": 3, "reply_comment_total": 2, "create_time": 1700000000}]}


class CommentsTests(unittest.TestCase):
    def test_normalized_allowlist_and_safe_text(self):
        with patch.object(comments, '_request', return_value=RAW):
            value = comments.page('456')
        self.assertEqual(value['comments'][0]['text'], '<script>alert(1)</script>')
        self.assertEqual(value['comments'][0]['author'], '测试')
        self.assertNotIn('must-not-return', json.dumps(value))
        self.assertEqual(value['cursor'], '20')

    def test_invalid_input_never_requests(self):
        with patch.object(comments, '_request') as request:
            for args in [('bad',), ('1', '-1'), ('1', '1.0'), ('1', '0', '0'),
                         ('1', '0', '51'), ('1', '0', '20', '../'),
                         ('1', '9223372036854775808'), ('1', '0', 'True')]:
                with self.subTest(args=args), self.assertRaises(ValueError):
                    comments.page(*args)
            request.assert_not_called()

    def test_empty_terminal_page_and_empty_intermediate(self):
        for more, cursor in [(0, 0), (1, 20)]:
            with patch.object(comments, '_request', return_value={
                    'comments': [], 'cursor': cursor, 'has_more': more, 'status_code': 0}):
                value = comments.page('1')
            self.assertEqual(value['has_more'], bool(more))
            self.assertEqual(value['comments'], [])

    def test_partial_malformed_and_stalled_are_errors(self):
        cases = [{}, {'comments': [], 'has_more': 1, 'cursor': 0},
                 {'comments': [], 'has_more': 1, 'cursor': -1},
                 {'comments': [], 'has_more': '0', 'cursor': 0},
                 {'comments': None, 'has_more': 0, 'cursor': 0},
                 {'comments': [None], 'has_more': 0, 'cursor': 0},
                 {'comments': [{'cid': 'bad'}], 'has_more': 0, 'cursor': 0},
                 {'comments': [], 'has_more': 0, 'cursor': 0, 'status_code': 8}]
        for raw in cases:
            with self.subTest(raw=raw), patch.object(comments, '_request', return_value=raw):
                with self.assertRaises(comments.CommentsError): comments.page('1')

    def test_request_uses_existing_auth_and_reply_protocol(self):
        import bridge_play
        import douyin_like_http as library
        # Synthetic auth; constructing the existing Auth does not read account files.
        auth = library.Auth('UIFID=synthetic; s_v_web_id=verify-test', webid='123')
        with patch.object(bridge_play, '_auth', return_value=(library, auth)), \
             patch.object(library, '_fetch', return_value=(RAW, None)) as fetch:
            comments.page('456', comment_id='123')
        from urllib.parse import parse_qs, urlsplit
        fetched_auth, url, headers = fetch.call_args.args
        self.assertIs(fetched_auth, auth)
        self.assertEqual(urlsplit(url).path, '/aweme/v1/web/comment/list/reply/')
        q = parse_qs(urlsplit(url).query)
        self.assertEqual(q['item_id'], ['456'])
        self.assertEqual(q['comment_id'], ['123'])
        self.assertNotIn('uifid', q)
        self.assertIn('a_bogus', q)
        self.assertEqual({k.lower(): v for k,v in headers.items()}['referer'], 'https://www.douyin.com/video/456')

    def test_errors_never_expose_upstream_details(self):
        import bridge_play
        import douyin_like_http as library
        auth = library.Auth('test=synthetic')
        for response in [(None, Exception('cookie=secret')), Exception('signed-url-secret')]:
            with patch.object(bridge_play, '_auth', return_value=(library, auth)), \
                 patch.object(library, '_fetch', **({'side_effect': response} if isinstance(response, Exception) else {'return_value': response})):
                with self.assertRaises(comments.CommentsError) as caught: comments.page('456')
            self.assertNotIn('secret', str(caught.exception))

    def test_http_authorization_validation_and_reply_route(self):
        import play_resolve
        server = play_resolve.BridgeHTTPServer(('127.0.0.1', 0), play_resolve.Handler, token='synthetic-comment-token')
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        http = build_opener(ProxyHandler({}))
        base = f'http://127.0.0.1:{server.server_port}'
        def get(path, token='synthetic-comment-token'):
            request = Request(base+path, headers={'X-Bridge-Token': token})
            try:
                with http.open(request, timeout=5) as response: return response.status, json.load(response)
            except HTTPError as error:
                with error: return error.code, json.load(error)
        try:
            with patch.object(comments, '_request', return_value=RAW) as fetch:
                self.assertEqual(get('/comments?aweme_id=456', token='wrong')[0], 401)
                fetch.assert_not_called()
                for route in ['/comments?aweme_id=../', '/comments/replies?aweme_id=1',
                              '/comments?aweme_id=1&count=90', '/comments?aweme_id=1&aweme_id=2',
                              '/comments?aweme_id=1&comment_id=2']:
                    self.assertEqual(get(route)[0], 400)
                fetch.assert_not_called()
                code, out = get('/comments/replies?aweme_id=456&comment_id=123')
                self.assertEqual(code, 200); self.assertTrue(out['ok'])
                self.assertEqual(fetch.call_args.args, ('456', 0, 20, '123'))
        finally:
            server.shutdown(); server.server_close(); thread.join(5)

    def test_legacy_refresh_and_cache_inputs_include_comments(self):
        from test_frontend_optimizations import fixture_html
        from refresh_bridge_page import refresh, runtime_values, SCRIPTS
        html = fixture_html(2).replace('<script>window.BRIDGE_AUTH="synthetic-offline";</script>',
                                    '<script src="bridge-auth.js"></script>')
        html = html.replace('frontend-optimizations-synthetic', '2026-11-25 12:00')
        # Simulate an old shell: it has no comments markup or named stylesheet.
        html = html.replace('id="bridgeStyles"', 'data-legacy="preserve"')
        with tempfile.TemporaryDirectory(prefix='Bridge-comments-refresh-') as directory:
            page = Path(directory)/'Bridge.html'; page.write_text(html, encoding='utf-8')
            first = refresh(page, write=True)
            self.assertEqual(first['runtime_sha256_before'], first['runtime_sha256_after'])
            self.assertIn('data-legacy="preserve"', page.read_text(encoding='utf-8'))
            self.assertIn('function initComments()', page.read_text(encoding='utf-8'))
            self.assertFalse(refresh(page, write=True)['written'])
        import bridge_accounts
        from bridge_accounts import Registry, prepare_page
        # Actual prepare_page path, with all account/capability writes isolated.
        with tempfile.TemporaryDirectory(prefix='Bridge-comments-prepare-') as directory:
            home = Path(directory); (home/'.browser-profile').mkdir()
            (home/'douyin_data').mkdir(); page = home/'douyin_data/Bridge.html'
            page.write_text(html, encoding='utf-8')
            registry = Registry(home)
            prepare_page(registry)
            cache = json.loads((home/'douyin_data/.bridge-page-cache.json').read_text(encoding='utf-8'))
            self.assertIn('assets/frontend/comments.js', cache['sources'])
            self.assertIn('assets/frontend/comments.css', cache['sources'])
            first_bytes = page.read_bytes()
            prepare_page(registry)
            self.assertEqual(first_bytes, page.read_bytes())


if __name__ == '__main__':
    unittest.main(verbosity=2)
