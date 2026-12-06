"""Offline comments admission and resolver availability regressions."""
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

import bridge_comments as comments


PAGE = {'status_code': 0, 'comments': [], 'cursor': 0, 'has_more': 0}


class CommentsConcurrencyTests(unittest.TestCase):
    def test_four_shared_slots_busy_is_immediate_and_success_releases(self):
        entered = threading.Event()
        release = threading.Event()
        lock = threading.Lock()
        active = peak = 0

        def upstream(*args):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 4:
                    entered.set()
            try:
                if not release.wait(5):
                    raise TimeoutError('test upstream not released')
                return PAGE
            finally:
                with lock:
                    active -= 1

        with patch.object(comments, '_request', side_effect=upstream) as request:
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(comments.page, '456', comment_id='123' if i % 2 else '')
                           for i in range(4)]
                try:
                    self.assertTrue(entered.wait(3))
                    started = time.monotonic()
                    for i in range(12):
                        with self.assertRaises(comments.CommentsError) as caught:
                            comments.page('456', comment_id='123' if i % 2 else '')
                        self.assertEqual(caught.exception.kind, 'busy')
                        self.assertEqual(str(caught.exception), '评论请求繁忙，请稍后重试')
                    self.assertLess(time.monotonic() - started, .5)
                    self.assertEqual(request.call_count, 4)
                    # Admission must not hide invalid input behind busy.
                    with self.assertRaises(ValueError):
                        comments.page('../')
                finally:
                    release.set()
                self.assertTrue(all(f.result(timeout=3)['ok'] for f in futures))
                self.assertEqual(peak, 4)
                # A second full wave detects even one leaked permit.
                entered.clear()
                release.clear()
                futures = [pool.submit(comments.page, '456') for _ in range(4)]
                try:
                    self.assertTrue(entered.wait(3))
                finally:
                    release.set()
                self.assertTrue(all(f.result(timeout=3)['ok'] for f in futures))

    def test_finally_releases_on_transport_and_normalization_errors(self):
        for failure in [RuntimeError('synthetic transport'),
                        comments.CommentsError('net', 'synthetic failure'),
                        {}, {'comments': [None], 'cursor': 0, 'has_more': 0}]:
            with self.subTest(failure=failure):
                options = ({'side_effect': failure} if isinstance(failure, Exception)
                           else {'return_value': failure})
                with patch.object(comments, '_request', **options):
                    for _ in range(8):
                        with self.assertRaises((RuntimeError, comments.CommentsError)) as caught:
                            comments.page('456')
                        self.assertNotEqual(getattr(caught.exception, 'kind', ''), 'busy')
                permits = 0
                try:
                    while permits < 5 and comments._SLOTS.acquire(blocking=False):
                        permits += 1
                    self.assertEqual(permits, 4)
                finally:
                    for _ in range(permits):
                        comments._SLOTS.release()

    def test_http_saturation_preserves_resolve_and_route_safety(self):
        import bridge_play
        import play_log
        import play_resolve
        entered = threading.Barrier(5)
        release = threading.Event()

        def upstream(*args):
            entered.wait(timeout=5)
            if not release.wait(5):
                raise TimeoutError('test upstream not released')
            return PAGE

        server = play_resolve.BridgeHTTPServer(
            ('127.0.0.1', 0), play_resolve.Handler, token='synthetic-comments-backend')
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'

        def get(path, token='synthetic-comments-backend'):
            http = build_opener(ProxyHandler({}))
            request = Request(base + path, headers={'X-Bridge-Token': token})
            try:
                with http.open(request, timeout=3) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                with error:
                    return error.code, json.load(error)

        try:
            with patch.object(comments, '_request', side_effect=upstream) as fetch, \
                 patch.object(bridge_play, 'resolve', return_value={'ok': True, 'url': 'synthetic'}) as resolve, \
                 patch.object(play_resolve, 'log'), patch.object(play_log, 'plog'):
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures = [pool.submit(get, '/comments?aweme_id=456' if i % 2 else
                               '/comments/replies?aweme_id=456&comment_id=123') for i in range(4)]
                    try:
                        entered.wait(timeout=5)
                        started = time.monotonic()
                        for route in ['/comments?aweme_id=456',
                                      '/comments/replies?aweme_id=456&comment_id=123']:
                            code, body = get(route)
                            self.assertEqual(code, 200)
                            self.assertEqual(body, {'ok': False, 'err': 'busy',
                                                   'msg': '评论请求繁忙，请稍后重试'})
                        self.assertEqual(get('/resolve?aweme_id=456')[1]['ok'], True)
                        self.assertLess(time.monotonic() - started, 1)
                        self.assertEqual(get('/comments?aweme_id=456', token='wrong')[0], 401)
                        self.assertEqual(get('/comments?aweme_id=../')[0], 400)
                        self.assertEqual(fetch.call_count, 4)
                        resolve.assert_called_once_with('456', 1080, use_cache=True)
                    finally:
                        release.set()
                    self.assertTrue(all(f.result(timeout=3)[1]['ok'] for f in futures))
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
