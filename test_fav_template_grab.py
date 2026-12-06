"""收藏 HTTP 模板抓取回归（合成状态，不碰真实浏览器/账号）。

覆盖 grab_template 超时的根因：抖音 SPA 已不识别 ?showTab=collection，
直接 goto 停在「作品」页、永远不发 listcollection；必须真实点「收藏」tab，
并且后台同步要复用刚验证过身份的同一会话，而不是新开一个可见窗口。
"""
import json
from contextlib import ExitStack
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bridge_accounts import Registry
import bridge_account_worker as worker
import douyin_fav_http as fav

FAVORITE_URL = "https://www.douyin.com/user/self?showTab=collection"


class FavGrabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='Bridge-favgrab-')
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.registry = Registry(self.home)
        self.aid = 'a' * 32
        self.user = {'uid': '101', 'sec_uid': 'sec_101', 'nickname': '合成账号'}
        self.registry.register(self.aid, self.user)
        self.data = self.registry.base(self.aid) / 'douyin_data'
        self.data.mkdir(parents=True, exist_ok=True)


class ClickCollectionTabTests(FavGrabTests):
    def test_skips_missing_selector_and_clicks_visible_tab(self):
        page = Mock()
        missing, visible = Mock(), Mock()
        missing.first.count.return_value = 0
        visible.first.count.return_value = 1
        visible.first.is_visible.return_value = True
        page.locator.side_effect = [missing, visible]
        self.assertTrue(fav._click_collection_tab(page))
        visible.first.click.assert_called_once()
        missing.first.click.assert_not_called()

    def test_no_tab_returns_without_blocking_per_selector(self):
        page = Mock()
        page.locator.return_value.first.count.return_value = 0
        self.assertFalse(fav._click_collection_tab(page))
        page.locator.return_value.first.wait_for.assert_not_called()


class GrabTemplateFromSessionTests(FavGrabTests):
    def capture(self, ready_at=0, swallow_first=False, never=False, bad_requests=False):
        clock = SimpleNamespace(now=0.0)
        handlers = {}
        page = Mock()
        page.on.side_effect = lambda event, cb: handlers.update({event: cb})
        page.goto.return_value = None
        stats = {'clicks': 0, 'pumps': 0}
        pending = []
        good_url = 'https://www.douyin.com/aweme/v1/web/aweme/listcollection/?aid=6383'
        def request(url=good_url, method='POST'):
            return SimpleNamespace(url=url, method=method, headers={'x-synthetic':'test'}, post_data='cursor=0')
        def click(*args, **kwargs):
            stats['clicks'] += 1
            if bad_requests:
                pending.extend([request('https://evil.test/listcollection/'),
                                request('https://www.douyin.com.evil.test/aweme/v1/web/aweme/listcollection/'),
                                request('https://www.douyin.com/aweme/v1/web/aweme/listcollection/', 'GET')])
            if not never and not (swallow_first and stats['clicks'] == 1):
                pending.append(request())
        def pump(milliseconds):
            stats['pumps'] += 1
            clock.now += milliseconds / 1000
            while pending:
                handlers['request'](pending.pop(0))
        page.wait_for_timeout.side_effect = pump
        page.locator.return_value.first.count.return_value = 1
        page.locator.return_value.first.is_visible.side_effect = lambda: clock.now >= ready_at
        page.locator.return_value.first.click.side_effect = click
        session = SimpleNamespace(page=page, _ctx=Mock())
        session._ctx.cookies.return_value = [{'name':'sessionid', 'value':'SYNTHETIC_ONLY'}]
        with patch.object(fav, 'DATA', self.data), patch.object(fav, 'migrate_templates'),              patch.object(fav.time, 'monotonic', side_effect=lambda: clock.now),              patch.object(fav.time, 'sleep', side_effect=AssertionError('event loop blocked')):
            try:
                result = fav.grab_template_from_session(session, quiet=True, wait_seconds=6)
            finally:
                page.remove_listener.assert_called_once_with('request', handlers['request'])
        return result, stats, page

    def test_captures_request_only_dispatched_by_event_pump(self):
        result, stats, page = self.capture()
        self.assertEqual(result['method'], 'POST')
        self.assertGreater(stats['pumps'], 0)
        self.assertEqual(result['cookie'], 'sessionid=SYNTHETIC_ONLY')
        saved = json.loads((self.data/'.private/fav_http_template.json').read_text('utf-8'))
        self.assertEqual(saved['url'], result['url'])

    def test_first_click_swallowed_by_hydration_is_retried(self):
        result, stats, _ = self.capture(swallow_first=True)
        self.assertEqual(stats['clicks'], 2)
        self.assertIn('listcollection', result['url'])

    def test_tab_can_appear_after_navigation(self):
        _, stats, _ = self.capture(ready_at=3)
        self.assertGreaterEqual(stats['pumps'], 12)

    def test_untrusted_requests_do_not_count_as_capture(self):
        with self.assertRaisesRegex(RuntimeError, '未捕获官方收藏请求'):
            self.capture(never=True, bad_requests=True)
        self.assertFalse((self.data/'.private/fav_http_template.json').exists())

    def test_timeout_does_not_persist_template_and_releases_listener(self):
        with self.assertRaisesRegex(RuntimeError, '6 秒内未捕获'):
            self.capture(never=True)
        self.assertFalse((self.data/'.private/fav_http_template.json').exists())


class CliGrabTemplateTests(FavGrabTests):
    def test_delegates_to_session_helper_with_visible_session(self):
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.assert_logged_in = Mock()
        template = {'cookie': 'SYNTHETIC'}
        with patch('douyin_session.DouyinSession', return_value=session) as factory, \
             patch.object(fav, 'grab_template_from_session', return_value=template) as grab:
            self.assertIs(fav.grab_template(quiet=True), template)
        factory.assert_called_once_with(headless=False, force_direct=False)
        session.assert_logged_in.assert_called_once_with('抓模板前检查')
        grab.assert_called_once_with(session, quiet=True)

    def test_retries_force_direct_after_first_failure(self):
        first = Mock(); first.__enter__ = Mock(return_value=first); first.__exit__ = Mock(return_value=False)
        second = Mock(); second.__enter__ = Mock(return_value=second); second.__exit__ = Mock(return_value=False)
        first.assert_logged_in = Mock(); second.assert_logged_in = Mock()
        template = {'cookie': 'SYNTHETIC'}

        def grab(s, quiet=False):
            if s is first:
                raise RuntimeError('proxy warmup')
            return template

        with patch('douyin_session.DouyinSession', side_effect=[first, second]) as factory, \
             patch.object(fav, 'grab_template_from_session', side_effect=grab):
            self.assertIs(fav.grab_template(quiet=True), template)
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(factory.call_args_list[1].kwargs['force_direct'], True)


class SyncReuseTests(FavGrabTests):
    def test_sync_reuses_verified_session_to_grab_missing_template(self):
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        session.page = Mock()
        grab = Mock(return_value={'cookie': 'SYNTHETIC_ONLY'})
        with ExitStack() as stack:
            for obj, name, value in ((worker, 'DATA', self.data), (worker, 'ACCOUNT', self.aid)):
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch('bridge_accounts.Registry', return_value=self.registry))
            session_factory = stack.enter_context(patch('douyin_session.DouyinSession', return_value=session))
            stack.enter_context(patch.object(worker, 'identity', return_value=self.user))
            stack.enter_context(patch('douyin_fav_http.load_template', return_value=None))
            stack.enter_context(patch('douyin_fav_http.grab_template_from_session', grab))
            cli_grab = stack.enter_context(patch('douyin_fav_http.grab_template'))
            stack.enter_context(patch.object(worker, 'verify_template', side_effect=lambda t, u: t))
            stack.enter_context(patch.object(worker, 'crawl_all', return_value={'stop_reason': 'end'}))
            stack.enter_context(patch.object(worker, 'publish', return_value=0))
            stack.enter_context(patch('subprocess.run'))
            worker.sync()
        session_factory.assert_called_once()
        grab.assert_called_once_with(session, quiet=True)
        cli_grab.assert_not_called()


if __name__ == '__main__':
    unittest.main()
